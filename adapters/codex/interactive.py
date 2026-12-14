"""Attribute parent Codex usage between controller results recorded by the client."""

import hashlib
import json
import os
import re
from dataclasses import asdict, replace
from pathlib import Path
from uuid import uuid4

from adapters.codex import telemetry
from core.context import memory
from core.measurement.usage import Usage
from core.quality.artifacts import Artifact, artifact
from core.quality.receipt import read_json_object


MARKER = re.compile(r"([a-f0-9]{32}):(start|end)")
OUTPUT_TYPES = {"function_call_output", "custom_tool_call_output"}


def valid_binding(binding):
    return (
        isinstance(binding, dict)
        and binding.keys() == {"session", "thread", "path", "start", "end"}
        and all(isinstance(binding[key], str) and telemetry.THREAD_ID.fullmatch(binding[key])
                for key in ("session", "thread"))
        and isinstance(binding["path"], str) and Path(binding["path"]).is_absolute()
        and isinstance(binding["start"], str) and re.fullmatch(r"[a-f0-9]{32}", binding["start"])
        and (binding["end"] is None or isinstance(binding["end"], str)
             and re.fullmatch(r"[a-f0-9]{32}", binding["end"]) and binding["end"] != binding["start"])
    )


def valid_observation(value):
    try:
        if value["tokens"] is not None:
            Usage.from_mapping(value["tokens"])
        if value["cumulative_delta"] is not None and (
            value["cumulative_delta"].keys() != asdict(Usage()).keys()
            or any(type(n) is not int for n in value["cumulative_delta"].values())
        ):
            return False
        start, end = value["interval"]
        return (
            value.keys() == {"runtime", "status", "attribution", "counter_semantics",
                             "reconciliation", "tokens", "cumulative_delta",
                             "responses", "interval", "prefix"}
            and value["runtime"] == "codex" and value["attribution"] == "lifecycle_scoped"
            and value["counter_semantics"] == "provider_reported"
            and value["reconciliation"] in ("MATCH", "MISMATCH", "NOT_COMPARABLE", "INCOMPLETE")
            and value["status"] == ("measured" if value["reconciliation"] == "MATCH" else "incomplete")
            and type(start) is int and type(end) is int and 0 <= start < end
            and type(value["responses"]) is int and value["responses"] >= 0
            and bool(re.fullmatch(r"[a-f0-9]{64}", value["prefix"]))
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def matches_session(binding):
    return all(os.environ.get(env) == binding[key]
               for env, key in (("CODEX_SESSION_ID", "session"), ("CODEX_THREAD_ID", "thread")))


def require_header(line, binding, current):
    row = telemetry.json_record(line)
    meta = row.get("payload")
    if row.get("type") != "session_meta" or not isinstance(meta, dict):
        raise ValueError("Missing session metadata")
    if (meta.get("id"), meta.get("session_id", meta.get("id"))) != (binding["thread"], binding["session"]):
        raise ValueError("Rollout identity differs from the running session")
    cwd = meta.get("cwd")
    if (not isinstance(cwd, str) or not Path(cwd).is_absolute()
            or Path(cwd).resolve() != current.root):
        raise ValueError("Rollout is for a different workspace")


def discover(current):
    session, thread = (os.environ.get(key, "") for key in ("CODEX_SESSION_ID", "CODEX_THREAD_ID"))
    if not all(telemetry.THREAD_ID.fullmatch(key) for key in (session, thread)):
        return None
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    candidates = iter((home / "sessions").glob(f"*/*/*/rollout-*-{thread}.jsonl"))
    path = next(candidates, None)
    if path is None or next(candidates, None) is not None:
        return None
    try:
        binding = {"session": session, "thread": thread, "path": str(path.resolve(strict=True)),
                   "start": uuid4().hex, "end": None}
        if path.is_symlink():
            return None
        with artifact(binding["path"], current.root_identity) as loc, loc.open() as stream:
            require_header(next(telemetry.snapshot_lines(stream), b""), binding, current)
        return binding
    except (OSError, ValueError, TypeError, RuntimeError):
        return None


def output_markers(row):
    payload = row.get("payload")
    if row.get("type") != "response_item" or not isinstance(payload, dict) or payload.get("type") not in OUTPUT_TYPES:
        return ()
    if not isinstance(payload.get("call_id"), str):
        return ()
    output = payload.get("output")
    if isinstance(output, str):
        texts = [output]
    elif isinstance(output, list):
        texts = [item["text"] for item in output if isinstance(item, dict)
                 and item.get("type") in ("text", "input_text", "output_text") and isinstance(item.get("text"), str)]
    else:
        return ()
    markers = []
    for content in texts:
        for line in content.splitlines():
            if '"telemetry_boundary"' not in line:
                continue
            try:
                result = json.loads(line)
            except ValueError:
                continue
            value = result.get("telemetry_boundary") if isinstance(result, dict) else None
            match = MARKER.fullmatch(value) if isinstance(value, str) else None
            if match:
                markers.append((*match.groups(), payload["call_id"]))
    return markers


def rollout_lines(binding, current):
    with artifact(binding["path"], current.root_identity) as loc, loc.open() as stream:
        return list(telemetry.snapshot_lines(stream))


def observe(binding, current):
    return measure(rollout_lines(binding, current), binding, current)


def measure(lines, binding, current):
    if not lines:
        return None
    require_header(lines[0], binding, current)
    positions = {}
    markers = {}
    for index, line in enumerate(lines):
        if not line.endswith(b"\n"):
            break
        try:
            row = telemetry.json_record(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(row, dict):
            continue
        for found, edge, call in output_markers(row):
            if found == binding[edge]:
                if edge in positions and markers[edge] != call:
                    raise ValueError("Conflicting interactive boundaries")
                positions.setdefault(edge, index)
                markers[edge] = call
    if positions.keys() != {"start", "end"}:
        return None
    start, end = positions["start"], positions["end"]
    if start >= end or markers["start"] == markers["end"]:
        raise ValueError("Out-of-order interactive boundaries")

    # Reuse the importer over both prefixes for duplicate, reset and identity checks.
    # The second analysis counts just the response records owned by this interval.
    key = (binding["session"], binding["thread"])
    before = telemetry.analyze(lines[1:start], binding=key)
    through = telemetry.analyze(lines[1:end], binding=key)
    counts = Usage.from_mapping(through.response_usage.difference(before.response_usage))
    delta = (through.final_cumulative.difference(before.final_cumulative or Usage())
             if through.final_cumulative is not None else None)
    responses = through.unique_responses - before.unique_responses
    if before.reconciliation == "INCOMPLETE" or through.reconciliation == "INCOMPLETE":
        reconciliation = "INCOMPLETE"
    elif (not responses or through.cumulative_snapshots == before.cumulative_snapshots
          or (before.unique_responses and before.final_cumulative is None)):
        reconciliation = "NOT_COMPARABLE"
    else:
        reconciliation = "MATCH" if delta == asdict(counts) else "MISMATCH"
    return {
        "runtime": "codex", "status": "measured" if reconciliation == "MATCH" else "incomplete",
        "attribution": "lifecycle_scoped", "counter_semantics": "provider_reported",
        "reconciliation": reconciliation, "tokens": asdict(counts) if responses else None,
        "cumulative_delta": delta, "responses": responses, "interval": [start, end],
        "prefix": hashlib.sha256(b"".join(lines[:end + 1])).hexdigest(),
    }


def thread_claim(shared, prefix, thread):
    key = prefix + hashlib.sha256(thread.encode("ascii")).hexdigest()
    lock, _ = shared
    return key, Artifact(lock.path.parent / (key + ".json"), lock.parent_fd, lock.excluded)


def require_no_claim(shared, prefix, thread):
    _, item = thread_claim(shared, prefix, thread)
    try:
        item.metadata()
    except FileNotFoundError:
        return
    raise ValueError("Codex thread is already attributed through a different execution mode")


def require_no_historical_claim(current, *keys):
    from adapters.codex.task_execution import checkout_execution, store_identity
    from core.execution.project_identity import catalog

    record = catalog(current)
    if record is None or not record["historical"]:
        return
    pinned = {tuple(row["root_identity"]): row["directory_identity"]
              for row in record.get("historical_coordination", [])}
    for previous in record["historical"]:
        expected = pinned.get(tuple(previous))
        if expected is None:
            raise ValueError("Historical telemetry custody is unavailable")
        prior = replace(current, root_identity=tuple(previous))
        with checkout_execution(prior, existing=True) as (store, pending):
            lock, stream = store
            actual = store_identity(store)
            if pending is not None or not (actual == expected or (
                expected[1] == actual[1] and actual[0] == current.root_identity[0]
                and expected[0] in {item[0] for item in record["historical"]}
            )):
                raise ValueError("Historical telemetry custody is unavailable")
            Artifact(lock.path.parent / "execution.json", lock.parent_fd, lock.excluded).metadata()
            for key in keys:
                item = Artifact(lock.path.parent / (key + ".json"), lock.parent_fd, lock.excluded)
                try:
                    item.metadata()
                except FileNotFoundError:
                    continue
                raise ValueError("Conversation already attributed in a historical checkout namespace")
            lock.verify(stream)


def codex_claim_keys(thread):
    digest = hashlib.sha256(thread.encode("ascii")).hexdigest()
    return "telemetry-" + digest, "codex-interactive-" + digest


def claim(binding, attempt, current, shared, owner):
    lines = rollout_lines(binding, current)
    observed = measure(lines, binding, current)
    if observed is None:
        return None
    require_no_historical_claim(current, *codex_claim_keys(binding["thread"]))
    require_no_claim(shared, "telemetry-", binding["thread"])
    key, item = thread_claim(shared, "codex-interactive-", binding["thread"])
    try:
        with item.open() as stream:
            record = read_json_object(stream)
    except FileNotFoundError:
        record = {"id": key, "session": binding["session"], "claims": []}
    if (record.get("id") != key or record.get("session") != binding["session"]
            or not isinstance(record.get("claims"), list)):
        raise ValueError("Invalid interactive claim record")
    entry = {**owner, "attempt": attempt, "observation": observed}
    start, end = observed["interval"]
    for prior in record["claims"]:
        p_start, p_end = prior["observation"]["interval"]
        if (p_end >= len(lines)
                or hashlib.sha256(b"".join(lines[:p_end + 1])).hexdigest() != prior["observation"]["prefix"]):
            raise ValueError("Previously attributed rollout prefix changed")
        if {k: prior[k] for k in ("task", "store", "attempt")} == {**owner, "attempt": attempt}:
            if prior != entry:
                raise ValueError("Conflicting interactive observation")
            return observed
        if p_start <= end and start <= p_end:
            raise ValueError("Overlapping interactive observation")
    memory.save_record(shared, record | {"claims": [*record["claims"], entry]})
    return observed
