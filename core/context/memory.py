"""Supplemental project knowledge (C-CTX-001, C-CTX-004 through C-CTX-007)."""

import fcntl
import hashlib
import io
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
STATES = {"candidate", "approved", "stale", "rejected"}
MAX_PROPOSAL_BYTES = 4096
MAX_PROPOSAL_LINKS = 8
MAX_WARNING_IDS = 5
MAX_KNOWN_INSTRUCTION_BYTES = 2 * 1024 * 1024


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
    fields = FIELDS | ({"proposal"} if "proposal" in record else set())
    return hashlib.sha256(encode({key: record[key] for key in fields})).hexdigest()


def valid_target(target):
    return (isinstance(target, dict) and target.keys() == {"id", "candidate_sha256"}
            and isinstance(target["id"], str) and RECORD_ID.fullmatch(target["id"])
            and valid_state(target["candidate_sha256"]))


def validate_provenance(record):
    if "proposal" not in record:
        return
    proposal = record["proposal"]
    required = {"task_id", "contract_digest", "accepted_state", "acceptance_revision", "task_record_sha256"}
    if (not isinstance(proposal, dict) or not required <= proposal.keys() <= required | {"supersedes"}
            or not concise(proposal["task_id"], 256)
            or not valid_state(proposal["contract_digest"]) or not valid_state(proposal["accepted_state"])
            or not valid_state(proposal["task_record_sha256"])
            or type(proposal["acceptance_revision"]) is not int or proposal["acceptance_revision"] < 1
            or ("supersedes" in proposal and (
                not valid_target(proposal["supersedes"]) or proposal["supersedes"]["id"] == record["id"]
            ))
            or len(record["statement"].encode("utf-8")) > 512
            or len(record["sources"]) > MAX_PROPOSAL_LINKS or len(record["tags"]) > MAX_PROPOSAL_LINKS):
        raise ValueError("Invalid task knowledge provenance or candidate bounds")


