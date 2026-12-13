"""Read task-level measurements from the existing durable task record."""

import hashlib

from collections import Counter

from core.context.memory import encode
from core.quality.receipt import read_receipt


def verification(entry, check_status, current, contract):
    result = entry.get("result") or {}
    status = result.get("status", "UNKNOWN")
    duration = entry.get("duration_seconds")
    exit_code = result.get("exit_code")
    # External collectors write their own durable measurement in the receipt.
    if duration is None:
        try:
            receipt = read_receipt(entry["receipt"], current.root_identity)
            if (receipt.attempt_id == entry["attempt_id"]
                    and receipt.project == contract.project
                    and receipt.contract_digest == contract.digest
                    and receipt.check_id == entry["check_id"]
                    and receipt.timeout_seconds == entry.get("timeout_seconds")
                    and tuple(receipt.argv) == contract.checks[entry["check_id"]]):
                status, duration, exit_code = (
                    receipt.status, receipt.duration_seconds, receipt.exit_code,
                )
        except (OSError, ValueError, TypeError, RuntimeError):
            pass
    return {
        "id": entry["attempt_id"], "check": entry["check_id"], "status": status,
        "duration_seconds": duration, "exit_code": exit_code, "current_evidence": check_status,
        "timeout_seconds": entry.get("timeout_seconds"),
    }


def public_usage(observation):
    visible = {key: observation[key] for key in (
        "discovery", "report", "stream_usage", "observed_model", "binding_ref", "provisional",
    ) if key in observation}
    status = observation.get("status", "unavailable")
    if observation.get("source_type") == "operator" or (
        "source" in observation and "binding_ref" not in observation and
        observation.get("discovery") != "matched"
    ):
        status = "unverified"
    elif status == "measured" and "binding_ref" not in observation:
        status = "incomplete"
        visible["provisional"] = True
    return visible | {"status": status}


def observed_usage(observation):
    observation = public_usage(observation)
    report = observation.get("report", {})
    counters = report.get("final_cumulative")
    if counters is None and report.get("unique_responses"):
        counters = report["response_usage"]
    counters = counters if counters is not None else observation.get("stream_usage")
    unverified = counters if observation["status"] == "unverified" else None
    if observation["status"] == "unverified":
        counters = None
    input_tokens = counters.get("input_tokens") if counters else None
    cached = counters.get("cached_input_tokens") if counters else None
    return {
        "tokens": counters, "usage_status": observation["status"],
        **({"unverified_tokens": unverified} if unverified is not None else {}),
        **{key: observation[key] for key in ("provisional", "binding_ref", "discovery")
           if key in observation},
        "uncached_input_tokens": input_tokens - cached
        if input_tokens is not None and cached is not None else None,
        "cache_hit_ratio": cached / input_tokens if input_tokens and cached is not None else None,
        "observed_model": observation.get("observed_model"),
    }


def completeness(statuses):
    statuses = set(statuses)
    if not statuses or statuses == {"unavailable"}:
        return "unavailable"
    return "measured" if statuses == {"measured"} else "incomplete"


def duration_status(attempts):
    return completeness("measured" if item["duration_seconds"] is not None else "unavailable"
                        for item in attempts)


def interactive_observation(entry):
    codex = entry.get("codex_usage")
    if codex:
        tokens = codex["tokens"]
        return {
            "tokens": tokens, "usage_status": codex["status"],
            "attribution": codex["attribution"], "counter_semantics": codex["counter_semantics"],
            "reconciliation": codex["reconciliation"], "responses": codex["responses"],
            "cumulative_delta": codex["cumulative_delta"], "interval": codex["interval"],
            "uncached_input_tokens": tokens["input_tokens"] - tokens["cached_input_tokens"] if tokens else None,
            "cache_hit_ratio": tokens["cached_input_tokens"] / tokens["input_tokens"]
            if tokens and tokens["input_tokens"] else None,
            "observed_model": None,
        }
    if entry.get("codex_binding", {}).get("end"):
        return observed_usage({}) | {"usage_status": "pending", "attribution": "lifecycle_scoped"}
    raw = entry.get("usage")
    if not raw:
        return observed_usage({})
    scoped = raw["scoped"]
    counters = scoped["usage"]
    models = scoped.get("models", [])
    return {
        "tokens": {
            "input_tokens": counters["total_input_tokens"],
            "cached_input_tokens": counters["cached_input_tokens"],
            "cache_write_input_tokens": counters["cache_write_input_tokens"],
            "output_tokens": counters["output_tokens"],
            "reasoning_output_tokens": counters["reasoning_output_tokens"],
            "total_tokens": counters["total_tokens"],
        },
        "usage_status": raw["status"],
        "attribution": raw["attribution"],
        "counter_semantics": raw["counter_semantics"],
        "step_range": raw["step_range"],
        "binding_ref": raw["binding_ref"],
        "scoped_steps": scoped["unique_steps"],
        "uncached_input_tokens": counters["uncached_input_tokens"],
        "cache_hit_ratio": counters["cache_hit_ratio"],
        "observed_model": models[0] if len(models) == 1 else None,
        "observed_models": models,
        "conversation_usage": raw["conversation"],
    }


