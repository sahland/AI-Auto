"""An opt-in continuity catalog. Physical task and execution namespaces stay unchanged."""

import hashlib
import os
import re
import stat
import subprocess
import sys
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from core.context import memory
from core.execution import task
from core.platform_support import (WINDOWS, create_file, directory_stat, list_directory,
                                   remove_file, require_private, require_private_file,
                                   require_user_controlled)
from core.quality.artifacts import Artifact, artifact, artifact_path, directory, identity
from core.quality.contract import load_contract, load_review
from core.quality.fingerprint import git, workspace_snapshot
from core.quality.gate import valid_state
from core.quality.receipt import log_digest, read_json_object, read_receipt


MARKER = "aiauto-project-identity.json"
CATALOG = "identity"


def digest(value):
    return hashlib.sha256(memory.encode(value)).hexdigest()


def identity_root():
    from adapters.codex.task_execution import coordination_root

    return coordination_root().with_name("project-identity")


def catalog_key(current):
    return {"project": str(current.root), "root_identity": [0, 0]}


def binding(current):
    return {"project": str(current.root), "root_identity": list(current.root_identity)}


def physical_id(value):
    return isinstance(value, list) and len(value) == 2 and all(type(n) is int and n >= 0 for n in value)


def configured_stores(current, task_stores, memory_stores):
    def paths(values):
        result = sorted({str(artifact_path(value)) for value in values})
        if any(Path(path).is_relative_to(current.root) for path in result):
            raise ValueError("Registered stores must be outside the project")
        return result

    stores = {"task": paths(task_stores), "memory": paths(memory_stores)}
    if set(stores["task"]) & set(stores["memory"]):
        raise ValueError("A path cannot serve as both task and memory store")
    return stores


def optional_object(path, excluded=None, *, private=False):
    try:
        with artifact(path, excluded) as item, item.open() as stream:
            metadata = item.verify(stream)
            if WINDOWS:
                require_private_file(stream.fileno())
                if private:
                    require_private(item.parent_fd)
            elif (metadata.st_uid != os.geteuid() or stat.S_IMODE(metadata.st_mode) != 0o600
                    or (private and (os.fstat(item.parent_fd).st_uid != os.geteuid()
                                     or os.fstat(item.parent_fd).st_mode & 0o077))):
                raise ValueError("Identity files must be private and user-owned")
            return read_json_object(stream), list(identity(metadata))
    except FileNotFoundError:
        return None, None


def catalog(current):
    path = identity_root() / digest(catalog_key(current)) / (CATALOG + ".json")
    record, _ = optional_object(path, current.root_identity, private=True)
    if record is None:
        return None
    if (record.keys() - {"historical_coordination"} != {"id", "project", "persistent_id", "admin", "marker", "active", "historical",
                          "stores", "store_identities", "coordination", "last_confirmation"}
            or record["id"] != CATALOG or record["project"] != str(current.root)
            or not isinstance(record["persistent_id"], str)
            or not re.fullmatch(r"[a-f0-9]{32}", record["persistent_id"])
            or not physical_id(record["coordination"])
            or not physical_id(record["admin"]) or not physical_id(record["marker"])
            or not physical_id(record["active"]) or not isinstance(record["historical"], list)
            or not all(physical_id(item) for item in record["historical"])
            or len({tuple(item) for item in [record["active"], *record["historical"]]})
            != 1 + len(record["historical"])
            or (record["last_confirmation"] is not None and not valid_state(record["last_confirmation"]))
            or not isinstance(record["stores"], dict) or record["stores"].keys() != {"task", "memory"}
            or not all(isinstance(paths, list) and all(task.absolute_path(p) for p in paths)
                       for paths in record["stores"].values())
            or record["stores"] != configured_stores(current, record["stores"]["task"], record["stores"]["memory"])
            or not isinstance(record["store_identities"], dict)
            or record["store_identities"].keys() != {"task", "memory"}
            or any(not isinstance(identities, dict) or set(identities) != set(record["stores"][kind])
                   or any(value is not None and not physical_id(value) for value in identities.values())
                   for kind, identities in record["store_identities"].items())):
        raise ValueError("Invalid project continuity catalog")
    custody = record.get("historical_coordination", [])
    if (not isinstance(custody, list) or not all(
        isinstance(row, dict) and row.keys() == {"root_identity", "directory_identity"}
        and row["root_identity"] in record["historical"] and physical_id(row["directory_identity"])
        for row in custody
    ) or len({tuple(row["root_identity"]) for row in custody}) != len(custody)):
        raise ValueError("Invalid historical checkout custody")
    return record


