"""Supplemental project knowledge (C-CTX-001, C-CTX-004 through C-CTX-007)."""

import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from types import SimpleNamespace

from contextlib import ExitStack, contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from core.quality.artifacts import Artifact, artifact, artifact_path, directory, identity
from core.quality.fingerprint import project_root
from core.quality.gate import valid_state
from core.quality.receipt import log_digest, read_json_object, valid_timestamp


CATEGORIES = ("architecture", "invariant", "decision", "failure", "verification", "implementation")
CATEGORY_PRIORITY = {
    "invariant": 0,
    "failure": 1,
    "verification": 2,
    "architecture": 3,
    "decision": 4,
    "implementation": 5,
}
RECORD_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
FIELDS = {"schema_version", "project", "root_identity", "id", "category",
          "statement", "scope", "tags", "sources"}
STATES = {"candidate", "approved", "stale"}


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")


def concise(value, limit=512):
    return isinstance(value, str) and 0 < len(value) <= limit and value.strip() == value and value.isprintable()


def relative(value, *, scope=False):
    if scope and value == ".":
        return value
    if not concise(value) or "\\" in value or any(
        part.casefold() in {"", ".", "..", ".git"} for part in value.split("/")
    ):
        raise ValueError("Expected a safe, project-relative path")
    return value


def candidate_digest(record):
    return hashlib.sha256(encode({key: record[key] for key in FIELDS})).hexdigest()


def validate_record(record, record_id, project):
    if (
        record.keys() != FIELDS | {"status", "candidate_sha256", "approval", "evidence_ref"}
        or type(record["schema_version"]) is not int or record["schema_version"] != 1
        or record["project"] != project["project"]
        or not isinstance(record["root_identity"], list)
        or not all(type(item) is int for item in record["root_identity"])
        or record["root_identity"] != project["root_identity"]
        or record["id"] != record_id or not RECORD_ID.fullmatch(record_id)
        or record["category"] not in CATEGORIES
        or not concise(record["statement"])
        or not isinstance(record["tags"], list)
        or not all(concise(tag, 64) and tag == tag.casefold() for tag in record["tags"])
        or record["tags"] != sorted(set(record["tags"]))
        or not isinstance(record["sources"], list) or not record["sources"]
        or not isinstance(record["status"], str) or record["status"] not in STATES
    ):
        raise ValueError("Invalid or cross-project memory record")

    relative(record["scope"], scope=True)
    paths = []
    for source in record["sources"]:
        if (not isinstance(source, dict) or source.keys() != {"path", "sha256"}
                or not valid_state(source["sha256"])):
            raise ValueError("Invalid source reference")
        paths.append(relative(source["path"]))
    if paths != sorted(set(paths)) or record["candidate_sha256"] != candidate_digest(record):
        raise ValueError("Invalid candidate digest or source list")

    approval = record["approval"]
    evidence = record["evidence_ref"]
    if approval is None:
        if record["status"] == "approved" or evidence is not None:
            raise ValueError("Missing explicit approval")
    elif (
        record["status"] == "candidate"
        or not isinstance(approval, dict)
        or approval.keys() != {"approved_by", "approved_at", "candidate_sha256"}
        or not concise(approval["approved_by"])
        or not valid_timestamp(approval["approved_at"])
        or approval["candidate_sha256"] != record["candidate_sha256"]
        or (evidence is not None and not concise(evidence))
    ):
        raise ValueError("Invalid approval provenance")


class MissingStore(FileNotFoundError):
    pass


class SourceChanged(ValueError):
    pass


@contextmanager
def store_directory(path, project, *, create, nonblocking=False, init_lock=True):
    excluded = tuple(project["root_identity"])
    namespace = hashlib.sha256(encode(project)).hexdigest()
    path = artifact_path(path) / namespace
    with ExitStack() as stack:
        try:
            fd = stack.enter_context(directory(path, excluded, create=create))
        except FileNotFoundError as error:
            raise MissingStore("Memory store is absent") from error
        metadata = os.fstat(fd)
        if metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
            raise ValueError("Memory directory must be private and developer-controlled")
        lock = Artifact(path / ".lock", fd, excluded)
        if init_lock:
            try:
                with lock.open(create=True):
                    pass
            except FileExistsError:
                pass
        with lock.open(verify_on_close=False) as stream:
            fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
            lock.verify(stream)
            yield lock, stream