def report(state, decision, checks, current, contract, original):
    logical_id = hashlib.sha256(encode([state["project"], state["root_identity"], original])).hexdigest()
    latest = {entry["check_id"]: entry["attempt_id"] for entry in state["attempts"]}
    verification_attempts = [
        verification(entry, checks[entry["check_id"]]
                     if entry["attempt_id"] == latest[entry["check_id"]] else None, current, contract)
        for entry in state["attempts"]
    ]
    implementation_attempts = [
        {"id": entry["id"], "status": entry["status"],
         "mode": "deterministic" if contract.selected_route.profile == "deterministic"
         else "interactive", "duration_seconds": None, "requested_model": None,
         **interactive_observation(entry)}
        for entry in state.get("interactive_attempts", [])
    ]
    native = state.get("execution")
    if native:
        implementation_attempts.insert(0, {
            "id": native["id"], "mode": "native", "status": native["status"],
            "original_status": native.get("original_status"), "exit_code": native["exit_code"],
            "duration_seconds": native.get("elapsed_seconds"),
            "requested_model": native.get("requested_model"), **observed_usage(native["usage"]),
        })
    retrievals = state.get("memory_retrievals", [])
    review = state.get("review_usage")
    verification_status = duration_status(verification_attempts)
    return {
        "schema_version": 1, "logical_task_id": logical_id, "task_id": state["task_id"],
        "contract_digest": state["contract_digest"], "recovery_of": state.get("recovery_of"),
        "route": state["route"], "outcome": decision["outcome"],
        "last_recorded_outcome": state["last_decision"]["outcome"] if state["last_decision"] else None,
        "implementation_attempts": implementation_attempts,
        "verification_attempts": verification_attempts,
        "verification_duration_seconds": sum(item["duration_seconds"] for item in verification_attempts)
        if verification_status == "measured" else None,
        "review_usage": observed_usage(review) if review else None,
        "memory_retrievals": len(retrievals),
        "memory_records_returned": sum(item["returned"] for item in retrievals),
        "memory_records_omitted": sum(item["omitted"] for item in retrievals),
        "operator_checkpoints": state.get("checkpoints", []),
        "completeness": {
            "implementation_usage": completeness(item["usage_status"] for item in implementation_attempts),
            "implementation_durations": duration_status(implementation_attempts),
            "verification_durations": verification_status,
        },
    }


def compact(report):
    implementations = {}
    native_usage = None
    scoped_interactive = []
    for attempt in report["implementation_attempts"]:
        mode = attempt["mode"]
        implementations.setdefault(mode, Counter())[attempt["status"]] += 1
        if mode == "native":
            native_usage = {key: attempt[key] for key in (
                "usage_status", "tokens", "duration_seconds", "requested_model", "observed_model",
            )}
        elif mode == "interactive" and attempt.get("attribution") == "lifecycle_scoped":
            scoped_interactive.append({
                key: attempt[key] for key in (
                    "id", "usage_status", "attribution", "counter_semantics", "reconciliation",
                    "responses", "tokens", "uncached_input_tokens",
                ) if key in attempt
            })
        elif mode == "interactive" and attempt.get("attribution") == "operator_scoped":
            scoped_interactive.append({
                key: attempt[key] for key in (
                    "id", "usage_status", "attribution", "counter_semantics",
                    "step_range", "scoped_steps", "tokens", "uncached_input_tokens",
                    "cache_hit_ratio", "observed_models",
                )
            })
    result = {
        **{key: report[key] for key in (
            "task_id", "logical_task_id", "outcome", "last_recorded_outcome",
            "verification_duration_seconds", "memory_retrievals",
            "memory_records_returned", "completeness",
        )},
        "implementation_attempts": implementations,
        "verification_attempts": dict(Counter(item["status"] for item in report["verification_attempts"])),
        "operator_checkpoints": len(report["operator_checkpoints"]),
        "native_usage": native_usage,
        "interactive_usage": "unknown" if "interactive" in implementations else None,
    }
    if scoped_interactive:
        result["scoped_interactive_usage"] = scoped_interactive
        if all(x["usage_status"] == "measured" for x in scoped_interactive) and (
            len(scoped_interactive) == sum(implementations.get("interactive", {}).values())
        ):
            result["interactive_usage"] = "measured"
    return result
