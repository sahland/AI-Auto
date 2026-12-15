"""Drive an approved task through existing Codex and deterministic components."""

import copy
import hashlib
import os
import re
import signal
import subprocess
import sys
import time

from contextlib import ExitStack, contextmanager, nullcontext
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from adapters.codex import execution, interactive as interactive_telemetry, telemetry
from core.context import memory, navigate
from core.platform_support import (HANDLED_SIGNALS, coordination_home, directory_stat,
                                   host_command, list_directory)
from core.execution import task
from core.execution.protocol import progress
from core.measurement import economics
from core.measurement.economics import public_usage
from core.quality.artifacts import Artifact, artifact, artifact_path, directory, identity
from core.quality.collector import Cancellation, CheckCancelled, collect
from core.quality.contract import load_contract
from core.quality.fingerprint import workspace_snapshot
from core.quality.receipt import DEFAULT_TIMEOUT, read_json_object


@contextmanager
def signals(handler):
    previous = {sig: signal.signal(sig, handler)
                for sig in HANDLED_SIGNALS}
    try:
        yield
    finally:
        for sig, old in previous.items():
            signal.signal(sig, old)


def interrupt(signum, frame):
    signal.signal(signum, signal.SIG_IGN)
    raise KeyboardInterrupt


def usage(path, current):
    result = {"source": str(path), "source_type": "operator", "status": "unverified"}
    try:
        with artifact(path, current.root_identity) as location, location.open() as stream:
            report = telemetry.analyze_stream(stream)
    except (OSError, ValueError, RuntimeError):
        return result
    return telemetry.usage_observation(report) | result


class AttributionConflict(ValueError):
    pass


def _valid_ag_claim(entry):
    if not isinstance(entry, dict) or entry.keys() - {"observation_digest"} != {"task", "store", "attempt", "start_step", "end_step"}:
        return False
    store = entry["store"]
    start, end = entry["start_step"], entry["end_step"]
    return (
        task.nonempty(entry["task"]) and task.nonempty(entry["attempt"])
        and isinstance(store, list) and len(store) == 2 and all(type(v) is int for v in store)
        and type(start) is int and type(end) is int and 0 <= start <= end
        and ("observation_digest" not in entry or task.valid_state(entry["observation_digest"]))
    )


def interactive_antigravity_usage(path, step_range, shared, owner, attempt_id, existing_usage=None, *,
                                  require_endpoints=False, current=None):
    from adapters.antigravity import telemetry as ag_telemetry

    start_step, end_step = ag_telemetry.parse_step_range(step_range)
    data = ag_telemetry.analyze_scoped_file(path, start_step, end_step, require_endpoints=require_endpoints)
    scoped = data["scoped"]
    conversation = data["conversation"]
    if scoped["status"] == "NO_DATA":
        raise ValueError("No Antigravity model steps found in the requested step range")

    conv_key = data["conversation_key"]
    if existing_usage is not None and (
        existing_usage["binding_ref"] != conv_key
        or existing_usage["step_range"] != [start_step, end_step]
    ):
        raise AttributionConflict(
            "Attempt already has attributed telemetry for a different transcript or step range"
        )

    status = "scoped_inferred" if scoped["status"] == "MEASURED" else "incomplete"
    scoped_summary = {
        key: scoped[key]
        for key in (
            "status", "unique_steps", "duplicate_steps", "conflicting_steps",
            "incomplete_steps", "malformed_records", "invalid_records", "models", "usage",
        )
    }
    observation_digest = hashlib.sha256(memory.encode(scoped_summary)).hexdigest()

    claim_id = "ag-telemetry-" + conv_key
    if current is not None:
        interactive_telemetry.require_no_historical_claim(current, claim_id)
    lock, _ = shared
    location = Artifact(lock.path.parent / (claim_id + ".json"), lock.parent_fd, lock.excluded)
    claim_entry = {
        **owner, "attempt": attempt_id, "start_step": start_step, "end_step": end_step,
        "observation_digest": observation_digest,
    }
    try:
        location.metadata()
    except FileNotFoundError:
        claims = []
    else:
        with location.open() as stream:
            existing = read_json_object(stream)
        claims = existing.get("claims")
        if existing.get("id") != claim_id or not isinstance(claims, list) or not all(_valid_ag_claim(c) for c in claims):
            raise ValueError("Invalid Antigravity telemetry claim record")

    duplicate = False
    for prior in claims:
        same_owner = (
            prior["task"] == owner["task"]
            and prior["store"] == owner["store"]
            and prior["attempt"] == attempt_id
        )
        p_start, p_end = prior["start_step"], prior["end_step"]
        if same_owner and (p_start, p_end) == (start_step, end_step):
            if prior.get("observation_digest", observation_digest) != observation_digest:
                raise AttributionConflict("Transcript counters conflict with the existing claim")
            duplicate = True
            continue
        if same_owner:
            raise AttributionConflict(
                "Attempt already has attributed steps for this transcript"
            )
        if p_start <= end_step and start_step <= p_end:
            raise AttributionConflict(
                "Transcript step range overlaps an already attributed task or attempt"
            )

    if existing_usage is not None:
        if existing_usage["status"] != status or existing_usage["scoped"] != scoped_summary:
            raise AttributionConflict(
                "Transcript counters in the attributed step range conflict with the recorded observation"
            )
        return existing_usage

    # Publish the attempt binding first. A crash before task or conversation publication
    # can be retried only against the same source, boundaries, and measured counters.
    attempt_key = "ag-interactive-" + hashlib.sha256(memory.encode([owner, attempt_id])).hexdigest()
    attempt_location = Artifact(lock.path.parent / (attempt_key + ".json"),
                                lock.parent_fd, lock.excluded)
    expected = {"id": attempt_key, "conversation": conv_key, "claim": claim_entry}
    try:
        with attempt_location.open() as stream:
            prior_binding = read_json_object(stream)
    except FileNotFoundError:
        memory.save_record(shared, expected)
    else:
        if prior_binding != expected:
            raise AttributionConflict("Attempt already has a different transcript observation")

    if not duplicate:
        memory.save_record(shared, {"id": claim_id, "claims": [*claims, claim_entry]})

    return {
        "runtime": "antigravity",
        "status": status,
        "attribution": "operator_scoped",
        "counter_semantics": "inferred",
        "step_range": [start_step, end_step],
        "binding_ref": conv_key,
        "scoped": scoped_summary,
        "conversation": {
            key: conversation[key]
            for key in ("status", "unique_steps", "models", "usage")
        },
    }


