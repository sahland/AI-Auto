"""Durable operator-driven task checkpoints using the existing execution protocol."""

import hashlib
import math
import subprocess
import sys

from contextlib import ExitStack
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from core.context import memory, navigate
from core.measurement import economics
from core.execution.protocol import progress, required_phases
from core.quality.artifacts import Artifact, artifact, artifact_path
from core.quality.contract import load_contract, load_review
from core.quality.fingerprint import workspace_snapshot
from core.quality.gate import evaluate, nonempty, valid_state
from core.quality.receipt import (
    DEFAULT_TIMEOUT, absolute_path, attempt_identity, matches_attempt, read_json_object,
    parse_timeout, valid_timeout, valid_timestamp, validate_receipt,
)


EXECUTION_STATUSES = {
    "STARTED", "PROCESS_COMPLETED", "PROCESS_FAILED", "TIMEOUT",
    "INTERRUPTED", "ERROR", "RECONCILED",
}
UNCERTAIN = {"STARTED", "INTERRUPTED", "ERROR"}
ARCHIVED_RECEIPT_REASON = "Recorded from bound verification receipt"
EXECUTION_FIELDS = {"id", "directory", "status", "exit_code", "usage"}
OPTIONAL_FIELDS = {"execution", "review_usage", "recovery_of", "checkpoints",
                   "memory_retrievals", "interactive_attempts"}
NATIVE_MEASUREMENT_FIELDS = {"elapsed_seconds", "requested_model", "codex_home", "original_status", "thread_id"}

OUTCOMES = {"ACCEPTED": 0, "FAILED": 1, "PARTIAL": 2, "BLOCKED": 2}
FIELDS = {
    "schema_version", "id", "project", "root_identity", "task_id",
    "contract", "contract_digest", "route", "phases", "completed",
    "implementer_id", "revision", "attempts", "history", "review",
    "blockers", "last_decision", "next_action", "recovery_exhausted",
}


def duration(value):
    return value is None or (type(value) in (float, int) and 0 <= value < math.inf)


def valid_records(state, key, valid):
    entries = state.get(key, [])
    return isinstance(entries, list) and all(isinstance(item, dict) and valid(item) for item in entries)


def valid_interactive_usage(usage):
    if not isinstance(usage, dict):
        return False
    required = {
        "runtime", "status", "attribution", "counter_semantics",
        "step_range", "binding_ref", "scoped", "conversation",
    }
    if usage.keys() != required:
        return False
    step_range = usage["step_range"]
    return (
        usage["runtime"] == "antigravity"
        and usage["status"] in ("scoped_inferred", "incomplete")
        and usage["attribution"] == "operator_scoped"
        and usage["counter_semantics"] == "inferred"
        and isinstance(step_range, list) and len(step_range) == 2
        and all(type(v) is int and v >= 0 for v in step_range)
        and step_range[0] <= step_range[1]
        and valid_state(usage["binding_ref"])
        and isinstance(usage["scoped"], dict)
        and isinstance(usage["scoped"].get("usage"), dict)
        and type(usage["scoped"].get("unique_steps")) is int
        and isinstance(usage["conversation"], dict)
        and isinstance(usage["conversation"].get("usage"), dict)
    )