def save_record(store, record, before_commit=lambda: None):
    lock, lock_stream = store
    lock.verify(lock_stream)
    fd = lock.parent_fd
    temporary = f".{uuid4().hex}.tmp"
    new_fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600, dir_fd=fd)
    try:
        with os.fdopen(new_fd, "wb") as stream:
            stream.write(encode(record) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        before_commit()
    except BaseException:
        lock.verify(lock_stream)
        with suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=fd)
        raise

    # A detected pre-commit rotation leaves the retired directory untouched.
    lock.verify(lock_stream)
    # Commit point: the descriptor-relative rename succeeds.
    try:
        os.replace(temporary, record["id"] + ".json", src_dir_fd=fd, dst_dir_fd=fd)
    except OSError:
        lock.verify(lock_stream)
        with suppress(FileNotFoundError):
            os.unlink(temporary, dir_fd=fd)
        raise


def read_records(store, project):
    lock, lock_stream = store
    fd = lock.parent_fd
    records = {}
    for name in sorted(os.listdir(fd)):
        if name.endswith(".json"):
            with Artifact(lock.path.parent / name, fd, lock.excluded).open() as stream:
                record = read_json_object(stream)
            record_id = name[:-5]
            validate_record(record, record_id, project)
            records[record_id] = record
    lock.verify(lock_stream)
    return records


def validated_scope(project, value):
    scope = Path(relative(value, scope=True))
    root = Path(project["project"])
    if identity(root.stat()) != tuple(project["root_identity"]):
        raise ValueError("Project root changed")
    for parent in (*reversed(scope.parents), scope):
        with ExitStack() as stack:
            try:
                fd = stack.enter_context(directory(root / parent, None))
            except (NotADirectoryError, FileNotFoundError):
                raise ValueError(
                    "Scope must be an existing project directory; use its parent directory or '.'"
                ) from None
            # Check each component's spelling from its own parent directory.
            if parent != scope:
                next_part = scope.parts[len(parent.parts)]
                if next_part not in os.listdir(fd):
                    raise ValueError("Scope requires exact filesystem spelling")
    return scope


@contextmanager
def open_source(project, source, *, missing_ok=False):
    root = Path(project["project"])
    root_identity = tuple(project["root_identity"])
    if identity(root.stat()) != root_identity:
        raise ValueError("Project root changed")
    with artifact(root / relative(source)) as location:
        try:
            metadata = location.metadata()
        except FileNotFoundError:
            if not missing_ok:
                raise
            yield None
        else:
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                raise ValueError("Expected a singly linked regular source file")
            try:
                with location.open() as stream:
                    if stamp(os.fstat(stream.fileno())) != stamp(metadata):
                        raise SourceChanged("Source changed before reading")
                    yield stream
                    if stamp(location.verify(stream)) != stamp(metadata):
                        raise SourceChanged("Source changed while reading")
            except OSError as error:
                raise SourceChanged("Source became unavailable during reading") from error
    if identity(root.stat()) != root_identity:
        raise ValueError("Project root changed")


def stamp(metadata):
    return (*identity(metadata), metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns)


def revalidate_sources(project, records):
    for path, expected in sorted({
        (source["path"], source["sha256"])
        for record in records for source in record["sources"]
    }):
        if digest_source(project, path) != expected:
            raise ValueError("Source set changed during validation")


def digest_source(project, source):
    with open_source(project, source) as stream:
        try:
            return log_digest(stream)
        except ValueError as error:
            raise SourceChanged("Source changed while hashing") from error


def create_candidate(args, project):
    record = {
        **project, "schema_version": 1, "id": args.id, "category": args.category,
        "statement": args.statement, "scope": validated_scope(project, args.scope).as_posix(),
        "tags": sorted({tag.casefold() for tag in args.tag}),
        "sources": [{"path": path, "sha256": digest_source(project, path)}
                    for path in sorted(set(args.source))],
        "status": "candidate", "approval": None, "evidence_ref": None,
    }
    record["candidate_sha256"] = candidate_digest(record)
    validate_record(record, args.id, project)
    return record


def refresh(records, store, project):
    digests = {}
    for record in records.values():
        if record["status"] == "stale":
            continue
        for source in record["sources"]:
            name = source["path"]
            if name not in digests:
                try:
                    digests[name] = digest_source(project, name)
                except SourceChanged:
                    raise
                except (OSError, ValueError):
                    digests[name] = None
            if digests[name] != source["sha256"]:
                record["status"] = "stale"
                save_record(store, record)
                break