def git_directory(current):
    raw = os.fsdecode(git(current.root, "rev-parse", "--absolute-git-dir").rstrip(b"\n"))
    return artifact_path(raw)


def orphan_marker(current):
    direct = current.root / ".git"
    path = direct if direct.is_dir() and not direct.is_symlink() else git_directory(current)
    with artifact(path / MARKER) as item:
        try:
            item.metadata()
        except FileNotFoundError:
            return False
    return True


def admin_directory(current):
    path = git_directory(current)
    with directory(path, None) as fd:
        metadata = directory_stat(fd)
        require_user_controlled(fd)
        return path, list(identity(metadata))


def continuity(current, record):
    path, admin = admin_directory(current)
    marker, physical_marker = optional_object(path / MARKER)
    now = list(current.root_identity)
    before = record["active"]

    def stable(old, new):
        return old == new or (old[0], new[0], old[1]) == (before[0], now[0], new[1])

    if (marker is None or marker.keys() != {"id", "project", "root", "admin"}
            or marker["id"] != record["persistent_id"] or marker["project"] != str(current.root)
            or not physical_id(marker["root"]) or not physical_id(marker["admin"])
            or marker["root"][1] != before[1] or marker["admin"][1] != admin[1]
            or now in record["historical"] or before[1] != now[1] or not stable(record["admin"], admin)
            or not stable(record["marker"], physical_marker)):
        return "AMBIGUOUS", admin, physical_marker
    return ("BOUND" if before == now else "REMOUNT"), admin, physical_marker


def namespace(current, physical):
    return {"root_identity": list(physical), "namespace": digest(binding(replace(
        current, root_identity=tuple(physical))))}


def public_status(current, record):
    result = {"status": "UNREGISTERED", "current": namespace(current, current.root_identity)}
    if record is None:
        if orphan_marker(current):
            result.update(status="AMBIGUOUS", reason="identity_marker_without_catalog")
        return result
    status, _, _ = continuity(current, record)
    return result | {
        "status": status, "persistent_id": record["persistent_id"], "registered": namespace(current, record["active"]),
        "historical": [namespace(current, ids) for ids in record["historical"]], "stores": record["stores"],
    }


def status(current):
    return public_status(current, catalog(current))


def require_current(current):
    record = catalog(current)
    valid = not orphan_marker(current) if record is None else continuity(current, record)[0] == "BOUND"
    if not valid:
        raise ValueError("Project checkout identity changed. Run identity status and inspect before continuing")