def valid_interactive_attempts(state):
    from adapters.codex.interactive import valid_binding, valid_observation

    return valid_records(state, "interactive_attempts", lambda item: (
        item.keys() - {"usage", "codex_binding", "codex_usage"} == {"id", "status"} and nonempty(item["id"])
        and item["status"] in ("STARTED", "FAILED", "INSPECTED", "INTERRUPTED")
        and ("usage" not in item or valid_interactive_usage(item["usage"]))
        and ("codex_binding" not in item or valid_binding(item["codex_binding"]))
        and ("codex_usage" not in item or ("usage" not in item
             and item.get("codex_binding", {}).get("end") and valid_observation(item["codex_usage"])))
    ))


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
        or ("recovery_of" in state and (
            not nonempty(state["recovery_of"]) or state["recovery_of"] == state["task_id"]
        ))
    ):
        raise ValueError("Invalid task state or changed contract")
    paths = set()
    identities = set()
    for attempt in state["attempts"]:
        if (
            not isinstance(attempt, dict)
            or attempt.keys() - {"result", "duration_seconds", "timeout_seconds", "registration_state"} != {"check_id", "receipt", "registered_at", "attempt_id"}
            or not isinstance(attempt["check_id"], str)
            or attempt["check_id"] not in contract.checks
            or not absolute_path(attempt["receipt"])
            or attempt["receipt"] in paths
            or not valid_timestamp(attempt["registered_at"])
            or ("timeout_seconds" in attempt and not valid_timeout(attempt["timeout_seconds"]))
            or not matches_attempt(attempt["attempt_id"], current, contract, attempt["check_id"],
                                   attempt.get("timeout_seconds"), attempt.get("registration_state"))
            or ("registration_state" in attempt and not valid_state(attempt["registration_state"]))
            or attempt["attempt_id"] in identities
            or not duration(attempt.get("duration_seconds"))
        ):
            raise ValueError("Invalid registered attempt")
        if "result" in attempt:
            result = attempt["result"]
            if (not isinstance(result, dict) or result.keys() != {"status", "exit_code", "reason"}
                    or result["status"] not in ("STARTED", "PASS", "FAIL", "INCOMPLETE",
                                                "INTERRUPTED", "ERROR", "TIMEOUT")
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
        not isinstance(execution, dict)
        or not EXECUTION_FIELDS <= execution.keys() <= EXECUTION_FIELDS | NATIVE_MEASUREMENT_FIELDS
        or not nonempty(execution["id"]) or not absolute_path(execution["directory"])
        or not isinstance(execution["status"], str) or execution["status"] not in EXECUTION_STATUSES
        or (execution["exit_code"] is not None and type(execution["exit_code"]) is not int)
        or not isinstance(execution["usage"], dict)
        or not duration(execution.get("elapsed_seconds"))
        or ("codex_home" in execution and not absolute_path(execution["codex_home"]))
        or ("thread_id" in execution and not nonempty(execution["thread_id"]))
        or ("original_status" in execution and execution["original_status"] not in UNCERTAIN)
    ):
        raise ValueError("Invalid implementation checkpoint")
    if "review_usage" in state and not isinstance(state["review_usage"], dict):
        raise ValueError("Invalid review usage")
    if not valid_interactive_attempts(state) or not valid_records(state, "memory_retrievals", lambda item: (
        item.keys() == {"returned", "omitted"}
        and all(type(value) is int and value >= 0 for value in item.values())
    )) or not valid_records(state, "checkpoints", lambda item: (
        item.keys() == {"action", "revision", "at"} and nonempty(item["action"])
        and type(item["revision"]) is int and 1 <= item["revision"] <= state["revision"]
        and valid_timestamp(item["at"])
    )):
        raise ValueError("Invalid operational checkpoint")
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


def register_attempt(state, current, contract, phase, check, receipt, *, timeout_seconds=DEFAULT_TIMEOUT, registration_state=None):
    if check not in contract.checks or "VERIFY" not in (*phase.completed, phase.next_phase):
        raise ValueError("Attempt must be an approved check at or after VERIFY")
    if not valid_timeout(timeout_seconds):
        raise ValueError("Invalid verification timeout")
    path = reference(receipt, current, absent=True)
    if any(item["receipt"] == path for item in state["attempts"]):
        raise ValueError("Use a new receipt path for each attempt")
    previous = next((item for item in reversed(state["attempts"]) if item["check_id"] == check), None)
    if previous is not None:
        archive_attempt(previous, current, contract)
    entry = {
        "check_id": check, "receipt": path,
        "attempt_id": attempt_identity(uuid4().hex, current, contract, check, timeout_seconds, registration_state),
        "registered_at": datetime.now(timezone.utc).isoformat(),
        "timeout_seconds": timeout_seconds,
    }
    if registration_state is not None:
        entry["registration_state"] = registration_state
    state["attempts"].append(entry)
    state["last_decision"] = None
    return entry


def archive_attempt(entry, current, contract):
    if entry.get("duration_seconds") is not None:
        return False
    observed = economics.verification(entry, None, current, contract)
    if observed["duration_seconds"] is None:
        return False
    entry["duration_seconds"] = observed["duration_seconds"]
    entry["result"] = {
        "status": observed["status"], "exit_code": observed["exit_code"],
        "reason": ARCHIVED_RECEIPT_REASON,
    }
    return True