def native_usage(native, current, shared, owner, *, rollout=None):
    events = Path(native["directory"]) / "events.jsonl"
    prior = native["usage"]
    observed = telemetry.native_observation(events, native["codex_home"], current, rollout=rollout)
    if (rollout is None and observed.get("discovery") == "rollout-unavailable"
            and prior.get("binding_ref") and Path(prior["source"]).exists()):
        observed = telemetry.native_observation(
            events, native["codex_home"], current, rollout=prior["source"],
        )
    thread = observed.get("thread_id")
    recorded_thread = native.get("thread_id") or prior.get("thread_id")
    if recorded_thread is not None and thread is not None and thread != recorded_thread:
        raise AttributionConflict("Native telemetry disagrees with the recorded exec identity")
    if rollout is not None and observed.get("discovery") != "matched":
        raise ValueError("Rollout does not match the recorded native exec identity")
    if thread is not None:
        try:
            interactive_telemetry.require_no_historical_claim(current, *interactive_telemetry.codex_claim_keys(thread))
            interactive_telemetry.require_no_claim(shared, "codex-interactive-", thread)
        except ValueError as error:
            raise AttributionConflict(str(error)) from error
        native["thread_id"] = thread
    if observed.get("discovery") != "matched":
        if "stream_usage" in observed:
            observed["provisional"] = True
        return observed

    # The checkout lock serializes claims across task records and stores.
    # Publish the claim first so an interrupted task checkpoint cannot free it.
    key, location = interactive_telemetry.thread_claim(shared, "telemetry-", thread)
    claim = {**owner, "id": key, "attempt": native["id"], "session": observed["session_id"]}
    try:
        location.metadata()
    except FileNotFoundError:
        memory.save_record(shared, claim)
    else:
        with location.open() as stream:
            previous = read_json_object(stream)
        if previous != claim:
            raise AttributionConflict("Rollout already attributed to a different execution or session")
    observed["binding_ref"] = key.removeprefix("telemetry-")
    terminal = (native["status"] == "PROCESS_COMPLETED" and native["exit_code"] == 0
                and observed["completed"])
    if observed["status"] == "measured" and not terminal:
        observed["status"] = "incomplete"
    observed["provisional"] = observed["status"] != "measured" and (
        "report" in observed or "stream_usage" in observed
    )
    # Copies with identical observations do not create an update.
    if {k: v for k, v in observed.items() if k != "source"} == {
        k: v for k, v in prior.items() if k != "source"
    }:
        return prior
    if public_usage(prior)["status"] == "measured":
        raise AttributionConflict("Rollout conflicts with the terminal measurement already recorded")
    return observed


def discover_usage(native, current, shared, owner):
    try:
        return native_usage(native, current, shared, owner)
    except AttributionConflict:
        return {"status": "incomplete", "discovery": "attribution-conflict"}
    except (OSError, ValueError, RuntimeError):
        return {"status": "incomplete", "discovery": "binding-unavailable"}


def coordination_root():
    return coordination_home() / ".local/state/aiauto/native-execution"


@contextmanager
def checkout_execution(current, *, existing=False):
    # Task store lock is already held. The checkout lock is always acquired
    # second, without waiting, before the nonblocking memory lock.
    path = coordination_root()
    key = {"root_identity": list(current.root_identity)}
    with memory.store_directory(path, key, create=not existing, nonblocking=True, init_lock=not existing) as store:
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
                not isinstance(pending, dict)
                or pending.keys() - {"kind"} != {"id", "task", "store"}
                or pending.get("kind", "native") not in ("native", "interactive")
                or not all(isinstance(pending[key], str) and pending[key] for key in ("id", "task"))
                or not isinstance(pending["store"], list) or len(pending["store"]) != 2
                or not all(type(value) is int for value in pending["store"])
            ):
                raise ValueError("Invalid unresolved execution owner")
        yield store, pending


def set_pending(store, pending):
    memory.save_record(store, {"id": "execution", "pending": pending})


def store_identity(store):
    return list(identity(directory_stat(store[0].parent_fd)))


