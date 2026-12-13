"""Read-only Antigravity local transcript telemetry importer."""

import argparse
import hashlib
import io
import json
import os
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from core.quality.artifacts import artifact, identity


MAX_BYTES = 64 * 1024 * 1024
STEP_RANGE = re.compile(r"^([0-9]+):([0-9]+)$")

COUNTER_MAP = (
    ("input_tokens", "uncached_input_tokens"),
    ("cache_read_tokens", "cached_input_tokens"),
    ("output_tokens", "output_tokens"),
)


@dataclass(frozen=True)
class AntigravityTelemetryReport:
    runtime: str
    status: str
    counter_semantics: str
    total_records: int
    planner_records: int
    unique_steps: int
    duplicate_steps: int
    conflicting_steps: int
    incomplete_steps: int
    malformed_records: int
    invalid_records: int
    models: list[str]
    usage: dict
    by_model: dict
    limitations: list[str]


def _nonneg_int(value):
    return type(value) is int and value >= 0


def _json_record(line):
    if isinstance(line, bytes):
        line = line.decode("utf-8")
    record = json.loads(line)
    if not isinstance(record, dict):
        raise ValueError("Transcript line must be a JSON object")
    return record


def _build_usage_summary(steps):
    if not steps:
        return {
            "uncached_input_tokens": None,
            "cached_input_tokens": None,
            "total_input_tokens": None,
            "cache_write_input_tokens": None,
            "output_tokens": None,
            "reasoning_output_tokens": None,
            "total_tokens": None,
            "cache_hit_ratio": None,
        }

    totals = {}
    for _, field in COUNTER_MAP:
        values = [step[field] for step in steps]
        totals[field] = None if any(v is None for v in values) else sum(values)

    uncached = totals["uncached_input_tokens"]
    cached = totals["cached_input_tokens"]
    output = totals["output_tokens"]

    total_input = (
        uncached + cached
        if uncached is not None and cached is not None
        else None
    )
    total_tokens = (
        total_input + output
        if total_input is not None and output is not None
        else None
    )
    cache_hit_ratio = (
        cached / total_input
        if total_input and cached is not None
        else None
    )

    return {
        "uncached_input_tokens": uncached,
        "cached_input_tokens": cached,
        "total_input_tokens": total_input,
        "cache_write_input_tokens": None,
        "output_tokens": output,
        "reasoning_output_tokens": None,
        "total_tokens": total_tokens,
        "cache_hit_ratio": cache_hit_ratio,
    }


def parse_step_range(value):
    if not isinstance(value, str):
        raise ValueError("Step range must use START:END format")
    match = STEP_RANGE.fullmatch(value.strip())
    if not match:
        raise ValueError("Step range must use non-negative START:END integers")
    start, end = int(match.group(1)), int(match.group(2))
    if start > end:
        raise ValueError("Step range START must not exceed END")
    return start, end


def analyze(lines, *, step_range=None):
    seen_steps = {}
    unfinished = set()
    non_done_final = set()
    total_records = 0
    planner_records = 0
    duplicate_steps = 0
    conflicting_steps = 0
    missing_counter_steps = 0
    malformed_records = 0
    invalid_records = 0

    for raw in lines:
        if isinstance(raw, bytes) and not raw.strip():
            continue
        if isinstance(raw, str) and not raw.strip():
            continue

        total_records += 1
        try:
            record = _json_record(raw)
        except (ValueError, UnicodeError):
            malformed_records += 1
            continue

        if record.get("type") != "PLANNER_RESPONSE" or record.get("source") != "MODEL":
            continue

        step_index = record.get("step_index")
        if not _nonneg_int(step_index):
            planner_records += 1
            invalid_records += 1
            continue

        if step_range is not None and not (step_range[0] <= step_index <= step_range[1]):
            continue

        planner_records += 1

        status = record.get("status")
        if status != "DONE":
            if step_index in seen_steps:
                # A non-DONE observation after DONE contradicts the completed step.
                conflicting_steps += 1
            elif status == "RUNNING":
                # A later DONE record for the same step supersedes RUNNING.
                unfinished.add(step_index)
            else:
                non_done_final.add(step_index)
            continue

        model = record.get("model")
        if model is None:
            model_name = "unknown"
        elif isinstance(model, str) and model.strip():
            model_name = model.strip()
        else:
            invalid_records += 1
            continue

        counters = {}
        invalid = False
        missing_counter = False
        for raw_key, canonical_key in COUNTER_MAP:
            if raw_key not in record or record[raw_key] is None:
                counters[canonical_key] = None
                missing_counter = True
            elif _nonneg_int(record[raw_key]):
                counters[canonical_key] = record[raw_key]
            else:
                invalid = True
                break

        if invalid:
            invalid_records += 1
            continue

        entry = {"model": model_name, **counters}
        if step_index in seen_steps:
            if seen_steps[step_index] == entry:
                duplicate_steps += 1
            else:
                conflicting_steps += 1
            continue

        seen_steps[step_index] = entry
        if missing_counter:
            missing_counter_steps += 1

    incomplete_steps = missing_counter_steps + len((unfinished - seen_steps.keys()) | non_done_final)

    ordered_steps = [seen_steps[idx] for idx in sorted(seen_steps)]
    models = sorted({step["model"] for step in ordered_steps})

    by_model = {}
    for model_name in models:
        model_steps = [step for step in ordered_steps if step["model"] == model_name]
        by_model[model_name] = {
            "steps": len(model_steps),
            "usage": _build_usage_summary(model_steps),
        }

    usage = _build_usage_summary(ordered_steps)

    if not ordered_steps:
        if malformed_records or invalid_records or incomplete_steps or conflicting_steps:
            report_status = "INCOMPLETE"
        else:
            report_status = "NO_DATA"
    elif malformed_records or invalid_records or incomplete_steps or conflicting_steps:
        report_status = "INCOMPLETE"
    else:
        report_status = "MEASURED"

    return AntigravityTelemetryReport(
        runtime="antigravity",
        status=report_status,
        counter_semantics="inferred",
        total_records=total_records,
        planner_records=planner_records,
        unique_steps=len(ordered_steps),
        duplicate_steps=duplicate_steps,
        conflicting_steps=conflicting_steps,
        incomplete_steps=incomplete_steps,
        malformed_records=malformed_records,
        invalid_records=invalid_records,
        models=models,
        usage=usage,
        by_model=by_model,
        limitations=[
            "Explicit local transcript snapshot only; steps not yet written are absent.",
            "Counter semantics are empirically inferred, not documented: cache_read_tokens exceeds "
            "input_tokens in most observed steps, so input_tokens is treated as uncached input.",
            "Completeness of the transcript relative to all model calls (subagents, background "
            "models, compaction) is unknown.",
            "Whether output_tokens includes thinking tokens is unknown.",
            "cache_write_input_tokens and reasoning_output_tokens are not reported and remain null.",
            "No billing, pricing, quota, or token-savings estimates.",
            "No raw transcript content, credentials, or session identifiers printed.",
            "No model inference performed.",
        ],
    )