def update(args, state, current, contract, phase, *, owns_interactive=False):
    if args.complete is not None:
        if state.get("execution", {}).get("status") in UNCERTAIN:
            raise ValueError("Reconcile implementation before recording phase progress")
        if phase.next_phase != args.complete:
            raise ValueError("Only the next protocol phase can be recorded")
        if args.complete in ("IMPLEMENT", "EXECUTE"):
            attempts = state.get("interactive_attempts", [])
            if attempts and attempts[-1]["status"] == "STARTED":
                if not owns_interactive:
                    raise ValueError("Close the interactive attempt through advance")
                attempts[-1]["status"] = "INSPECTED"
            elif "execution" not in state and "recovery_of" not in state:
                state.setdefault("interactive_attempts", []).append({
                    "id": uuid4().hex, "status": "INSPECTED",
                })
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
        try:
            path = reference(args.history, current)
        except (OSError, ValueError, RuntimeError):
            raise ValueError("Execution history artifact is unavailable or invalid") from None
        if path in state["history"]:
            raise ValueError("Execution history reference is already registered")
        state["history"].append(path)
    state["last_decision"] = None


def operator_checkpoint(state, action):
    state.setdefault("checkpoints", []).append({
        "action": action, "revision": state["revision"],
        "at": datetime.now(timezone.utc).isoformat(),
    })


def record_retrieval(state, context):
    state.setdefault("memory_retrievals", []).append({
        "returned": len(context["records"]), "omitted": context["omitted_records"],
    })


def memory_store_path(args):
    return args.memory_store or Path.home() / ".local/state/aiauto/memory"


def task_context(args, project):
    path = memory_store_path(args)
    with ExitStack() as stack:
        source_context = None
        if navigate.requested_sources(args):
            source_context = stack.enter_context(navigate.context_sources(project, **navigate.selections_for(args)))
        store = None
        if source_context is None or args.term or args.tag:
            try:
                store = stack.enter_context(memory.store_directory(path, project, create=False, nonblocking=True))
            except memory.MissingStore:
                pass
        return memory.run(args, project, store, source_context=source_context)