def upgrade_record(shared):
    lock, _ = shared
    marker = Artifact(lock.path.parent / "upgrade.json", lock.parent_fd, lock.excluded)
    try:
        marker.metadata()
    except FileNotFoundError:
        return None
    with marker.open() as stream:
        data = read_json_object(stream)
    keys = data.keys()
    if data.get("id") == "upgrade":
        if keys == {"id", "inventory"}:
            inventory = data["inventory"]
            if (isinstance(inventory, list) and inventory and all(map(task.absolute_path, inventory))
                    and len(inventory) == len(set(inventory))):
                return data
        elif keys == {"id", "stores"}:
            stores = data["stores"]
            if isinstance(stores, list) and stores and all(
                isinstance(item, list) and len(item) == 2 and all(type(value) is int for value in item)
                for item in stores
            ):
                return data
    raise ValueError("Invalid checkout upgrade record")


def check_legacy_attempts(store, project, ordinal):
    lock, _ = store
    for name in sorted(list_directory(lock.parent_fd)):
        if not re.fullmatch(r"[a-f0-9]{64}\.json", name):
            continue
        location = Artifact(lock.path.parent / name, lock.parent_fd, lock.excluded)
        state = task.load_state(location)
        task_id = state.get("task_id")
        if (state.get("schema_version") != 2 or not task.nonempty(task_id)
                or state.get("id") != location.path.stem
                or hashlib.sha256(task_id.encode("utf-8")).hexdigest() != location.path.stem
                or any(state.get(key) != value for key, value in project.items())
                or not task.valid_interactive_attempts(state)):
            raise ValueError(f"Invalid task record in inventory store {ordinal}")
        for attempt in state.get("interactive_attempts", []):
            if attempt["status"] == "STARTED":
                raise ValueError(
                    f"Inventory store {ordinal}, task {task_id}, attempt {attempt['id']} "
                    "requires explicit reconciliation"
                )


def upgrade_checkout(args, current, project):
    if not args.confirm_inventory:
        raise ValueError("Use --confirm-inventory to confirm all known task stores")
    default = artifact_path(task.default_store())
    paths = tuple(dict.fromkeys((default, *map(artifact_path, args.include_store))))
    announced = {"id": "upgrade", "inventory": [str(path) for path in paths]}

    # Publish before opening or scanning any task store. This checkout-only
    # section releases its lock before acquiring task store locks below.
    with checkout_execution(current) as (shared, _):
        prior = upgrade_record(shared)
        if prior and not set(prior.get("inventory", ())) <= set(announced["inventory"]):
            raise ValueError("Retry the upgrade with the complete pending inventory")
        if prior != announced:
            memory.save_record(shared, announced)

    with ExitStack() as stack:
        # Store locks precede the nonblocking checkout lock, as in normal execution.
        stores = {}
        for path in sorted(paths):
            try:
                stores[path] = stack.enter_context(memory.store_directory(
                    path, project, create=path == default, nonblocking=True,
                ))
            except memory.MissingStore:
                raise ValueError(
                    f"Inventory store {paths.index(path) + 1} has no task namespace for this checkout. "
                    "Run task start with --store for that store first, then retry the upgrade "
                    "with the complete inventory"
                ) from None
        shared, pending = stack.enter_context(checkout_execution(current))
        if upgrade_record(shared) != announced:
            raise ValueError("Checkout upgrade inventory changed. Retry with the complete inventory")
        if pending is not None:
            raise ValueError(f"Checkout execution {pending['id']} requires explicit reconciliation")
        for ordinal, path in enumerate(paths, start=1):
            check_legacy_attempts(stores[path], project, ordinal)

        def fresh():
            if workspace_snapshot(current.root) != current:
                raise ValueError("Project state changed during checkout upgrade")
            for lock, stream in stores.values():
                lock.verify(stream)

        # Replace pending state only after validation with all locks held.
        memory.save_record(shared, {
            "id": "upgrade", "stores": [store_identity(stores[path]) for path in paths],
        }, fresh)
    return {"outcome": "UPGRADED", "stores": len(paths)}


def require_enrolled(shared, store):
    upgrade = upgrade_record(shared)
    if upgrade is None:
        raise ValueError("Checkout upgrade required. Confirm the complete task-store inventory")
    if "inventory" in upgrade:
        raise ValueError("Checkout upgrade is pending. Validate the complete pending inventory")
    if store_identity(store) not in upgrade["stores"]:
        raise ValueError("Task store is outside the confirmed checkout upgrade inventory")


def execute_task(args, state, current, project, contract, store):
    with checkout_execution(current) as (shared, pending):
        if not args.reconcile:
            require_enrolled(shared, store)
        return run_locked(args, state, current, project, contract, store, shared, pending)


@contextmanager
def host_checkout(current, store):
    with checkout_execution(current, existing=True) as (shared, pending):
        require_enrolled(shared, store)
        if pending is not None:
            raise ValueError("Unresolved checkout execution requires reconciliation before host verification")
        yield shared
        shared[0].verify(shared[1])


def pending_interactive_usage(state):
    return [entry for entry in state.get("interactive_attempts", [])
            if entry.get("codex_binding", {}).get("end")
            and not any(key in entry for key in ("codex_usage", "usage"))]


def refresh_interactive_usage(state, current, shared, owner):
    changed = False
    issues = {}
    for entry in pending_interactive_usage(state):
        try:
            observation = interactive_telemetry.claim(entry["codex_binding"], entry["id"], current, shared, owner)
        except (OSError, ValueError, TypeError, RuntimeError, KeyError):
            issues[entry["id"]] = "unavailable_or_conflicting_rollout"
            continue
        if observation is None:
            continue
        entry["codex_usage"] = observation
        changed = True
    return changed, issues


