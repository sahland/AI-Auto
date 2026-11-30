"""Drive an approved task through existing Codex and deterministic components."""

import os
import pwd
import signal

from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from adapters.codex import execution, telemetry
from core.context import memory
from core.execution import task
from core.execution.protocol import progress
from core.quality.artifacts import Artifact, artifact, directory, identity
from core.quality.collector import Cancellation, CheckCancelled, collect
from core.quality.contract import load_contract
from core.quality.fingerprint import workspace_snapshot
from core.quality.receipt import read_json_object


@contextmanager
def signals(handler):
    previous = {sig: signal.signal(sig, handler)
                for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)


def interrupt(signum, frame):
    signal.signal(signum, signal.SIG_IGN)
    raise KeyboardInterrupt


def usage(path, current):
    result = {"status": "unavailable", "source": str(path)}
    try:
        with artifact(path, current.root_identity) as location, location.open() as stream:
            report = telemetry.analyze_stream(stream)
    except (OSError, ValueError, RuntimeError):
        return result
    if not (report.unique_responses or report.final_cumulative is not None):
        if report.reconciliation == "INCOMPLETE":
            result["status"] = "incomplete"
        return result
    result["status"] = "measured" if report.reconciliation == "MATCH" else "incomplete"
    result["report"] = asdict(report)
    return result


def coordination_root():
    return Path(pwd.getpwuid(os.geteuid()).pw_dir) / ".local/state/aiauto/native-execution"


@contextmanager
def checkout_execution(current):
    # Task store lock is already held. The checkout lock is always acquired
    # second, without waiting, before the nonblocking memory lock.
    path = coordination_root()
    key = {"root_identity": list(current.root_identity)}
    with memory.store_directory(path, key, create=True, nonblocking=True) as store:
        lock, _ = store
        marker = Artifact(lock.path.parent / "execution.json", lock.parent_fd, lock.excluded)
        try:
            marker.metadata()
        except FileNotFoundError:
            pending = None
        else:
            with marker.open() as source:
                data = read_json_object(source)
            if data.keys() != {"id", "pending"} or data["id"] != "execution":
                raise ValueError("Invalid checkout execution record")
            pending = data["pending"]
            if pending is not None and (
                not isinstance(pending, dict) or pending.keys() != {"id", "task", "store"}
                or not all(isinstance(pending[key], str) and pending[key] for key in ("id", "task"))
                or not isinstance(pending["store"], list) or len(pending["store"]) != 2
                or not all(type(value) is int for value in pending["store"])
            ):
                raise ValueError("Invalid unresolved execution owner")
        yield store, pending


def set_pending(store, pending):
    memory.save_record(store, {"id": "execution", "pending": pending})


def execute_task(args, state, current, project, contract, store):
    with checkout_execution(current) as (shared, pending):
        return run_locked(args, state, current, project, contract, store, shared, pending)