def validate_record(record, record_id, project):
    if (
        record.keys() - {"proposal"} != FIELDS | {"status", "candidate_sha256", "approval", "evidence_ref"}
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

    validate_provenance(record)

    approval = record["approval"]
    evidence = record["evidence_ref"]
    if approval is None:
        if record["status"] == "approved" or evidence is not None:
            raise ValueError("Missing explicit approval")
    elif (
        record["status"] in ("candidate", "rejected")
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
        if record["status"] in ("stale", "rejected"):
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


def supersession_target(record, records):
    link = record.get("proposal", {}).get("supersedes")
    if link is None:
        return None
    target = records.get(link["id"])
    if (target is None or target["candidate_sha256"] != link["candidate_sha256"]
            or target["approval"] is None or (target["scope"], target["category"])
            != (record["scope"], record["category"])):
        raise ValueError("Supersession requires an exact previously approved record of the same scope and category")
    return target["id"]


def superseded_ids(records):
    successors = {}
    for record in records.values():
        if record["approval"] is None:
            continue
        target_id = supersession_target(record, records)
        if target_id is not None:
            if target_id in successors:
                raise ValueError("Conflicting approved supersessions")
            successors[target_id] = record["id"]

    visited = set()
    for start in successors:
        trail = set()
        current = start
        while current in successors and current not in visited:
            if current in trail:
                raise ValueError("Cyclic knowledge supersession")
            trail.add(current)
            current = successors[current]
        visited.update(trail)
    return set(successors)


def fact(record):
    return (record["category"], record["scope"], record["statement"],
            tuple(record["tags"]), tuple((item["path"], item["sha256"]) for item in record["sources"]))


def matches_and_conflicts(record, records, retired):
    signature = fact(record)
    duplicate = []
    possible_conflict = []
    sources = [item["path"] for item in record["sources"]]
    for other in records.values():
        if other["id"] == record["id"]:
            continue
        if fact(other) == signature:
            duplicate.append(other["id"])
        elif (other["status"] in ("candidate", "approved") and other["id"] not in retired
              and (other["category"], other["scope"]) == signature[:2]
              and other["statement"] != signature[2]
              and (set(record["tags"]) & set(other["tags"])
                   or sources == [item["path"] for item in other["sources"]])):
            possible_conflict.append(other["id"])
    return sorted(duplicate), sorted(possible_conflict)


def read_proposal(path, current):
    with artifact(path, current.root_identity) as location, location.open() as stream:
        before = stamp(location.verify(stream))
        data = stream.read(MAX_PROPOSAL_BYTES + 1)
        if len(data) > MAX_PROPOSAL_BYTES or stamp(location.verify(stream)) != before:
            raise ValueError("Knowledge proposal exceeds its limit or changed during reading")
    request = read_json_object(io.BytesIO(data))
    required = {"id", "category", "scope", "statement", "sources"}
    if (not required <= request.keys() <= required | {"tags", "supersedes"}
            or not isinstance(request["id"], str) or not RECORD_ID.fullmatch(request["id"])
            or request["category"] not in CATEGORIES
            or not concise(request["statement"]) or len(request["statement"].encode("utf-8")) > 512
            or not isinstance(request["sources"], list) or not 1 <= len(request["sources"]) <= MAX_PROPOSAL_LINKS
            or not isinstance(request.get("tags", []), list) or len(request.get("tags", [])) > MAX_PROPOSAL_LINKS
            or not all(concise(tag, 64) for tag in request.get("tags", []))
            or ("supersedes" in request and not valid_target(request["supersedes"]))):
        raise ValueError("Invalid bounded knowledge proposal")
    relative(request["scope"], scope=True)
    for source in request["sources"]:
        relative(source)
    return request


def propose_task_knowledge(path, store_path, current, project, provenance, fresh):
    request = read_proposal(path, current)
    record = create_candidate(SimpleNamespace(
        id=request["id"], category=request["category"], scope=request["scope"],
        statement=request["statement"], source=request["sources"], tag=request.get("tags", []),
    ), project)
    record["proposal"] = provenance | ({"supersedes": request["supersedes"]} if "supersedes" in request else {})
    record["candidate_sha256"] = candidate_digest(record)
    validate_record(record, record["id"], project)
    with store_directory(store_path, project, create=True, nonblocking=True) as store:
        records = read_records(store, project)
        retired = superseded_ids(records)
        existing = records.get(record["id"])
        if existing is not None:
            if (fact(existing) != fact(record) or existing.get("proposal", {}).get("supersedes")
                    != record["proposal"].get("supersedes")):
                raise ValueError("Knowledge ID is already bound to different content or supersession")
            duplicates, conflicts = [existing["id"]], []
        else:
            duplicates, conflicts = matches_and_conflicts(record, records, retired)
        if duplicates:
            prior = records[duplicates[0]]
            return {"status": "duplicate", "id": prior["id"], "existing_status": prior["status"],
                    "candidate_sha256": prior["candidate_sha256"], "superseded": prior["id"] in retired}
        if supersession_target(record, records) in retired:
            raise ValueError("The exact knowledge record is already superseded")

        def verify():
            fresh()
            validated_scope(project, record["scope"])
            revalidate_sources(project, (record,))

        save_record(store, record, verify)
        return {"status": "candidate", "id": record["id"], "candidate_sha256": record["candidate_sha256"],
                "possible_conflicts": conflicts[:MAX_WARNING_IDS], "conflict_count": len(conflicts)}

def words(text):
    return set(re.findall(r"[^\W_]+", text.casefold()))


def mandatory_instructions(project, scope, required, budget, *, extra_scopes=(), known=None):
    known = known or {}
    parents = dict.fromkeys(parent for item in (scope, *extra_scopes)
                            for parent in (*reversed(item.parents), item))
    instructions = {}
    order = []
    conflicts = False

    def add(name, stream):
        nonlocal budget
        cached = known.get(name)
        limit = max(budget, MAX_KNOWN_INSTRUCTION_BYTES) if cached else budget
        item = read_instruction(stream, limit)
        if not cached or hashlib.sha256(item[0]).hexdigest() != cached:
            if len(item[0]) > budget:
                raise ValueError("Byte budget cannot fit mandatory instructions")
            budget -= len(item[0])
        instructions[name] = item

    for parent in parents:
        count = 0
        for filename in ("AGENTS.md", "AGENTS.override.md"):
            name = (parent / filename).as_posix()
            with open_source(project, name, missing_ok=True) as stream:
                if stream is not None:
                    add(name, stream)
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
                add(name, stream)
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


def bounded_context(args, project, records, *, source_context=None):
    scope = validated_scope(project, args.scope)
    terms = set().union(*(words(term) for term in args.term))
    tags = {tag.casefold() for tag in args.tag}
    if (not terms and not tags and source_context is None) or args.budget <= 0:
        raise ValueError("Retrieval requires terms, tags or explicit sources and a positive byte budget")

    known = parse_known_instructions(getattr(args, "known_instruction", ()))
    extra_scopes = tuple(sorted({validated_scope(project, Path(item["file"]).parent.as_posix())
                                 for item in source_context["files"]})) if source_context else ()

    def read_instructions():
        return mandatory_instructions(project, scope, args.instruction, args.budget,
                                      extra_scopes=extra_scopes, known=known)

    instructions, order = read_instructions()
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
    stale = 0
    retired = superseded_ids(records)
    for record in records.values() if terms or tags else ():
        if (record["id"] in retired or record["approval"] is None
                or not tags <= set(record["tags"]) or not scope.is_relative_to(Path(record["scope"]))):
            continue
        searchable = " ".join([record["statement"], record["category"], *record["tags"]])
        if not terms <= words(searchable):
            continue
        if record["status"] == "stale":
            stale += 1
            continue
        record_scope = validated_scope(project, record["scope"])
        relevant.append(record)
        ranked.append((
            (CATEGORY_PRIORITY[record["category"]], -len(record_scope.parts), record["id"]),
            {
                "id": record["id"], "category": record["category"],
                "statement": record["statement"], "scope": record["scope"],
                "sources": [source["path"] for source in record["sources"]],
            },
            fact(record),
        ))
    ranked.sort(key=lambda item: item[0])
    matches = []
    observed = set()
    for _, match, signature in ranked:
        if signature not in observed:
            observed.add(signature)
            matches.append(match)

    result = {
        "instructions": emitted_instructions,
        "instruction_order": order,
        "instruction_digests": digests,
        "records": [], "omitted_records": len(matches),
    }
    if source_context is not None:
        result["sources"] = source_context
    if stale:
        result["stale_records"] = stale
    if len(ranked) != len(matches):
        result["duplicate_records"] = len(ranked) - len(matches)
    if unchanged:
        result["unchanged_instructions"] = unchanged
    envelope = len(encode(result)) + 1
    if envelope > args.budget:
        category = "mandatory instructions, requested sources and output metadata" if source_context else (
            "mandatory instructions and output metadata"
        )
        raise ValueError(f"Byte budget cannot fit {category}")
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
    if read_instructions() != (instructions, order):
        raise ValueError("Instruction set changed during validation")
    revalidate_sources(project, relevant)
    return result


def pending_candidates(args, records, project):
    retired = superseded_ids(records)
    candidates = [record for record in records.values()
                  if (args.id is None and record["status"] == "candidate")
                  or (args.id == record["id"] and record["status"] != "approved")]
    result = {"candidates": [], "omitted_candidates": len(candidates)}
    if not 0 < args.budget <= 32768 or len(encode(result)) + 1 > args.budget:
        raise ValueError("Pending preview requires a byte budget that fits its metadata (maximum 32768)")
    for record in candidates:
        duplicates, conflicts = matches_and_conflicts(record, records, retired)
        entry = {key: record[key] for key in ("id", "category", "statement", "scope",
                                              "sources", "candidate_sha256", "status")}
        if "proposal" in record:
            entry["proposal"] = record["proposal"]
        scope_validation = "not_applicable"
        source_validation = "not_approvable"
        if record["status"] == "candidate":
            try:
                validated_scope(project, record["scope"])
            except (OSError, ValueError):
                scope_validation = "unavailable"
            else:
                scope_validation = "current"
            try:
                revalidate_sources(project, (record,))
            except (OSError, ValueError):
                source_validation = "changed_during_preview"
            else:
                source_validation = "current"
        entry.update(source_validation=source_validation, scope_validation=scope_validation,
                     duplicates=duplicates[:MAX_WARNING_IDS], duplicate_count=len(duplicates),
                     possible_conflicts=conflicts[:MAX_WARNING_IDS], conflict_count=len(conflicts))
        link = record.get("proposal", {}).get("supersedes")
        if link:
            try:
                entry["supersession_available"] = supersession_target(record, records) not in retired
            except ValueError:
                entry["supersession_available"] = False
        proposed = {"candidates": [*result["candidates"], entry],
                    "omitted_candidates": result["omitted_candidates"] - 1}
        if len(encode(proposed)) + 1 <= args.budget:
            result = proposed
    return result


def run(args, project, store, *, source_context=None):
    records = read_records(store, project) if store is not None else {}
    if args.memory_action == "candidate":
        if args.id in records:
            raise ValueError("Record ID already exists")
        record = create_candidate(args, project)
        save_record(store, record)
        return record, 0

    refresh(records, store, project)
    if args.memory_action == "pending":
        return pending_candidates(args, records, project), 0
    if args.memory_action in ("approve", "reject"):
        record = records.get(args.id)
        if record is None or record["status"] != "candidate" or record["candidate_sha256"] != args.expect:
            raise ValueError("Decision requires a current candidate and its exact reviewed digest")
        if args.memory_action == "reject":
            record["status"] = "rejected"
            validate_record(record, args.id, project)
            save_record(store, record)
            return record, 0
        retired = superseded_ids(records)
        target = supersession_target(record, records)
        if target in retired:
            raise ValueError("The exact knowledge record is already superseded")
        duplicates, _ = matches_and_conflicts(record, records, retired)
        if any(records[record_id]["approval"] is not None for record_id in duplicates):
            raise ValueError("Equivalent verified knowledge already exists")
        record["status"] = "approved"
        record["approval"] = {"approved_by": args.approved_by, "candidate_sha256": args.expect,
                              "approved_at": datetime.now(timezone.utc).isoformat()}
        record["evidence_ref"] = args.evidence_ref
        validate_record(record, args.id, project)
        def verify_approval():
            validated_scope(project, record["scope"])
            revalidate_sources(project, (record,))

        save_record(store, record, verify_approval)
        return record, 0
    if args.memory_action == "validate":
        if getattr(args, "details", False):
            digests = {}
            details = {}
            retired = superseded_ids(records)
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
                if key in retired:
                    details[key]["superseded"] = True
            return details, int(any(item["status"] == "stale" for item in details.values()))
        statuses = {key: record["status"] for key, record in records.items()}
        return statuses, int("stale" in statuses.values())
    result = bounded_context(args, project, records, source_context=source_context)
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
    reject = actions.add_parser("reject", allow_abbrev=False)
    reject.add_argument("id")
    reject.add_argument("--expect", required=True)
    pending = actions.add_parser("pending", allow_abbrev=False)
    pending.add_argument("--id")
    pending.add_argument("--budget", type=int, default=8192)
    validate_cmd = actions.add_parser("validate", allow_abbrev=False)
    validate_cmd.add_argument("--details", action="store_true")
    retrieve = actions.add_parser("retrieve", allow_abbrev=False)
    retrieve.add_argument("--scope", required=True)
    retrieve.add_argument("--term", action="append", default=[])
    retrieve.add_argument("--tag", action="append", default=[])
    retrieve.add_argument("--instruction", action="append", default=[])
    retrieve.add_argument("--known-instruction", action="append", default=[], metavar="PATH=SHA256")
    retrieve.add_argument("--budget", type=int, required=True)