def collect_interactive_economics(state, current, store, fresh):
    pending = pending_interactive_usage(state)
    if not pending:
        return {}
    candidate = copy.deepcopy(state)
    try:
        with checkout_execution(current, existing=True) as (shared, _):
            require_enrolled(shared, store)
            owner = {"task": state["id"], "store": store_identity(store)}
            changed, issues = refresh_interactive_usage(candidate, current, shared, owner)
            if changed:
                candidate["revision"] += 1
                def verify():
                    fresh()
                    shared[0].verify(shared[1])

                memory.save_record(store, candidate, verify)
                state.update(candidate)
            return issues
    except (OSError, ValueError, RuntimeError):
        return {entry["id"]: "collection_unavailable" for entry in pending}



def run_locked(args, state, current, project, contract, store, shared, pending):
    lock, stream = store
    root = current.root
    boundary = None
    interactive_issues = {}
    budgets = args.check_budget or {}
    if set(budgets) - contract.checks.keys():
        raise ValueError("Every check budget must name an exact approved contract check")
    if args.drive and args.register_check and set(budgets) != {args.register_check}:
        raise ValueError("Explicit driven registration requires the approved budget for that check only")

    def verify_custody():
        lock.verify(stream)
        shared[0].verify(shared[1])

    def fresh():
        if workspace_snapshot(root) != current:
            raise ValueError("Project state changed during task operation")
        if load_contract(state["contract"], current).digest != contract.digest:
            raise ValueError("Approved contract changed")
        verify_custody()

    def checkpoint(*, check_state=True, operator=None):
        state["revision"] += 1
        if operator:
            task.operator_checkpoint(state, operator)
        memory.save_record(store, state, fresh if check_state else verify_custody)

    def assess():
        phase = progress(contract.selected_route, tuple(state["completed"]))
        return phase, *task.assess(state, current, contract, phase)

    def report(action=None, *, finish=False, handoff=None, changed=False, authorization=None, reason=None):
        phase, decision, suggested, checks = assess()
        state["next_action"] = action or suggested
        if finish and (changed or state["last_decision"] != decision):
            state["last_decision"] = decision
            if decision["outcome"] == "ACCEPTED":
                state["next_action"] = "done"
            checkpoint()
        else:
            fresh()
            lock.verify(stream)
        code = task.OUTCOMES[decision["outcome"]] if finish else 2
        if args.daily:
            result = {key: state[key] for key in ("task_id", "revision", "next_action")}
            result["outcome"] = decision["outcome"]
            if args.drive:
                result["phase"] = phase.next_phase
                result["stop_reason"] = reason or ("accepted" if state["next_action"] == "done"
                                                   else state["next_action"])
                problems = {check: status for check, status in checks.items()
                            if status not in ("PASS", "unregistered")}
                if handoff:
                    problems.pop(handoff["check_id"], None)
                if problems:
                    result["verification_issues"] = problems
                if authorization:
                    result["authorization"] = authorization
            else:
                result.update(checks=checks, history=task.history_references(state))
            if native:
                result["native"] = {key: native[key] for key in ("id", "status")}
                visible = public_usage(native["usage"])
                result["native"]["usage"] = visible["status"]
                result["native"].update({key: visible[key] for key in ("discovery", "provisional", "binding_ref")
                                         if key in visible})
            if active:
                result["interactive_attempt"] = active["id"]
            if boundary:
                result["telemetry_boundary"] = boundary
            if interactive_issues:
                result["interactive_telemetry_issues"] = interactive_issues
            if handoff:
                result["verification"] = handoff
            if state["next_action"] == "done":
                # Fold the final compact report into the closing call; usage stays as recorded.
                result["economics"] = economics.compact(economics.report(
                    state, decision, checks, current, contract,
                    state.get("recovery_of", state["task_id"]),
                ))
            if args.propose_knowledge is not None:
                if state["next_action"] != "done" or state["last_decision"] != decision:
                    result["knowledge"] = {"status": "deferred_until_acceptance"}
                else:
                    try:
                        result["knowledge"] = memory.propose_task_knowledge(
                            args.propose_knowledge, task.memory_store_path(args), current, project,
                            {"task_id": contract.task_id, "contract_digest": contract.digest,
                             "accepted_state": decision["state_id"], "acceptance_revision": state["revision"],
                             "task_record_sha256": hashlib.sha256(memory.encode(state)).hexdigest()}, fresh,
                        )
                    except (OSError, ValueError, TypeError, RuntimeError, subprocess.SubprocessError) as error:
                        result["knowledge"] = {"status": "proposal_failed", "reason": str(error)[:200]}
            return result, code
        return task.summary(state, decision, checks), code

    native = state.get("execution")
    owner = {"task": state["id"], "store": store_identity(store)}

    def refresh_usage():
        if (not native or not native.get("codex_home")
                or public_usage(native["usage"])["status"] in ("measured", "unverified")):
            return False
        observed = discover_usage(native, current, shared, owner)
        disappeared = observed["discovery"] in ("stream-unavailable", "rollout-unavailable")
        if observed == native["usage"] or (disappeared and native["usage"].get("discovery") == "matched"):
            return False
        native["usage"] = observed
        return True

    interactive = state.get("interactive_attempts", [])
    active = interactive[-1] if interactive and interactive[-1]["status"] == "STARTED" else None
    owns_interactive = bool(active and pending == {**owner, "id": active["id"], "kind": "interactive"})
    if args.complete is not None and args.complete not in ("INSPECT", "PLAN", "IMPLEMENT", "EXECUTE"):
        raise ValueError("Declare only INSPECT, PLAN, IMPLEMENT or EXECUTE. VERIFY and REVIEW require validated evidence")
    if pending and pending.get("kind") == "interactive":
        if any(pending[key] != value for key, value in owner.items()):
            raise ValueError("Unresolved checkout execution belongs to another task store")
        if args.reconcile:
            if pending["id"] != args.reconcile or (active and not owns_interactive):
                raise ValueError("Reconciliation requires the exact interactive attempt")
            if not any(item["id"] == args.reconcile for item in interactive):
                state.setdefault("interactive_attempts", []).append({
                    "id": args.reconcile, "status": "INTERRUPTED",
                })
            elif active:
                active["status"] = "INTERRUPTED"
                active = None
            checkpoint(operator="reconcile_interactive")
            set_pending(shared, None)
            recovery_action = ("inspect_implementation" if native
                               else "authorize_inference_or_implement_manually")
            return report(recovery_action if assess()[0].next_phase in ("IMPLEMENT", "EXECUTE") else None)
        if not owns_interactive:
            raise ValueError(f"Interactive attempt {pending['id']} requires explicit reconciliation")
    elif active:
        # Pre-ownership records require explicit closure before further implementation.
        if pending is None and args.reconcile == active["id"]:
            active["status"] = "INTERRUPTED"
            active = None
            checkpoint(operator="reconcile_interactive")
            return report()
        raise ValueError(f"Interactive attempt {active['id']} requires explicit reconciliation")

    if args.reconcile:
        expected = {**owner, "id": args.reconcile}
        if pending is not None and pending != expected:
            raise ValueError("Unresolved checkout execution belongs to another task store")
        if native and native["id"] == args.reconcile and native["status"] in task.UNCERTAIN:
            native["original_status"] = native["status"]
            native["status"] = "RECONCILED"
            refresh_usage()
            state["next_action"] = "inspect_implementation"
            checkpoint(operator="reconcile")
        elif pending != expected or (native and native["id"] != args.reconcile):
            raise ValueError("Only the recorded uncertain execution can be reconciled")
        if pending == expected:
            if native is None:
                checkpoint(operator="reconcile")
            set_pending(shared, None)
        return report("inspect_implementation" if native else None)

    if pending is not None and not owns_interactive and (
        not native or pending != {**owner, "id": native["id"]}
        or native["status"] not in task.UNCERTAIN
    ):
        raise ValueError(
            f"Checkout execution {pending['id']} awaits reconciliation in its owning task store"
        )

    if args.usage:
        execution_id, path = args.usage
        interactive_match = next(
            (item for item in state.get("interactive_attempts", []) if item["id"] == execution_id),
            None,
        )
        if execution_id == "review" and state["review"]:
            if getattr(args, "steps", None) is not None:
                raise ValueError("--steps applies only to interactive Antigravity attempts")
            target, key = state, "review_usage"
        elif native and execution_id == native["id"]:
            if getattr(args, "steps", None) is not None:
                raise ValueError("--steps applies only to interactive Antigravity attempts")
            target, key = native, "usage"
        elif interactive_match is not None:
            if "codex_binding" in interactive_match:
                raise AttributionConflict("Attempt is already bound to interactive Codex telemetry")
            if not getattr(args, "steps", None):
                raise ValueError(
                    "Interactive Antigravity telemetry requires explicit --steps START:END boundaries"
                )
            observed = interactive_antigravity_usage(
                path, args.steps, shared, owner, interactive_match["id"],
                existing_usage=interactive_match.get("usage"), current=current,
            )
            if interactive_match.get("usage") != observed:
                interactive_match["usage"] = observed
                checkpoint(operator="usage")
            result, _ = report()
            return result, 0
        else:
            raise ValueError("Telemetry must reference a registered execution, interactive attempt, or review")
        if key == "usage" and native.get("codex_home"):
            observed = native_usage(native, current, shared, owner, rollout=path)
        else:
            try:
                path = task.reference(path, current)
            except (OSError, ValueError, RuntimeError):
                raise ValueError("Legacy telemetry artifact is unavailable") from None
            observed = usage(path, current)
        if target.get(key) != observed:
            target[key] = observed
            checkpoint(operator="usage")
        result, _ = report()
        return result, 0

    phase, decision, suggested, checks = assess()
    refreshed, interactive_issues = refresh_interactive_usage(state, current, shared, owner)
    if refresh_usage() or refreshed:
        checkpoint()

    if suggested in ("reconcile_implementation", "resolve_blockers"):
        if args.complete or args.review or args.interactive or args.register_check:
            raise ValueError("Resolve the current task blocker before recording progress")
        return report()

    # Validate a combined declaration fully before recording any of it.
    target = phase
    if args.complete and (args.interactive or args.register_check):
        if phase.next_phase != args.complete:
            raise ValueError("Only the next protocol phase can be recorded")
        target = progress(contract.selected_route, (*state["completed"], args.complete))
        if args.register_check and (
            args.register_check not in contract.checks
            or target.next_phase not in ("VERIFY", "REVIEW")
        ):
            raise ValueError("Check registration requires an approved check at the verification phase")
    context = None
    if args.interactive == "start":
        if active is not None or target.next_phase not in ("IMPLEMENT", "EXECUTE"):
            raise ValueError("Interactive checkpoint must match the current implementation attempt")
        if args.term or args.tag or args.instruction or navigate.requested_sources(args):
            if args.budget <= 0:
                raise ValueError("Context budget must be positive")
            # Read-only retrieval precedes every state change in this invocation.
            context, _ = task.task_context(args, project)

    def close_boundary(entry):
        binding = entry.get("codex_binding")
        if args.antigravity_usage:
            try:
                if binding is not None:
                    raise AttributionConflict("Attempt is already bound to interactive Codex telemetry")
                path, steps = args.antigravity_usage
                entry["usage"] = interactive_antigravity_usage(
                    path, steps, shared, owner, entry["id"], existing_usage=entry.get("usage"),
                    require_endpoints=True, current=current
                )
            except (OSError, ValueError, TypeError, RuntimeError):
                interactive_issues[entry["id"]] = "unavailable_or_conflicting_transcript"

        if binding and interactive_telemetry.matches_session(binding):
            binding["end"] = uuid4().hex
            return binding["end"] + ":end"
        return None

    if args.complete or args.review:
        if args.antigravity_usage and not owns_interactive:
            interactive_issues["attempt"] = "missing_interactive_attempt"
        task.update(SimpleNamespace(complete=args.complete, review=args.review, attempt=None),
                    state, current, contract, phase, owns_interactive=owns_interactive)
        if owns_interactive and active["status"] == "INSPECTED":
            boundary = close_boundary(active)
        state["next_action"] = assess()[2]
        checkpoint(operator=f"complete:{args.complete}" if args.complete else "review")
        if owns_interactive and active["status"] == "INSPECTED":
            set_pending(shared, None)
            active = None
        phase, decision, suggested, checks = assess()

    implementing = phase.next_phase == "IMPLEMENT" or (
        phase.next_phase == "EXECUTE" and contract.selected_route.profile != "deterministic"
    )
    interactive_started = active is not None
    if args.interactive:
        if phase.next_phase not in ("IMPLEMENT", "EXECUTE") or (
            (args.interactive == "failed") != interactive_started
        ):
            raise ValueError("Interactive checkpoint must match the current implementation attempt")
        if args.interactive == "start":
            attempt_id = uuid4().hex
            set_pending(shared, {**owner, "id": attempt_id, "kind": "interactive"})
            active = {"id": attempt_id, "status": "STARTED"}
            binding = interactive_telemetry.discover(current)
            if binding is not None:
                active["codex_binding"] = binding
                boundary = binding["start"] + ":start"
            state.setdefault("interactive_attempts", []).append(active)
        else:
            active["status"] = "FAILED"
            boundary = close_boundary(active)
            active = None
        action = "inspect_implementation" if args.interactive == "start" else suggested
        state["next_action"] = action
        if context is not None:
            task.record_retrieval(state, context)
            task.operator_checkpoint(state, "context")
        checkpoint(operator=f"interactive:{args.interactive}")
        if args.interactive == "failed":
            set_pending(shared, None)
        result, code = report(action)
        if context is not None:
            result["context"] = context
        return result, code

    def handoff(check, timeout):
        entry, log = register_check(state, current, contract, phase, lock, check, timeout, bind_workspace=True)
        checkpoint(operator="register-check")
        approved = {"kind": "exact_host_command", "check_id": check} if args.drive else None
        return report("run_registered_check", handoff=verification_handoff(root, state, contract, entry, log, lock),
                      authorization=approved)

    if args.register_check:
        if phase.next_phase not in ("VERIFY", "REVIEW") and "VERIFY" not in phase.completed:
            raise ValueError("Check registration requires the verification phase")
        if checks.get(args.register_check) == "PASS":
            raise ValueError("The approved check already has current passing evidence")
        if args.register_check not in checks:
            raise ValueError("Expected an approved check identifier")
        if args.drive:
            check = args.register_check
            first = next(name for name, status in checks.items() if status != "PASS")
            if check != first or any(status not in ("PASS", "unregistered") for name, status in checks.items()
                                     if name != check):
                return report("resolve_verification", reason="earlier_or_conflicting_verification")
            previous = next((entry for entry in reversed(state["attempts"]) if entry["check_id"] == check), None)
            if previous is not None:
                recorded = previous.get("result", {})
                local_terminal = (
                    recorded.get("status") in ("PASS", "FAIL", "TIMEOUT", "INCOMPLETE")
                    and recorded.get("reason") != task.ARCHIVED_RECEIPT_REASON
                )
                verified_terminal = checks[check] in ("check_failed", "check_timed_out", "check_incomplete")
                if not (local_terminal or verified_terminal):
                    return report("resolve_verification", reason="previous_attempt_not_confirmed_terminal")
            return handoff(check, budgets[check])
        return handoff(args.register_check, args.timeout)

    if interactive_started:
        if args.allow_inference:
            raise ValueError("Inspect or close the recorded interactive attempt before native execution")
        return report("inspect_implementation")
    if implementing:
        if native:
            return report("inspect_implementation")
        if not args.allow_inference:
            return report("authorize_inference_or_implement_manually")
        if args.native_home is None:
            return report("provide_dedicated_native_home")
        environment = execution.isolated_environment(args.native_home)
        candidate = execution.model_candidate(contract.selected_route.profile)
        if args.budget <= 0:
            raise ValueError("Context budget must be positive")
        if not args.term:
            args.term = sorted(memory.words(contract.task_id)) or ["implementation"]
        context, _ = task.task_context(args, project)
        prompt = (
            f"Implement only the approved scope for task {contract.task_id}: {contract.scope}\n"
            "Follow runtime permissions and applicable instructions. Do not commit, push, "
            "deploy, delegate, change requirements, or perform independent review. "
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
            "exit_code": None, "usage": {"status": "unavailable", "discovery": "pending"},
            "elapsed_seconds": None, "requested_model": candidate,
            "codex_home": environment["CODEX_HOME"],
        }
        events = path / "events.jsonl"
        state["history"].append(str(events))
        state["next_action"] = "reconcile_implementation"
        set_pending(shared, {**owner, "id": run_id})
        task.record_retrieval(state, context)
        checkpoint(operator="authorize_inference")
        shared_lock, shared_stream = shared
        shared_lock.verify(shared_stream)
        started = time.monotonic()
        try:
            with signals(interrupt):
                result = execution.execute(
                    root, contract.selected_route.profile, prompt, args.native_home,
                    path, allow_inference=True,
                )
            native["status"], native["exit_code"] = result.status, result.exit_code
            native["elapsed_seconds"] = result.elapsed_seconds
        except KeyboardInterrupt:
            native["status"] = "INTERRUPTED"
        except (OSError, ValueError, RuntimeError):
            native["status"] = "ERROR"
        if native["elapsed_seconds"] is None:
            native["elapsed_seconds"] = time.monotonic() - started
        native["usage"] = discover_usage(native, current, shared, owner)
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

    recorded_external = [task.archive_attempt(entry, current, contract) for entry in state["attempts"]]
    if any(recorded_external):
        checkpoint()
        if args.drive:
            phase, decision, suggested, checks = assess()
    problems = {check: status for check, status in checks.items() if status not in ("PASS", "unregistered")}
    if problems:
        if args.drive and len(problems) == 1 and next(iter(problems.values())) == "missing_receipt":
            check = next(iter(problems))
            try:
                unused_host_attempt(state, current, lock, check, None)
            except (OSError, ValueError, RuntimeError):
                pass
            else:
                return report("recover_registered_check", reason="unused_handoff",
                              authorization={"kind": "confirm_no_execution_then_authorize_exact_host_command",
                                             "check_id": check})
        return report("resolve_verification", finish=True)
    remaining = [check for check, status in checks.items() if status == "unregistered"]
    if args.drive and remaining:
        needed = remaining if args.verify_local else remaining[:1]
        missing = [check for check in needed if check not in budgets]
        if missing:
            return report("authorize_verification", reason="missing_check_budgets",
                          authorization={"kind": "approved_verification_budgets", "missing_budgets": missing})
        if not args.verify_local:
            return handoff(needed[0], budgets[needed[0]])
    elif not args.verify_local and remaining:
        return report("verify_locally")
    interrupted = False
    cancellation = None

    def request_stop(signum, frame):
        nonlocal interrupted
        interrupted = True
        if cancellation is not None:
            cancellation.request(signum, frame)

    # Each receipt has its own publication boundary. A batch must also remember a
    # signal delivered during or after one check's committed receipt publication.
    with signals(request_stop) if args.drive else nullcontext():
        record_host_authorization = args.daily
        for check, argv in contract.checks.items():
            if interrupted:
                return report("resume_verification", reason="verification_interrupted")
            if checks[check] == "PASS":
                continue
            cancellation = Cancellation()
            if interrupted:
                return report("resume_verification", reason="verification_interrupted")
            timeout = budgets[check] if args.drive else args.timeout
            entry, log = register_check(state, current, contract, phase, lock, check, timeout,
                                        bind_workspace=args.drive)
            entry["result"] = {"status": "STARTED", "exit_code": None,
                               "reason": "Registered before execution"}
            checkpoint(operator="verify_local" if record_host_authorization else None)
            record_host_authorization = False
            receipt = entry["receipt"]
            started = time.monotonic()
            try:
                with nullcontext() if args.drive else signals(cancellation.request):
                    result = collect(
                        root, check, argv, log, entry["timeout_seconds"],
                        receipt_path=receipt,
                        contract_path=state["contract"], attempt_id=entry["attempt_id"],
                        cancellation=cancellation, expected_state=entry.get("registration_state"),
                        verify_custody=verify_custody,
                    )
                entry["duration_seconds"] = result.elapsed_seconds
                entry["result"] = {
                    "status": result.evidence.status if result.evidence else (
                        "TIMEOUT" if result.status == "TIMEOUT" else "INCOMPLETE"
                    ),
                    "exit_code": result.exit_code, "reason": result.reason,
                }
            except (CheckCancelled, KeyboardInterrupt):
                entry["result"] = {"status": "INTERRUPTED", "exit_code": None,
                                   "reason": "Verification interrupted"}
            except (OSError, ValueError, RuntimeError) as error:
                entry["result"] = {"status": "ERROR", "exit_code": None,
                                   "reason": type(error).__name__}
            entry.setdefault("duration_seconds", time.monotonic() - started)
            checkpoint(check_state=False)
            observed = workspace_snapshot(root)
            if args.drive and observed != current:
                current = observed
                return report("reinspect_workspace", finish=True, reason="workspace_changed")
            current = observed
            phase, decision, suggested, checks = assess()
            if interrupted:
                action = "resume_verification" if checks[check] == "PASS" else "resolve_verification"
                return report(action, reason="verification_interrupted")
            if checks[check] != "PASS" or (args.drive and any(
                status not in ("PASS", "unregistered") for status in checks.values()
            )):
                return report("resolve_verification", finish=True)

        if interrupted:
            return report("resume_verification", reason="verification_interrupted")

        # Verification is backed by current receipts, and review by the existing gate.
        changed = suggested in ("complete:VERIFY", "complete:REVIEW")
        while suggested in ("complete:VERIFY", "complete:REVIEW"):
            state["completed"].append(phase.next_phase)
            phase, decision, suggested, checks = assess()
        return report(finish=True, changed=changed)


