"""Durable operator-driven task checkpoints using the existing execution protocol."""

import hashlib
import subprocess
import sys

from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from core.context import memory
from core.execution.protocol import progress, required_phases
from core.quality.artifacts import Artifact, artifact, artifact_path
from core.quality.contract import load_contract, load_review
from core.quality.fingerprint import workspace_snapshot
from core.quality.gate import evaluate, nonempty, valid_state
from core.quality.receipt import (
    absolute_path, attempt_identity, matches_attempt, read_json_object,
    valid_timestamp, validate_receipt,
)


EXECUTION_STATUSES = {
    "STARTED", "PROCESS_COMPLETED", "PROCESS_FAILED", "TIMEOUT",
    "INTERRUPTED", "ERROR", "RECONCILED",
}
UNCERTAIN = {"STARTED", "INTERRUPTED", "ERROR"}
EXECUTION_FIELDS = {"id", "directory", "status", "exit_code", "usage"}
OPTIONAL_FIELDS = {"execution", "review_usage"}

OUTCOMES = {"ACCEPTED": 0, "FAILED": 1, "PARTIAL": 2, "BLOCKED": 2}
FIELDS = {
    "schema_version", "id", "project", "root_identity", "task_id",
    "contract", "contract_digest", "route", "phases", "completed",
    "implementer_id", "revision", "attempts", "history", "review",
    "blockers", "last_decision", "next_action", "recovery_exhausted",
}


def strings(values, predicate=nonempty):
    return isinstance(values, list) and all(predicate(value) for value in values)


def load_state(location):
    try:
        with location.open() as stream:
            return read_json_object(stream)
    except FileNotFoundError:
        # A disappearance after a successful lookup is a read error.
        raise ValueError("Task state is unavailable") from None


def validate_state(state, binding, current, contract):
    if (
        not FIELDS <= state.keys() <= FIELDS | OPTIONAL_FIELDS
        or type(state["schema_version"]) is not int or state["schema_version"] != 2
        or any(state[key] != value for key, value in binding.items())
        or state["contract_digest"] != contract.digest
        or state["route"] != asdict(contract.selected_route)
        or state["phases"] != list(required_phases(contract.selected_route))
        or type(state["revision"]) is not int or state["revision"] < 1
        or not nonempty(state["implementer_id"])
        or not strings(state["completed"])
        or not strings(state["history"], absolute_path)
        or (state["review"] is not None and not absolute_path(state["review"]))
        or not strings(state["blockers"])
        or type(state["recovery_exhausted"]) is not bool
        or not isinstance(state["attempts"], list)
        or not nonempty(state["next_action"])
    ):
        raise ValueError("Invalid task state or changed contract")
    paths = set()
    identities = set()
    for attempt in state["attempts"]:
        if (
            not isinstance(attempt, dict)
            or attempt.keys() - {"result"} != {"check_id", "receipt", "registered_at", "attempt_id"}
            or not isinstance(attempt["check_id"], str)
            or attempt["check_id"] not in contract.checks
            or not absolute_path(attempt["receipt"])
            or attempt["receipt"] in paths
            or not valid_timestamp(attempt["registered_at"])
            or not matches_attempt(attempt["attempt_id"], current, contract, attempt["check_id"])
            or attempt["attempt_id"] in identities
        ):
            raise ValueError("Invalid registered attempt")
        if "result" in attempt:
            result = attempt["result"]
            if (not isinstance(result, dict) or result.keys() != {"status", "exit_code", "reason"}
                    or result["status"] not in ("STARTED", "PASS", "FAIL", "INCOMPLETE",
                                                "INTERRUPTED", "ERROR")
                    or (result["exit_code"] is not None and type(result["exit_code"]) is not int)
                    or not nonempty(result["reason"])):
                raise ValueError("Invalid verification checkpoint")
        paths.add(attempt["receipt"])
        identities.add(attempt["attempt_id"])
    last = state["last_decision"]
    if last is not None and (
        not isinstance(last, dict)
        or last.keys() != {"outcome", "reasons", "state_id"}
        or last["outcome"] not in OUTCOMES or not strings(last["reasons"])
        or not valid_state(last["state_id"])
    ):
        raise ValueError("Invalid recorded decision")
    execution = state.get("execution")
    if "execution" in state and (
        not isinstance(execution, dict) or execution.keys() != EXECUTION_FIELDS
        or not nonempty(execution["id"]) or not absolute_path(execution["directory"])
        or not isinstance(execution["status"], str) or execution["status"] not in EXECUTION_STATUSES
        or (execution["exit_code"] is not None and type(execution["exit_code"]) is not int)
        or not isinstance(execution["usage"], dict)
    ):
        raise ValueError("Invalid implementation checkpoint")
    if "review_usage" in state and not isinstance(state["review_usage"], dict):
        raise ValueError("Invalid review usage")
    return progress(contract.selected_route, tuple(state["completed"]))