def words(text):
    return set(re.findall(r"[^\W_]+", text.casefold()))


def mandatory_instructions(project, scope, required, budget):
    parents = [*reversed(scope.parents), scope]
    instructions = {}
    order = []
    conflicts = False
    for parent in parents:
        count = 0
        for filename in ("AGENTS.md", "AGENTS.override.md"):
            name = (parent / filename).as_posix()
            with open_source(project, name, missing_ok=True) as stream:
                if stream is not None:
                    instructions[name] = read_instruction(stream, budget)
                    budget -= len(instructions[name][0])
                    order.append(name)
                    count += 1
        conflicts |= count > 1

    if len(set(required)) != len(required):
        raise ValueError("Duplicate instruction inventory entry")
    if conflicts and not instructions.keys() <= set(required):
        raise ValueError("Conflicting instructions require a complete ordered inventory")
    for name in required:
        if name not in instructions:
            with open_source(project, name) as stream:
                instructions[name] = read_instruction(stream, budget)
                budget -= len(instructions[name][0])
    if required and (conflicts or set(order) <= set(required)):
        order = list(required)
    else:
        order.extend(name for name in required if name not in order)
    return instructions, order


def read_instruction(stream, budget):
    metadata = os.fstat(stream.fileno())
    if metadata.st_size > budget:
        raise ValueError("Byte budget cannot fit mandatory instructions")
    content = stream.read(metadata.st_size + 1)
    if len(content) != metadata.st_size:
        raise ValueError("Mandatory instruction changed while reading")
    return content, stamp(metadata)


def parse_known_instructions(entries):
    known = {}
    for entry in entries or ():
        if "=" not in entry:
            raise ValueError("Known instruction must use PATH=SHA256 format")
        path, digest = entry.rsplit("=", 1)
        path = relative(path)
        if not valid_state(digest):
            raise ValueError("Known instruction digest must be a 64-character lowercase SHA-256 hex string")
        if path in known and known[path] != digest:
            raise ValueError("Conflicting known instruction digests")
        known[path] = digest
    return known


def bounded_context(args, project, records):
    scope = validated_scope(project, args.scope)
    terms = set().union(*(words(term) for term in args.term))
    tags = {tag.casefold() for tag in args.tag}
    if (not terms and not tags) or args.budget <= 0:
        raise ValueError("Retrieval requires terms or tags and a positive byte budget")

    known = parse_known_instructions(getattr(args, "known_instruction", ()))
    instructions, order = mandatory_instructions(project, scope, args.instruction, args.budget)
    digests = {
        name: hashlib.sha256(value[0]).hexdigest()
        for name, value in instructions.items()
    }
    emitted_instructions = {}
    unchanged = []
    for name in order:
        if known.get(name) == digests[name]:
            unchanged.append(name)
        else:
            emitted_instructions[name] = instructions[name][0].decode("utf-8")

    ranked = []
    relevant = []
    for record in records.values():
        if record["status"] != "approved" or not tags <= set(record["tags"]):
            continue
        record_scope = validated_scope(project, record["scope"])
        if not scope.is_relative_to(record_scope):
            continue
        searchable = " ".join([record["statement"], record["category"], *record["tags"]])
        if terms <= words(searchable):
            relevant.append(record)
            ranked.append((
                (CATEGORY_PRIORITY[record["category"]], -len(record_scope.parts), record["id"]),
                {
                    "id": record["id"], "category": record["category"],
                    "statement": record["statement"], "scope": record["scope"],
                    "sources": [source["path"] for source in record["sources"]],
                },
            ))
    ranked.sort(key=lambda item: item[0])
    matches = [item[1] for item in ranked]

    result = {
        "instructions": emitted_instructions,
        "instruction_order": order,
        "instruction_digests": digests,
        "records": [], "omitted_records": len(matches),
    }
    if unchanged:
        result["unchanged_instructions"] = unchanged
    envelope = len(encode(result)) + 1
    if envelope > args.budget:
        raise ValueError("Byte budget cannot fit mandatory instructions and output metadata")
    used = 0
    for match in matches:
        remaining = result["omitted_records"] - 1
        size = len(encode(match)) + bool(result["records"])
        metadata_delta = len(str(remaining)) - len(str(result["omitted_records"]))
        # Count the complete UTF-8 line, including commas and the changed omission count.
        if envelope + used + size + metadata_delta > args.budget:
            break
        result["records"].append(match)
        result["omitted_records"] = remaining
        used += size
        envelope += metadata_delta
    if mandatory_instructions(project, scope, args.instruction, args.budget) != (instructions, order):
        raise ValueError("Instruction set changed during validation")
    revalidate_sources(project, relevant)
    return result