def _read_transcript_bytes(path):
    target = Path(path).expanduser()
    with artifact(target, None) as location:
        meta = location.metadata()
        if meta.st_size > MAX_BYTES:
            raise ValueError("Transcript exceeds maximum supported size")
        with location.open() as stream:
            data = stream.read(MAX_BYTES + 1)
            if len(data) > MAX_BYTES:
                raise ValueError("Transcript exceeds maximum supported size")
            if os.fstat(stream.fileno()).st_size != len(data):
                raise ValueError("Transcript size changed during read")
        file_id = list(identity(meta))
    return data, file_id


def _conversation_identity(data):
    anchor_index = None
    anchor_record = None
    for raw in io.BytesIO(data):
        if not raw.strip():
            continue
        try:
            record = _json_record(raw)
        except (ValueError, UnicodeError):
            continue
        idx = record.get("step_index")
        if not _nonneg_int(idx):
            continue
        if anchor_index is None or idx < anchor_index:
            anchor_index = idx
            anchor_record = record
            if idx == 0:
                break
    if anchor_record is None:
        raise ValueError("Transcript lacks a stable indexed anchor record for attribution")
    payload = json.dumps(anchor_record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(b"antigravity:anchor:" + payload).hexdigest()


def analyze_file(path, *, step_range=None):
    data, _ = _read_transcript_bytes(path)
    return analyze(io.BytesIO(data), step_range=step_range)


def analyze_scoped_file(path, start_step, end_step, *, require_endpoints=False):
    if not (_nonneg_int(start_step) and _nonneg_int(end_step) and start_step <= end_step):
        raise ValueError("Invalid step range")
    data, _ = _read_transcript_bytes(path)
    conversation = analyze(io.BytesIO(data))
    scoped = analyze(io.BytesIO(data), step_range=(start_step, end_step))
    if require_endpoints:
        missing = {start_step, end_step}
        for raw in io.BytesIO(data):
            if not raw.endswith(b"\n"):
                break
            try:
                index = _json_record(raw).get("step_index")
            except (ValueError, UnicodeError):
                continue
            if _nonneg_int(index):
                missing.discard(index)
            if not missing:
                break
        if missing or scoped.status != "MEASURED":
            raise ValueError("Transcript has not published the complete scoped observation")
    conv_key = _conversation_identity(data)
    return {
        "conversation_key": conv_key,
        "step_range": [start_step, end_step],
        "scoped": asdict(scoped),
        "conversation": asdict(conversation),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Inspect an explicitly selected local Antigravity transcript."
    )
    parser.add_argument("--file", type=Path, required=True)
    parser.add_argument("--steps", type=parse_step_range)
    args = parser.parse_args(argv)

    try:
        if args.steps is not None:
            result = analyze_scoped_file(args.file, *args.steps)
            print(json.dumps({
                "runtime": "antigravity",
                "counter_semantics": "inferred",
                "attribution": "operator_scoped",
                "step_range": result["step_range"],
                "scoped": result["scoped"],
                "conversation": {
                    key: result["conversation"][key]
                    for key in ("status", "unique_steps", "models", "usage")
                },
            }, indent=2, ensure_ascii=False))
            return 0
        report = analyze_file(args.file)
    except (OSError, ValueError) as error:
        print(json.dumps({"status": "BLOCKED", "reason": str(error)}, indent=2))
        return 2

    print(json.dumps(asdict(report), indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