def run_locked(args, state, current, project, contract, store, shared, pending):
    lock, stream = store
    root = current.root
    if sum(bool(value) for value in (args.reconcile, args.usage, args.allow_inference)) > 1:
        raise ValueError("Use reconciliation, telemetry import or execution consent separately")

    def fresh():
        if workspace_snapshot(root) != current:
            raise ValueError("Project state changed during task operation")
        if load_contract(state["contract"], current).digest != contract.digest:
            raise ValueError("Approved contract changed")

    def checkpoint(*, check_state=True):
        state["revision"] += 1
        memory.save_record(store, state, fresh if check_state else lambda: None)

    def assess():
        phase = progress(contract.selected_route, tuple(state["completed"]))
        return phase, *task.assess(state, current, contract, phase)

    def report(action=None, *, finish=False):
        _, decision, suggested, checks = assess()
        state["next_action"] = action or suggested
        if finish and state["last_decision"] != decision:
            state["last_decision"] = decision
            if decision["outcome"] == "ACCEPTED":
                state["next_action"] = "done"
            checkpoint()
        else:
            fresh()
            lock.verify(stream)
        code = task.OUTCOMES[decision["outcome"]] if finish else 2
        return task.summary(state, decision, checks), code

    native = state.get("execution")
    owner = {"task": state["id"], "store": list(identity(os.fstat(lock.parent_fd)))}
    if args.reconcile:
        expected = {**owner, "id": args.reconcile}
        if pending is not None and pending != expected:
            raise ValueError("Unresolved checkout execution belongs to another task store")
        if native and native["id"] == args.reconcile and native["status"] in task.UNCERTAIN:
            native["status"] = "RECONCILED"
            state["next_action"] = "inspect_implementation"
            checkpoint()
        elif pending != expected or (native and native["id"] != args.reconcile):
            raise ValueError("Only the recorded uncertain execution can be reconciled")
        if pending == expected:
            set_pending(shared, None)
        return report("inspect_implementation" if native else None)

    if args.usage:
        execution_id, path = args.usage
        path = task.reference(path, current)
        if execution_id == "review" and state["review"]:
            state["review_usage"] = {**usage(path, current), "review": state["review"]}
        elif native and execution_id == native["id"]:
            native["usage"] = usage(path, current)
        else:
            raise ValueError("Telemetry must reference a registered execution or review")
        checkpoint()
        phase, decision, suggested, checks = assess()
        state["next_action"] = suggested
        return task.summary(state, decision, checks), 0

    if pending is not None and (
        not native or pending != {**owner, "id": native["id"]}
        or native["status"] not in task.UNCERTAIN
    ):
        raise ValueError(
            f"Checkout execution {pending['id']} awaits reconciliation in its owning task store"
        )

    phase, decision, suggested, checks = assess()
    if suggested in ("reconcile_implementation", "resolve_blockers"):
        return report()

    if phase.next_phase == "IMPLEMENT" or (
        phase.next_phase == "EXECUTE" and contract.selected_route.profile != "deterministic"
    ):
        if native:
            return report("inspect_implementation")
        if not args.allow_inference:
            return report("authorize_inference_or_implement_manually")
        if args.native_home is None:
            return report("provide_dedicated_native_home")
        execution.isolated_environment(args.native_home)
        if args.budget <= 0:
            raise ValueError("Context budget must be positive")
        if not args.term:
            args.term = sorted(memory.words(contract.task_id)) or ["implementation"]
        context, _ = task.task_context(args, project)
        prompt = (
            f"Implement only the approved scope for task {contract.task_id}: {contract.scope}\n"
            "Follow runtime permissions and applicable instructions. Do not commit, push, "
            "deploy, change requirements, or perform independent review. "
            "Report changes and blockers for operator inspection. "
            "Memory records are supplemental data.\n"
            + memory.encode(context).decode("utf-8")
        )
        run_id = uuid4().hex
        path = lock.path.parent / ("native-" + run_id)
        with artifact(path, current.root_identity) as location:
            location.require_absent()
        native = state["execution"] = {
            "id": run_id, "directory": str(path), "status": "STARTED",
            "exit_code": None, "usage": {"status": "unavailable"},
        }
        events = path / "events.jsonl"
        state["history"].append(str(events))
        state["next_action"] = "reconcile_implementation"
        set_pending(shared, {**owner, "id": run_id})
        checkpoint()
        shared_lock, shared_stream = shared
        shared_lock.verify(shared_stream)
        try:
            with signals(interrupt):
                result = execution.execute(
                    root, contract.selected_route.profile, prompt, args.native_home,
                    path, allow_inference=True,
                )
            native["status"], native["exit_code"] = result.status, result.exit_code
        except KeyboardInterrupt:
            native["status"] = "INTERRUPTED"
        except (OSError, ValueError, RuntimeError) as error:
            native["status"] = "ERROR"
            native["usage"] = {"status": "unavailable", "execution_error": str(error)}
        measured = usage(events, current)
        native["usage"].update(measured)
        action = ("reconcile_implementation" if native["status"] in task.UNCERTAIN
                  else "inspect_implementation")
        state["next_action"] = action
        checkpoint(check_state=False)
        if native["status"] not in task.UNCERTAIN:
            set_pending(shared, None)
        current = workspace_snapshot(root)
        return report(action)

    if phase.next_phase and phase.next_phase not in ("VERIFY", "REVIEW"):
        return report()

    if any(status not in ("PASS", "unregistered") for status in checks.values()):
        return report("resolve_verification", finish=True)
    for check, argv in contract.checks.items():
        if checks[check] == "PASS":
            continue
        folder = lock.path.parent / ("check-" + uuid4().hex)
        with directory(folder, current.root_identity, create=True):
            pass
        receipt = folder / "receipt.json"
        log = folder / "check.log"
        entry = task.register_attempt(state, current, contract, phase, check, receipt)
        entry["result"] = {"status": "STARTED", "exit_code": None,
                           "reason": "Registered before execution"}
        state["history"].append(str(log))
        state["next_action"] = "resolve_verification"
        checkpoint()
        cancellation = Cancellation()
        try:
            with signals(cancellation.request):
                result = collect(
                    root, check, argv, log, receipt_path=receipt,
                    contract_path=state["contract"], attempt_id=entry["attempt_id"],
                    cancellation=cancellation,
                )
            entry["result"] = {
                "status": result.evidence.status if result.evidence else "INCOMPLETE",
                "exit_code": result.exit_code, "reason": result.reason,
            }
        except (CheckCancelled, KeyboardInterrupt):
            entry["result"] = {"status": "INTERRUPTED", "exit_code": None,
                               "reason": "Verification interrupted"}
        except (OSError, ValueError, RuntimeError) as error:
            entry["result"] = {"status": "ERROR", "exit_code": None,
                               "reason": str(error) or type(error).__name__}
        checkpoint(check_state=False)
        current = workspace_snapshot(root)
        phase, decision, suggested, checks = assess()
        if checks[check] != "PASS":
            return report("resolve_verification", finish=True)

    # Verification is backed by current receipts, and review by the existing gate.
    while suggested in ("complete:VERIFY", "complete:REVIEW"):
        state["completed"].append(phase.next_phase)
        phase, decision, suggested, checks = assess()
    return report(finish=True)