def assess(state, current, contract, phase):
    latest = {entry["check_id"]: entry for entry in state["attempts"]}
    blockers = list(state["blockers"])
    if state.get("execution", {}).get("status") in UNCERTAIN:
        blockers.append("Implementation execution requires reconciliation")
    evidence = []
    check_status = {}
    for check in contract.checks:
        entry = latest.get(check)
        if entry is None:
            check_status[check] = "unregistered"
            continue
        item, reason = validate_receipt(
            entry["receipt"], current, contract, attempt=(check, entry["attempt_id"]),
        )
        check_status[check] = reason or "PASS"
        if item is None:
            blockers.append(f"Latest attempt for {check}: {reason}")
        else:
            evidence.append(item)
    review = None
    if state["review"]:
        try:
            review = load_review(state["review"], current, contract)
        except (OSError, ValueError, TypeError, RuntimeError):
            blockers.append("Registered review is unavailable or invalid")

    decision = evaluate(
        route=contract.selected_route, completed=phase.completed,
        required_checks=tuple(contract.checks), evidence=tuple(evidence),
        state_id=current.state_id, implementer_id=state["implementer_id"], review=review,
        blockers=tuple(blockers), useful_work=bool(phase.completed),
        recovery_exhausted=state["recovery_exhausted"],
    )
    result = {"outcome": decision.outcome, "reasons": list(decision.reasons),
              "state_id": current.state_id}
    if state.get("execution", {}).get("status") in UNCERTAIN:
        action = "reconcile_implementation"
    elif state["blockers"]:
        action = "resolve_blockers"
    elif phase.next_phase and phase.next_phase not in ("VERIFY", "REVIEW"):
        action = f"complete:{phase.next_phase}"
    elif any(status != "PASS" for status in check_status.values()):
        action = "resolve_verification"
    elif phase.next_phase == "VERIFY":
        action = "complete:VERIFY"
    elif contract.selected_route.independent_review and (
        review is None or review.state_id != current.state_id
        or review.reviewer_id == state["implementer_id"] or review.status != "PASS"
        or review.unresolved_findings
    ):
        action = "obtain_independent_review"
    elif phase.next_phase:
        action = f"complete:{phase.next_phase}"
    elif result == state["last_decision"] and decision.outcome == "ACCEPTED":
        action = "done"
    else:
        action = "finalize"
    return result, action, check_status


def reference(path, current, *, absent=False):
    with artifact(path, current.root_identity) as item:
        if absent:
            item.require_absent()
        else:
            with item.open():
                pass
        return str(item.path)


def register_attempt(state, current, contract, phase, check, receipt):
    if check not in contract.checks or "VERIFY" not in (*phase.completed, phase.next_phase):
        raise ValueError("Attempt must be an approved check at or after VERIFY")
    path = reference(receipt, current, absent=True)
    if any(item["receipt"] == path for item in state["attempts"]):
        raise ValueError("Use a new receipt path for each attempt")
    entry = {
        "check_id": check, "receipt": path,
        "attempt_id": attempt_identity(uuid4().hex, current, contract, check),
        "registered_at": datetime.now(timezone.utc).isoformat(),
    }
    state["attempts"].append(entry)
    state["last_decision"] = None
    return entry


def update(args, state, current, contract, phase):
    if args.complete is not None:
        if state.get("execution", {}).get("status") in UNCERTAIN:
            raise ValueError("Reconcile implementation before recording phase progress")
        if phase.next_phase != args.complete:
            raise ValueError("Only the next protocol phase can be recorded")
        state["completed"].append(args.complete)
    elif args.attempt is not None:
        register_attempt(state, current, contract, phase, *args.attempt)
    elif args.review is not None:
        if not contract.selected_route.independent_review or (
            "REVIEW" not in (*phase.completed, phase.next_phase)
        ):
            raise ValueError("Review must be required and registered at or after REVIEW")
        path = reference(args.review, current)
        load_review(path, current, contract)
        state["review"] = path
        state.pop("review_usage", None)
    else:
        path = reference(args.history, current)
        if path in state["history"]:
            raise ValueError("Execution history reference is already registered")
        state["history"].append(path)
    state["last_decision"] = None


def task_context(args, project):
    path = args.memory_store or Path.home() / ".local/state/aiauto/memory"
    with ExitStack() as stack:
        try:
            store = stack.enter_context(memory.store_directory(path, project, create=False, nonblocking=True))
        except memory.MissingStore:
            store = None
        return memory.run(args, project, store)