def publish_marker(path, value):
    from adapters.codex.deployment import publish_new

    with artifact(path) as destination:
        fd = destination.parent_fd
        temporary = ".aiauto-identity-" + uuid4().hex
        created = create_file(fd, temporary, 0o600)
        try:
            with os.fdopen(created, "wb") as stream:
                stream.write(memory.encode(value) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            destination.verify()
            publish_new(fd, temporary, path.name)
        finally:
            with suppress(FileNotFoundError):
                remove_file(fd, temporary)


def open_catalog(current):
    root = identity_root()
    if root.is_relative_to(current.root):
        raise ValueError("Identity registry must be outside the project")
    return memory.store_directory(root, catalog_key(current), create=True, nonblocking=True)


def register(current, task_stores, memory_stores):
    stores = configured_stores(current, task_stores, memory_stores)
    with open_catalog(current) as registry:
        record = catalog(current)
        if record is not None:
            result = public_status(current, record)
            if result["status"] != "BOUND" or record["stores"] != stores:
                raise ValueError("Registration exists with a different identity or store inventory")
            return result
        with evidence(current, [current], stores, lock_current=True) as (report, verify):
            if report["blockers"]:
                raise ValueError("Resolve store and checkout blockers before registration: " + "; ".join(report["blockers"]))
            path, admin = admin_directory(current)
            marker_path = path / MARKER
            marker, marker_id = optional_object(marker_path)
            expected = {"project": str(current.root), "root": list(current.root_identity), "admin": admin}
            if marker is None:
                publish_marker(marker_path, expected | {"id": uuid4().hex})
                marker, marker_id = optional_object(marker_path)
            if (not isinstance(marker, dict) or marker.keys() != expected.keys() | {"id"}
                    or any(marker[key] != value for key, value in expected.items())
                    or not isinstance(marker["id"], str) or not re.fullmatch(r"[a-f0-9]{32}", marker["id"])):
                raise ValueError("Unassociated or interrupted identity marker belongs to a different checkout")
            record = {"id": CATALOG, "project": str(current.root), "persistent_id": marker["id"],
                      "admin": admin, "marker": marker_id, "active": list(current.root_identity),
                      "historical": [], "stores": stores, "last_confirmation": None,
                      **inventory_identity(report, current)}

            def fresh():
                verify()
                require_unchanged(current, record, "BOUND")

            memory.save_record(registry, record, fresh)
        return public_status(current, record)


def require_unchanged(current, record, expected):
    if workspace_snapshot(current.root) != current or continuity(current, record)[0] != expected:
        raise ValueError("Checkout changed during project identity operation")


def match_receipt(entry, current, previous, contract):
    try:
        # Keep artifact exclusion bound to the real checkout. Verify attempt binding against
        # the historical identity without passing the observation through the current gate.
        item = read_receipt(entry["receipt"], current.root_identity)
    except FileNotFoundError:
        return "missing_receipt"
    except (ValueError, OSError, TypeError, RuntimeError):
        return "unreadable_receipt"
    if (item.project != contract.project or item.contract_digest != contract.digest
            or contract.checks[entry["check_id"]] != tuple(item.argv)
            or item.check_id != entry["check_id"] or item.attempt_id != entry["attempt_id"]
            or item.timeout_seconds != entry.get("timeout_seconds")
            or not task.matches_attempt(item.attempt_id, previous, contract, item.check_id,
                                        item.timeout_seconds, entry.get("registration_state"))
            or ("registration_state" in entry and item.before_state != entry["registration_state"])):
        return "wrong_historical_binding"
    try:
        with artifact(item.log, current.root_identity) as location, location.open() as stream:
            log = location.verify(stream)
            dev, ino, ctime = item.log_identity
            known_devices = {dev}
            if dev == previous.root_identity[0]:
                known_devices.add(current.root_identity[0])
            if (log.st_dev not in known_devices or log.st_ino != ino or log.st_ctime_ns != ctime
                    or log_digest(stream) != item.log_sha256):
                return "unverified_historical_log"
            if location.verify(stream).st_ctime_ns != ctime:
                return "unverified_historical_log"
    except (OSError, ValueError, RuntimeError):
        return "unverified_historical_log"
    return item.status


def historical_tasks(store, current, previous):
    lock, stream = store
    records, risks = [], []
    for name in sorted(list_directory(lock.parent_fd)):
        if not re.fullmatch(r"[a-f0-9]{64}\.json", name):
            continue
        location = Artifact(lock.path.parent / name, lock.parent_fd, current.root_identity)
        state = task.load_state(location)
        task_id = state.get("task_id")
        if not task.nonempty(task_id) or hashlib.sha256(task_id.encode()).hexdigest() != location.path.stem:
            raise ValueError("Historical task name does not match its store key")
        contract = load_contract(state["contract"], current)
        if contract.task_id != task_id:
            raise ValueError("Historical contract task does not match")
        task.validate_state(state, binding(previous) | {"id": location.path.stem, "task_id": task_id},
                            previous, contract)
        if (state.get("execution", {}).get("status") in task.UNCERTAIN
                or any(entry["status"] == "STARTED" for entry in state.get("interactive_attempts", []))):
            risks.append("Unresolved implementation for " + task_id)
        receipts = []
        latest = {entry["check_id"]: entry for entry in state["attempts"]}
        for entry in state["attempts"]:
            observation = match_receipt(entry, current, previous, contract)
            receipts.append({"attempt_id": entry["attempt_id"], "check_id": entry["check_id"],
                             "recorded_receipt": observation})
            result = entry.get("result", {}).get("status")
            managed = (entry["receipt"].endswith("/receipt.json")
                       and str(Path(entry["receipt"]).with_name("check.log")) in state["history"])
            if entry is latest[entry["check_id"]] and (
                result in task.UNCERTAIN or (result is None and (managed or "registration_state" in entry)
                                            and observation not in {"PASS", "FAIL", "TIMEOUT", "INCOMPLETE"})
            ):
                risks.append("Unresolved verification for " + task_id + "/" + entry["check_id"])
        review = None
        if state["review"] is not None:
            try:
                review = load_review(state["review"], current, contract).status
            except (ValueError, OSError, TypeError, RuntimeError):
                review = "unavailable"
        records.append({"task_id": task_id, "contract_digest": contract.digest, "revision": state["revision"],
                        "historical_decision": state["last_decision"], "current_acceptance": None,
                        "receipts": receipts, "review": review, "record_digest": digest(state)})
    lock.verify(stream)
    return records, risks


def memory_observations(store, current, previous, store_path, selected):
    observations = []
    records = memory.read_records(store, binding(previous))
    retired = memory.superseded_ids(records)
    for record in records.values():
        entry = {"id": record["id"], "status": record["status"], "record_digest": digest(record)}
        if record["id"] in retired:
            entry["superseded"] = True
        if selected == record["id"]:
            entry["recovery"] = "requires_previously_approved_record"
            if record["id"] in retired:
                entry["recovery"] = "superseded_record"
            elif record["status"] == "approved":
                try:
                    memory.validated_scope(binding(current), record["scope"])
                    memory.revalidate_sources(binding(current), (record,))
                except (OSError, ValueError):
                    entry["recovery"] = "source_or_scope_mismatch"
                else:
                    candidate = {key: record[key] for key in memory.FIELDS} | binding(current)
                    options = ["memory", "--project", str(current.root), "--store", store_path,
                               "candidate", record["id"], "--category", record["category"],
                               "--scope=" + record["scope"], "--statement=" + record["statement"]]
                    options.extend("--source=" + source["path"] for source in record["sources"])
                    options.extend("--tag=" + tag for tag in record["tags"])
                    entry.update(
                        recovery="explicit_new_approval_required", candidate_argv=options,
                        expected_candidate_sha256=memory.candidate_digest(candidate),
                        original_approval=record["approval"], original_evidence_ref=record["evidence_ref"],
                        proposed_evidence_ref="aiauto-history:" + digest(binding(previous)) + ":" + entry["record_digest"],
                    )
        observations.append(entry)
    return observations


def namespace_present(path, key, excluded):
    try:
        with directory(artifact_path(path) / digest(key), excluded):
            return True
    except FileNotFoundError:
        return False


@contextmanager
def evidence(current, snapshots, stores, *, selected=None, lock_current=False):
    from adapters.codex.task_execution import (checkout_execution, coordination_root,
                                                set_pending, store_identity, upgrade_record)

    report = {"task_stores": [], "memory_stores": [], "coordination": [], "blockers": []}
    by_id = sorted(snapshots, key=lambda snap: snap.root_identity)
    # Check actual workspace exclusion even when opening a historical namespace.
    for path in (*stores["task"], *stores["memory"]):
        try:
            with directory(artifact_path(path), current.root_identity):
                pass
        except FileNotFoundError:
            pass

    with ExitStack() as stack:
        handles = []
        task_ids = {}
        for path in stores["task"]:
            for previous in by_id:
                key = binding(previous)
                row = {"store": path, **namespace(current, previous.root_identity), "tasks": []}
                report["task_stores"].append(row)
                if not namespace_present(path, key, current.root_identity):
                    row["status"] = "missing"
                    if previous is snapshots[0]:
                        report["blockers"].append("Registered task namespace missing: " + path)
                    continue
                handle = stack.enter_context(memory.store_directory(
                    path, key, create=False, nonblocking=True, init_lock=False))
                handles.append(handle)
                row["status"] = "readable"
                row["store_identity"] = store_identity(handle)
                task_ids.setdefault(previous.root_identity, []).append(row["store_identity"])
                row["tasks"], risks = historical_tasks(handle, current, previous)
                report["blockers"].extend(risks)
        for previous in by_id:
            key = {"root_identity": list(previous.root_identity)}
            row = {"root_identity": key["root_identity"], "pending": None, "enrollment": None,
                   "directory_identity": None, "marker_present": False}
            report["coordination"].append(row)
            create = lock_current and previous.root_identity == current.root_identity
            if create or namespace_present(coordination_root(), key, current.root_identity):
                shared, pending = stack.enter_context(checkout_execution(previous, existing=not create))
                handles.append(shared)
                lock, _ = shared
                marker = Artifact(lock.path.parent / "execution.json", lock.parent_fd, lock.excluded)
                try:
                    marker.metadata()
                    row["marker_present"] = True
                except FileNotFoundError:
                    if create:
                        set_pending(shared, None)
                        row["marker_present"] = True
                row.update(pending=pending, enrollment=upgrade_record(shared),
                           directory_identity=store_identity(shared))
                if pending is not None:
                    report["blockers"].append("Checkout reservation requires reconciliation: " + pending["id"])
                upgrade = row["enrollment"]
                if upgrade and "inventory" in upgrade:
                    report["blockers"].append("Checkout inventory upgrade requires reconciliation")
                elif upgrade:
                    actual = task_ids.get(previous.root_identity, [])
                    old_dev, new_dev = previous.root_identity[0], current.root_identity[0]
                    enrolled = sorted(tuple(item) for item in upgrade["stores"])
                    actual = sorted(tuple(item) for item in actual)
                    remounted = sorted((new_dev if dev == old_dev else dev, ino) for dev, ino in enrolled)
                    if actual not in (enrolled, remounted):
                        report["blockers"].append("Explicit task stores do not match checkout enrollment")
        for path in stores["memory"]:
            for previous in by_id:
                key = binding(previous)
                row = {"store": path, **namespace(current, previous.root_identity), "records": []}
                report["memory_stores"].append(row)
                if not namespace_present(path, key, current.root_identity):
                    row["status"] = "missing"
                    if previous is snapshots[0]:
                        report["blockers"].append("Registered memory namespace missing: " + path)
                    continue
                handle = stack.enter_context(memory.store_directory(
                    path, key, create=False, nonblocking=True, init_lock=False))
                handles.append(handle)
                row["status"] = "readable"
                row["store_identity"] = store_identity(handle)
                row["records"] = memory_observations(handle, current, previous, path,
                                                      selected if previous is snapshots[0] else None)

        def verify():
            for lock, stream in handles:
                lock.verify(stream)

        yield report, verify
        verify()


def select_source(current, record, previous, task_stores, memory_stores):
    if record is not None and continuity(current, record)[0] == "AMBIGUOUS":
        raise ValueError("Checkout continuity is ambiguous. Historical records remain untouched")
    if previous is None:
        if record is None:
            raise ValueError("Specify the exact historical device and inode and explicit stores")
        previous = record["active"]
    if not physical_id(previous):
        raise ValueError("Invalid historical checkout identity")
    associated = record is not None and previous in [record["active"], *record["historical"]]
    if associated:
        if task_stores or memory_stores:
            raise ValueError("Use the registered inventory for this identity")
        stores = record["stores"]
    else:
        stores = configured_stores(current, task_stores, memory_stores)
        if not any(stores.values()):
            raise ValueError("Unassociated history requires explicitly named stores")
    return replace(current, root_identity=tuple(previous)), stores, associated


def inventory_identity(report, snapshot):
    root_identity = list(snapshot.root_identity)
    coordinator = next(row for row in report["coordination"] if row["root_identity"] == root_identity)
    stores = {kind: {row["store"]: row.get("store_identity") for row in report[kind + "_stores"]
                     if row["root_identity"] == root_identity} for kind in ("task", "memory")}
    return {"coordination": coordinator["directory_identity"], "store_identities": stores}


def missing_continuity(report, record, source, current):
    def stable(old, new):
        return old == new or (old is not None and new is not None and old[1] == new[1]
                              and old[0] == source.root_identity[0] and new[0] == current.root_identity[0])

    observed = inventory_identity(report, source)
    coordinator = next(row for row in report["coordination"] if row["root_identity"] == record["active"])
    if not stable(record["coordination"], observed["coordination"]) or not coordinator["marker_present"]:
        return ["Historical checkout coordination is missing or replaced. Ownership is unknown."]
    return ["Registered " + kind + " namespace was replaced: " + path
            for kind, stores in record["store_identities"].items() for path, old in stores.items()
            if old is not None and not stable(old, observed["store_identities"][kind][path])]


def make_plan(current, record, source, report, associated):
    result = report | {
        "status": "HISTORICAL_ONLY" if associated else "UNASSOCIATED_HISTORY",
        "source": namespace(current, source.root_identity),
        "current": namespace(current, current.root_identity) | {"head": current.head, "workspace_state": current.state_id},
    }
    if associated and source.root_identity != current.root_identity and list(source.root_identity) == record["active"]:
        state, admin, marker_id = continuity(current, record)
        if state == "REMOUNT":
            result["blockers"] = [*report["blockers"], *missing_continuity(report, record, source, current)]
            result["status"] = "RECOVERY_BLOCKED" if result["blockers"] else "RECOVERY_READY"
            if not result["blockers"]:
                without_new_lock = [row if row["root_identity"] == record["active"] else {
                    key: value for key, value in row.items() if key not in ("directory_identity", "marker_present")
                } for row in result["coordination"]]
                result["confirmation"] = digest([record, result | {"coordination": without_new_lock},
                                                  admin, marker_id])
    return result


def inspect(current, previous=None, task_stores=(), memory_stores=(), selected=None):
    record = catalog(current)
    source, stores, associated = select_source(current, record, previous, task_stores, memory_stores)
    snapshots = [source, current] if associated and source.root_identity != current.root_identity else [source]
    with evidence(current, snapshots, stores, selected=selected) as (report, _):
        plan = make_plan(current, record, source, report, associated)
        if selected is not None:
            # Candidate previews are not part of the approval token for a continuity operation.
            plan.pop("confirmation", None)
            matches = [item for store in report["memory_stores"]
                       if store["root_identity"] == list(source.root_identity)
                       for item in store["records"] if item["id"] == selected]
            if len(matches) > 1:
                for item in matches:
                    item.pop("candidate_argv", None)
                    item["recovery"] = "ambiguous_record_in_registered_stores"
        return plan


def recover(current, confirmation):
    if not valid_state(confirmation):
        raise ValueError("Recovery requires the exact inspected confirmation digest")
    if catalog(current) is None:
        raise ValueError("No enrolled continuity to recover")
    with open_catalog(current) as registry:
        record = catalog(current)
        state, admin, marker_id = continuity(current, record)
        if state == "BOUND" and record["last_confirmation"] == confirmation:
            return public_status(current, record)
        if state != "REMOUNT":
            raise ValueError("No unambiguous checkout remount to recover")
        previous = replace(current, root_identity=tuple(record["active"]))
        snapshots = [previous, current]
        with evidence(current, snapshots, record["stores"]) as (report, _):
            if make_plan(current, record, previous, report, True).get("confirmation") != confirmation:
                raise ValueError("Recovery plan changed or unresolved ownership requires reconciliation")
        with evidence(current, snapshots, record["stores"], lock_current=True) as (report, verify):
            plan = make_plan(current, record, previous, report, True)
            if plan.get("confirmation") != confirmation:
                raise ValueError("Recovery plan changed or unresolved ownership requires reconciliation")
            updated = record | {"active": list(current.root_identity), "admin": admin, "marker": marker_id,
                                "historical": [*record["historical"], record["active"]],
                                "last_confirmation": confirmation, **inventory_identity(report, current),
                                "historical_coordination": [*record.get("historical_coordination", []),
                                    {"root_identity": record["active"],
                                     "directory_identity": inventory_identity(report, previous)["coordination"]}]}
            def fresh():
                verify()
                require_unchanged(current, record, "REMOUNT")

            memory.save_record(registry, updated, fresh)
        return public_status(current, updated)


def physical_arg(value):
    pair = value.split(":")
    if len(pair) != 2 or not all(re.fullmatch(r"[0-9]{1,20}", item) for item in pair):
        raise ValueError("Expected historical identity as DEVICE:INODE")
    return list(map(int, pair))


def add_identity_command(commands):
    parser = commands.add_parser("identity", help="Inspect or authorize historical project continuity", allow_abbrev=False)
    parser.add_argument("--project", type=Path, required=True)
    ops = parser.add_subparsers(dest="identity_action", required=True)
    ops.add_parser("status", allow_abbrev=False)
    enroll = ops.add_parser("register", allow_abbrev=False)
    enroll.add_argument("--confirm", action="store_true", required=True)
    historical = ops.add_parser("inspect", allow_abbrev=False)
    historical.add_argument("--previous")
    historical.add_argument("--memory-id")
    for action in (enroll, historical):
        action.add_argument("--task-store", type=Path, action="append", default=[])
        action.add_argument("--memory-store", type=Path, action="append", default=[])
    ops.add_parser("recover", allow_abbrev=False).add_argument("--confirm", required=True)


def identity_command(args):
    try:
        current = workspace_snapshot(args.project)
        if args.identity_action == "status":
            result = status(current)
        elif args.identity_action == "register":
            result = register(current, args.task_store, args.memory_store)
        elif args.identity_action == "inspect":
            previous = physical_arg(args.previous) if args.previous is not None else None
            result = inspect(current, previous, args.task_store, args.memory_store, args.memory_id)
        else:
            result = recover(current, args.confirm)
        code = 2 if result["status"] in {"AMBIGUOUS", "REMOUNT", "RECOVERY_BLOCKED"} else 0
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, subprocess.SubprocessError) as error:
        result, code = {"status": "BLOCKED", "reason": str(error)}, 2
    sys.stdout.buffer.write(memory.encode(result) + b"\n")
    return code