def run(args, current, project, store):
    lock, lock_stream = store
    def task_location(task_id):
        key = hashlib.sha256(task_id.encode("utf-8")).hexdigest()
        return Artifact(lock.path.parent / (key + ".json"), lock.parent_fd, lock.excluded)

    location = task_location(args.id)
    key = location.path.stem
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
        if args.recovery_of is not None:
            state["recovery_of"] = args.recovery_of
        operator_checkpoint(state, "start")
    else:
        state = load_state(location)
        if not absolute_path(state.get("contract")):
            raise ValueError("Invalid contract reference")
        contract = load_contract(state["contract"], current)
        if contract.task_id != args.id:
            raise ValueError("Task ID must match the approved contract")

    phase = validate_state(state, binding, current, contract)
    original_id = state.get("recovery_of", args.id)
    if "recovery_of" in state:
        original = task_location(original_id)
        prior = load_state(original)
        if "recovery_of" in prior or not absolute_path(prior.get("contract")):
            raise ValueError("Recovery must reference an original task in this project store")
        original_contract = load_contract(prior["contract"], current)
        if original_contract.task_id != original_id:
            raise ValueError("Invalid recovery parent contract")
        validate_state(prior, {**project, "id": original.path.stem, "task_id": original_id},
                       current, original_contract)

    def fresh():
        if workspace_snapshot(current.root) != current:
            raise ValueError("Project state changed during task operation")

    if action == "execute":
        from adapters.codex.task_execution import execute_task

        return execute_task(args, state, current, project, contract, store)

    if action == "context":
        result, code = task_context(args, project)
        if args.record:
            record_retrieval(state, result)
            state["revision"] += 1
            operator_checkpoint(state, "context")
            memory.save_record(store, state, fresh)
        else:
            fresh()
            lock.verify(lock_stream)
        return result, code

    if action == "verification-plan":
        from adapters.codex.task_execution import checkout_execution, require_enrolled
        from core.quality import verification_plan

        coordination = "unavailable"
        shared = None
        with ExitStack() as stack:
            try:
                shared, pending = stack.enter_context(checkout_execution(current, existing=True))
            except FileNotFoundError:
                pass
            else:
                try:
                    require_enrolled(shared, store)
                except ValueError:
                    coordination = "not_enrolled_or_inventory_pending"
                else:
                    coordination = "clear" if pending is None else "reservation_present"
            if args.impact_map is not None and args.base is None:
                raise ValueError("--impact-map requires an explicit --base commit")
            impact = verification_plan.impact(current, contract, args.base, args.impact_map) if args.base is not None else None
            decision, next_action, checks = assess(state, current, contract, phase)
            result = {"task_id": args.id, "revision": state["revision"], "advisory_only": True,
                      "gate_outcome": decision["outcome"] if coordination == "clear" else "BLOCKED",
                      "next_action": next_action if coordination == "clear" else "inspect_checkout_coordination",
                      "coordination": coordination, "independent_review_required": contract.selected_route.independent_review,
                      "current_pass": [check for check in contract.checks if checks[check] == "PASS"],
                      "remaining_mandatory": [check for check in contract.checks if checks[check] != "PASS"],
                      "checks": verification_plan.evidence(state, current, contract, checks)}
            if impact is not None:
                result["impact"] = impact
            fresh()
            if load_contract(state["contract"], current).digest != contract.digest:
                raise ValueError("Approved contract changed during verification planning")
            lock.verify(lock_stream)
            if shared is not None:
                shared[0].verify(shared[1])
            return result, 0

    if action == "economics":
        from adapters.codex.task_execution import collect_interactive_economics

        issues = collect_interactive_economics(state, current, store, fresh)
        decision, _, checks = assess(state, current, contract, phase)
        result = economics.report(state, decision, checks, current, contract, original_id)
        if issues:
            result["interactive_telemetry_issues"] = issues
        if args.compact:
            result = economics.compact(result)
            if issues:
                result["interactive_telemetry_issues"] = issues
        else:
            result["history"] = history_references(state)
        fresh()
        lock.verify(lock_stream)
        return result, 0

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
        operation = next((name for name in ("complete", "attempt", "review", "history")
                          if getattr(args, name, None) is not None), action)
        operator_checkpoint(state, f"complete:{args.complete}" if operation == "complete" else operation)
        phase = validate_state(state, binding, current, contract)
    elif action == "resume" and args.expect_revision is not None:
        raise ValueError("Revision requires an explicit update")

    decision, next_action, checks = assess(state, current, contract, phase)
    handoff = {}
    if getattr(args, "confirm_legacy_state", None) is not None and not args.show_handoff:
        raise ValueError("--confirm-legacy-state requires --show-handoff")
    if action == "status" and getattr(args, "show_handoff", None) is not None:
        from adapters.codex.task_execution import recover_check_handoff

        if next_action != "resolve_verification":
            raise ValueError("Host handoff recovery requires the verification phase")
        handoff["verification"] = recover_check_handoff(
            state, current, contract, store, args.show_handoff, args.confirm_legacy_state,
        )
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

    return summary(state, decision, checks) | handoff, OUTCOMES[decision["outcome"]] if action == "finalize" else 0


def history_references(state):
    return [hashlib.sha256(memory.encode([state["root_identity"], state["id"], path])).hexdigest()
            for path in state["history"]]


def summary(state, decision, checks):
    public_fields = (FIELDS - {"history"}) | {
        "recovery_of", "checkpoints", "memory_retrievals", "interactive_attempts",
    }
    visible = {key: state[key] for key in public_fields if key in state}
    if "interactive_attempts" in visible:
        visible["interactive_attempts"] = [
            {key: value for key, value in attempt.items() if key != "codex_binding"}
            for attempt in visible["interactive_attempts"]
        ]
    if "execution" in state:
        native = state["execution"]
        visible["execution"] = {key: native[key] for key in (
            "id", "status", "exit_code", "elapsed_seconds", "requested_model", "original_status",
        ) if key in native} | {"usage": economics.public_usage(native["usage"])}
    if "review_usage" in state:
        visible["review_usage"] = economics.public_usage(state["review_usage"])
    return {
        **visible, "history": history_references(state),
        "assessment": decision, "checks": checks,
        "finalized": decision == state["last_decision"],
        "history_complete": False, "phase_completion": "declared",
    }