def run(args, project, store):
    records = read_records(store, project) if store is not None else {}
    if args.memory_action == "candidate":
        if args.id in records:
            raise ValueError("Record ID already exists")
        record = create_candidate(args, project)
        save_record(store, record)
        return record, 0

    refresh(records, store, project)
    if args.memory_action == "approve":
        record = records.get(args.id)
        if record is None or record["status"] != "candidate" or record["candidate_sha256"] != args.expect:
            raise ValueError("Approval requires a current candidate and its exact reviewed digest")
        record["status"] = "approved"
        record["approval"] = {"approved_by": args.approved_by, "candidate_sha256": args.expect,
                              "approved_at": datetime.now(timezone.utc).isoformat()}
        record["evidence_ref"] = args.evidence_ref
        validate_record(record, args.id, project)
        save_record(store, record, lambda: revalidate_sources(project, (record,)))
        return record, 0
    if args.memory_action == "validate":
        if getattr(args, "details", False):
            digests = {}
            details = {}
            for key, record in records.items():
                changed = []
                for source in record["sources"]:
                    name = source["path"]
                    if name not in digests:
                        try:
                            digests[name] = digest_source(project, name)
                        except SourceChanged:
                            raise
                        except (OSError, ValueError):
                            digests[name] = None
                    if digests[name] != source["sha256"]:
                        changed.append(name)
                details[key] = {
                    "status": record["status"],
                    "category": record["category"],
                    "scope": record["scope"],
                    "sources": [source["path"] for source in record["sources"]],
                    "changed_sources": changed,
                }
            return details, int(any(item["status"] == "stale" for item in details.values()))
        statuses = {key: record["status"] for key, record in records.items()}
        return statuses, int("stale" in statuses.values())
    result = bounded_context(args, project, records)
    if store is not None:
        lock, stream = store
        lock.verify(stream)
    return result, 0


def memory_command(args):
    try:
        from core.execution.project_identity import require_current

        root = project_root(args.project)
        physical = identity(root.stat())
        require_current(SimpleNamespace(root=root, root_identity=physical))
        project = {"project": str(root), "root_identity": list(physical)}
        store = args.store if args.store is not None else Path.home() / ".local/state/aiauto/memory"
        with ExitStack() as stack:
            try:
                opened_store = stack.enter_context(store_directory(
                    store, project, create=args.memory_action == "candidate",
                ))
            except MissingStore:
                if args.memory_action == "candidate":
                    raise
                opened_store = None
            result, code = run(args, project, opened_store)
        sys.stdout.buffer.write(encode(result) + b"\n")
        return code
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Memory request rejected: {error}", file=sys.stderr)
        return 2


def add_memory_command(commands):
    parser = commands.add_parser("memory", help="Manage local project knowledge", allow_abbrev=False)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--store", type=Path)
    actions = parser.add_subparsers(dest="memory_action", required=True)
    candidate = actions.add_parser("candidate", allow_abbrev=False)
    candidate.add_argument("id")
    candidate.add_argument("--category", choices=CATEGORIES, required=True)
    candidate.add_argument("--statement", required=True)
    candidate.add_argument("--scope", required=True)
    candidate.add_argument("--tag", action="append", default=[])
    candidate.add_argument("--source", action="append", required=True)
    approve = actions.add_parser("approve", allow_abbrev=False)
    approve.add_argument("id")
    approve.add_argument("--approved-by", required=True)
    approve.add_argument("--expect", required=True)
    approve.add_argument("--evidence-ref")
    validate_cmd = actions.add_parser("validate", allow_abbrev=False)
    validate_cmd.add_argument("--details", action="store_true")
    retrieve = actions.add_parser("retrieve", allow_abbrev=False)
    retrieve.add_argument("--scope", required=True)
    retrieve.add_argument("--term", action="append", default=[])
    retrieve.add_argument("--tag", action="append", default=[])
    retrieve.add_argument("--instruction", action="append", default=[])
    retrieve.add_argument("--known-instruction", action="append", default=[], metavar="PATH=SHA256")
    retrieve.add_argument("--budget", type=int, required=True)