def register_check(state, current, contract, phase, lock, check, timeout_seconds, *, bind_workspace=False):
    folder = lock.path.parent / ("check-" + uuid4().hex)
    with directory(folder, current.root_identity, create=True):
        pass
    entry = task.register_attempt(state, current, contract, phase, check, folder / "receipt.json",
                                  timeout_seconds=DEFAULT_TIMEOUT if timeout_seconds is None else timeout_seconds,
                                  registration_state=current.state_id if bind_workspace else None)
    log = folder / "check.log"
    state["history"].append(str(log))
    state["next_action"] = "resolve_verification"
    return entry, log


def recover_check_handoff(state, current, contract, store, check, confirmed_state):
    with host_checkout(current, store):
        entry, log, _ = unused_host_attempt(state, current, store[0], check, confirmed_state)
        return verification_handoff(current.root, state, contract, entry, log, store[0], confirmed_state)


def managed_host_receipt(receipt):
    return receipt is not None and receipt.name == "receipt.json" and bool(
        re.fullmatch(r"check-[a-f0-9]{32}", receipt.parent.name)
    )


def unused_host_attempt(state, current, lock, check, confirmed_state):
    entry = next((item for item in reversed(state["attempts"]) if item["check_id"] == check), None)
    if entry is None or "timeout_seconds" not in entry or "result" in entry:
        raise ValueError("No unused registered host verification handoff for this check")
    receipt = Path(entry["receipt"])
    log = receipt.with_name("check.log")
    if (not managed_host_receipt(receipt) or receipt.parent.parent != lock.path.parent
            or str(log) not in state["history"]):
        raise ValueError("Attempt was not registered as a host verification handoff")
    for path in (receipt, log):
        with artifact(path, current.root_identity) as item:
            item.require_absent()
    registered = entry.get("registration_state")
    if registered is None:
        if confirmed_state is None:
            raise ValueError("Legacy registration lacks workspace binding. Obtain operator confirmation of the current fingerprint")
        expected = confirmed_state
    else:
        if confirmed_state is not None:
            raise ValueError("A workspace-bound registration cannot be overridden")
        expected = registered
    if current.state_id != expected:
        raise ValueError("Workspace differs from the registered or explicitly confirmed verification state")
    return entry, log, expected