def default_store():
    return Path.home() / ".local/state/aiauto/tasks"


def task_command(args):
    try:
        if navigate.requested_sources(args) and args.task_action == "execute" and getattr(args, "interactive", None) != "start":
            raise ValueError("Select source context with task context or advance --interactive start")
        if getattr(args, "propose_knowledge", None) is not None and not args.drive:
            raise ValueError("--propose-knowledge requires --drive")
        if getattr(args, "drive", False):
            if args.allow_inference or args.native_home or args.timeout is not None:
                raise ValueError("--drive uses explicit --check-budget values and permits no native inference")
        elif getattr(args, "check_budget", None):
            raise ValueError("--check-budget requires --drive")
        if getattr(args, "check_budget", None):
            approved = {}
            for check, raw in args.check_budget:
                if check in approved:
                    raise ValueError("A check budget must be specified once")
                timeout = parse_timeout(raw)
                if not valid_timeout(timeout):
                    raise ValueError("A check budget must be positive and finite")
                approved[check] = timeout
            args.check_budget = approved
        if getattr(args, "timeout", None) is not None and (
            not valid_timeout(args.timeout) or bool(args.register_check) == args.verify_local
            or args.allow_inference or args.reconcile or args.usage
            or args.complete or args.review or args.interactive
        ):
            raise ValueError("--timeout requires --register-check or --verify-local without another action")
        exclusive = any(getattr(args, key, None) for key in ("allow_inference", "reconcile", "usage", "review"))
        interactive = getattr(args, "interactive", None)
        if interactive is not None and (
            exclusive or getattr(args, "register_check", None)
            or args.complete not in ((None, "INSPECT", "PLAN") if interactive == "start" else (None,))
        ):
            raise ValueError("--interactive combines only as --complete INSPECT|PLAN --interactive start")
        if getattr(args, "register_check", None) is not None and (
            exclusive or args.complete not in (None, "IMPLEMENT", "EXECUTE")
        ):
            raise ValueError("--register-check combines only with --complete IMPLEMENT|EXECUTE")
        if getattr(args, "daily", False) and getattr(args, "verify_local", False) and (
            exclusive or interactive is not None or getattr(args, "register_check", None) is not None
            or args.complete not in (None, "IMPLEMENT", "EXECUTE")
        ):
            raise ValueError("--verify-local combines only with --complete IMPLEMENT|EXECUTE")
        if getattr(args, "antigravity_usage", None) is not None and (
            args.complete not in ("IMPLEMENT", "EXECUTE") and interactive != "failed"
        ):
            raise ValueError("--antigravity-usage requires closing an interactive attempt")
        if getattr(args, "steps", None) is not None and (
            not getattr(args, "usage", None)
            or getattr(args, "complete", None) is not None
            or getattr(args, "interactive", None) is not None
            or getattr(args, "register_check", None) is not None
            or (getattr(args, "daily", False) and getattr(args, "verify_local", False))
        ):
            raise ValueError("--steps requires --usage without another action")
        from core.execution.project_identity import require_current

        current = workspace_snapshot(args.project)
        require_current(current)
        project = {"project": str(current.root), "root_identity": list(current.root_identity)}
        if args.task_action == "upgrade":
            from adapters.codex.task_execution import upgrade_checkout

            if args.id is not None or args.store is not None:
                raise ValueError("Use checkout-level upgrade with --include-store for custom stores")
            result, code = upgrade_checkout(args, current, project), 0
        else:
            if args.id is None:
                raise ValueError("Task ID is required")
            path = args.store or default_store()
            with memory.store_directory(path, project, create=args.task_action == "start",
                                        init_lock=args.task_action != "verification-plan" and not getattr(args, "show_handoff", None)) as store:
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
    parser.add_argument("--id", action=singleton)
    actions = parser.add_subparsers(dest="task_action", required=True)
    upgrade = actions.add_parser("upgrade", allow_abbrev=False, help="Confirm the checkout task-store inventory")
    upgrade.add_argument("--confirm-inventory", action=singleton, nargs=0, const=True)
    upgrade.add_argument("--include-store", type=Path, action="append", default=[])
    start = actions.add_parser("start", allow_abbrev=False)
    start.add_argument("--contract", required=True, type=Path, action=singleton)
    start.add_argument("--implementer-id", required=True, action=singleton)
    start.add_argument("--recovery-of", action=singleton, metavar="ORIGINAL_TASK_ID")
    status = actions.add_parser("status", allow_abbrev=False)
    status.add_argument("--show-handoff", action=singleton, metavar="CHECK")
    status.add_argument("--confirm-legacy-state", action=singleton, metavar="FINGERPRINT")
    plan = actions.add_parser("verification-plan", allow_abbrev=False)
    plan.add_argument("--base", action=singleton, metavar="FULL_COMMIT")
    plan.add_argument("--impact-map", type=Path, action=singleton)
    economics = actions.add_parser("economics", allow_abbrev=False)
    economics.add_argument("--compact", action="store_true")
    context = actions.add_parser("context", allow_abbrev=False)
    context.add_argument("--memory-store", type=Path)
    context.add_argument("--scope", required=True)
    context.add_argument("--term", action="append", default=[])
    context.add_argument("--tag", action="append", default=[])
    context.add_argument("--instruction", action="append", default=[])
    context.add_argument("--known-instruction", action="append", default=[], metavar="PATH=SHA256")
    context.add_argument("--budget", type=int, required=True)
    context.add_argument("--record", action="store_true")
    navigate.add_source_options(context)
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


    for name in ("execute", "advance"):
        execute = actions.add_parser(name, allow_abbrev=False)
        operations = execute.add_mutually_exclusive_group()
        operations.add_argument("--allow-inference", action=singleton, nargs=0, const=True)
        operations.add_argument("--reconcile", action=singleton, metavar="EXECUTION_ID")
        operations.add_argument("--usage", nargs=2, action=singleton,
                                metavar=("EXECUTION_ID_OR_REVIEW", "ROLLOUT"))
        execute.add_argument("--native-home", type=Path, action=singleton)
        execute.add_argument("--memory-store", type=Path, action=singleton)
        execute.add_argument("--scope", default=".")
        execute.add_argument("--term", action="append", default=[])
        execute.add_argument("--tag", action="append", default=[])
        execute.add_argument("--instruction", action="append", default=[])
        execute.add_argument("--known-instruction", action="append", default=[], metavar="PATH=SHA256")
        execute.add_argument("--budget", type=int, default=4096)
        execute.set_defaults(task_action="execute", daily=name == "advance",
                             memory_action="retrieve", propose_knowledge=None,
                             complete=None, review=None, interactive=None,
                             register_check=None, verify_local=name == "execute",
                             timeout=None, steps=None, antigravity_usage=None, drive=False, check_budget=None)
        if name == "advance":
            navigate.add_source_options(execute)
            execute.add_argument("--drive", action="store_true",
                                 help="Advance to the next safe task boundary with a compact result")
            execute.add_argument("--propose-knowledge", type=Path, action=singleton, metavar="FILE",
                                 help="Publish one optional candidate after current task acceptance")
            execute.add_argument("--check-budget", nargs=2, action="append", metavar=("CHECK", "SECONDS"),
                                 help="Use an already approved budget for this exact contract check")
            operations.add_argument("--complete", action=singleton)
            operations.add_argument("--review", type=Path, action=singleton)
            # Combinable with a preceding operator phase; validated in task_command.
            execute.add_argument("--interactive", choices=("start", "failed"), action=singleton)
            execute.add_argument("--register-check", action=singleton, metavar="CHECK")
            execute.add_argument("--timeout", type=parse_timeout, action=singleton, metavar="SECONDS")
            execute.add_argument("--steps", action=singleton, metavar="START:END")
            execute.add_argument("--antigravity-usage", nargs=2, action=singleton,
                                 metavar=("TRANSCRIPT", "START:END"))
            execute.add_argument("--verify-local", action="store_true",
                                 help="Run approved checks using this host's permissions")