def run(args, current, project, store):
    lock, lock_stream = store
    key = hashlib.sha256(args.id.encode("utf-8")).hexdigest()
    location = Artifact(lock.path.parent / (key + ".json"), lock.parent_fd, lock.excluded)
    binding = {**project, "id": key, "task_id": args.id}
    action = args.task_action

    if action == "start":
        location.require_absent()
        path = artifact_path(args.contract)
        contract = load_contract(path, current)
        if contract.task_id != args.id:
            raise ValueError("Task ID must match the approved contract")
        state = {
            **binding, "schema_version": 2, "contract": str(path),
            "contract_digest": contract.digest, "route": asdict(contract.selected_route),
            "phases": list(required_phases(contract.selected_route)), "completed": [],
            "implementer_id": args.implementer_id, "revision": 1, "attempts": [],
            "history": [], "review": None, "blockers": [], "last_decision": None,
            "next_action": "start", "recovery_exhausted": False,
        }
    else:
        state = load_state(location)
        if not absolute_path(state.get("contract")):
            raise ValueError("Invalid contract reference")
        contract = load_contract(state["contract"], current)
        if contract.task_id != args.id:
            raise ValueError("Task ID must match the approved contract")

    phase = validate_state(state, binding, current, contract)

    def fresh():
        if workspace_snapshot(current.root) != current:
            raise ValueError("Project state changed during task operation")

    if action == "execute":
        from adapters.codex.task_execution import execute_task

        return execute_task(args, state, current, project, contract, store)

    if action == "context":
        result, code = task_context(args, project)
        fresh()
        lock.verify(lock_stream)
        return result, code

    changing = action == "finalize" or (
        action == "resume" and any(getattr(args, key) is not None
                                   for key in ("complete", "attempt", "review", "history"))
    )
    if changing:
        if args.expect_revision != state["revision"]:
            raise ValueError("Task revision conflict")
        state["revision"] += 1
        if action == "finalize":
            state["blockers"] = args.blocker
            state["recovery_exhausted"] = args.recovery_exhausted
        else:
            update(args, state, current, contract, phase)
        phase = validate_state(state, binding, current, contract)
    elif action == "resume" and args.expect_revision is not None:
        raise ValueError("Revision requires an explicit update")

    decision, next_action, checks = assess(state, current, contract, phase)
    if action == "finalize":
        state["last_decision"] = decision
        if decision["outcome"] == "ACCEPTED":
            next_action = "done"
    state["next_action"] = next_action
    if changing or action == "start":
        memory.save_record(store, state, fresh)
    else:
        fresh()
        lock.verify(lock_stream)

    return summary(state, decision, checks), OUTCOMES[decision["outcome"]] if action == "finalize" else 0


def summary(state, decision, checks):
    return {
        **state, "assessment": decision, "checks": checks,
        "finalized": decision == state["last_decision"],
        "history_complete": False, "phase_completion": "declared",
    }


def task_command(args):
    try:
        current = workspace_snapshot(args.project)
        project = {"project": str(current.root), "root_identity": list(current.root_identity)}
        path = args.store or Path.home() / ".local/state/aiauto/tasks"
        with memory.store_directory(path, project, create=args.task_action == "start") as store:
            result, code = run(args, current, project, store)
        sys.stdout.buffer.write(memory.encode(result) + b"\n")
        return code
    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
        sys.stdout.buffer.write(memory.encode({"outcome": "BLOCKED", "reason": str(error)}) + b"\n")
        return 2


def add_task_command(commands, singleton):
    parser = commands.add_parser("task", help="Manage a local task record", allow_abbrev=False)
    parser.add_argument("--project", required=True, type=Path, action=singleton)
    parser.add_argument("--store", type=Path, action=singleton)
    parser.add_argument("--id", required=True, action=singleton)
    actions = parser.add_subparsers(dest="task_action", required=True)
    start = actions.add_parser("start", allow_abbrev=False)
    start.add_argument("--contract", required=True, type=Path, action=singleton)
    start.add_argument("--implementer-id", required=True, action=singleton)
    actions.add_parser("status", allow_abbrev=False)
    context = actions.add_parser("context", allow_abbrev=False)
    context.add_argument("--memory-store", type=Path)
    context.add_argument("--scope", required=True)
    context.add_argument("--term", action="append", default=[])
    context.add_argument("--tag", action="append", default=[])
    context.add_argument("--instruction", action="append", default=[])
    context.add_argument("--budget", type=int, required=True)
    context.set_defaults(memory_action="retrieve")

    resume = actions.add_parser("resume", allow_abbrev=False)
    resume.add_argument("--expect-revision", type=int)
    updates = resume.add_mutually_exclusive_group()
    updates.add_argument("--complete")
    updates.add_argument("--attempt", nargs=2, metavar=("CHECK", "RECEIPT"))
    updates.add_argument("--review", type=Path)
    updates.add_argument("--history", type=Path)

    finalize = actions.add_parser("finalize", allow_abbrev=False)
    finalize.add_argument("--expect-revision", required=True, type=int)
    finalize.add_argument("--blocker", action="append", default=[])
    finalize.add_argument("--recovery-exhausted", action="store_true")


    execute = actions.add_parser("execute", allow_abbrev=False)
    execute.add_argument("--allow-inference", action=singleton, nargs=0, const=True)
    execute.add_argument("--native-home", type=Path, action=singleton)
    execute.add_argument("--reconcile", action=singleton, metavar="EXECUTION_ID")
    execute.add_argument("--usage", nargs=2, action=singleton, metavar=("EXECUTION_ID_OR_REVIEW", "ROLLOUT"))
    execute.add_argument("--memory-store", type=Path, action=singleton)
    execute.add_argument("--scope", default=".")
    execute.add_argument("--term", action="append", default=[])
    execute.add_argument("--instruction", action="append", default=[])
    execute.add_argument("--budget", type=int, default=4096)
    execute.set_defaults(memory_action="retrieve", tag=[])