@contextmanager
def host_verification(args, argv, timeout, *, with_custody=False):
    from core.execution.project_identity import require_current

    current = workspace_snapshot(args.project)
    require_current(current)
    project = {"project": str(current.root), "root_identity": list(current.root_identity)}
    task_key = hashlib.sha256(args.task_id.encode("utf-8")).hexdigest()
    with memory.store_directory(args.task_store, project, create=False, nonblocking=True, init_lock=False) as store:
        lock, stream = store
        with host_checkout(current, store) as shared:
            location = Artifact(lock.path.parent / (task_key + ".json"), lock.parent_fd, lock.excluded)
            state = task.load_state(location)
            contract_path = artifact_path(args.contract)
            if str(contract_path) != state.get("contract"):
                raise ValueError("Host handoff contract path differs from the task registration")
            contract = load_contract(contract_path, current)
            if contract.task_id != args.task_id:
                raise ValueError("Host handoff task differs from the approved contract")
            binding = {**project, "id": task_key, "task_id": args.task_id}
            phase = task.validate_state(state, binding, current, contract)
            if task.assess(state, current, contract, phase)[1] != "resolve_verification":
                raise ValueError("Host verification requires the verification phase")
            entry, log, expected = unused_host_attempt(
                state, current, lock, args.check_id, args.confirm_legacy_state,
            )
            if (entry["attempt_id"] != args.attempt_id or entry["receipt"] != str(artifact_path(args.receipt))
                    or log != artifact_path(args.log) or entry["timeout_seconds"] != timeout
                    or contract.checks[args.check_id] != argv):
                raise ValueError("Host handoff differs from the latest registered verification attempt")
            def verify_custody():
                lock.verify(stream)
                shared[0].verify(shared[1])

            verify_custody()
            yield (expected, verify_custody) if with_custody else expected


def verification_handoff(root, state, contract, entry, log, lock, confirmed_state=None):
    check = entry["check_id"]
    controller_root = Path(__file__).resolve().parents[2]
    command = [
        sys.executable, str(controller_root / "aiauto_local.py"), "--project", str(root),
        "--contract", state["contract"], "--check-id=" + check,
        "--attempt-id", entry["attempt_id"], "--receipt", entry["receipt"],
        "--log", str(log), "--timeout", str(entry["timeout_seconds"]),
        "--task-id=" + state["task_id"], "--task-store", str(lock.path.parent.parent),
    ]
    if confirmed_state is not None:
        command.extend(("--confirm-legacy-state", confirmed_state))
    result = {
        "check_id": check, "attempt_id": entry["attempt_id"],
        "receipt": entry["receipt"], "log": str(log),
        "timeout_seconds": entry["timeout_seconds"],
        "registration_state": entry.get("registration_state"),
        "command": host_command([*command, "--", *contract.checks[check]]),
    }
    if confirmed_state is not None:
        result["confirmed_legacy_state"] = confirmed_state
    return result
