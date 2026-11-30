"""Read-only Codex rollout telemetry reconciliation."""

import argparse
import io
import os
import re

from dataclasses import asdict, dataclass, fields
from pathlib import Path

from core.measurement.usage import Usage
from core.quality.artifacts import artifact
from core.quality.receipt import read_json_object


MAX_BYTES = 64 * 1024 * 1024


@dataclass(frozen=True)
class Report:
    response_records: int
    unique_responses: int
    duplicate_responses: int
    conflicting_responses: int
    cumulative_snapshots: int
    repeated_snapshots: int
    counter_resets: int
    malformed_records: int
    invalid_records: int
    sessions: int
    threads: int
    turns: int
    response_usage: Usage
    final_cumulative: Usage | None
    reconciliation: str


def identifier(payload, name):
    value = payload.get(name)

    if not isinstance(value, str) or not value.strip():
        raise ValueError("Invalid identifier")

    return value


def analyze(lines, *, binding=None, observe=None):
    responses = {}
    sessions = set()
    threads = set()
    turns = set()

    response_records = 0
    duplicate_responses = 0
    conflicting_responses = 0
    cumulative_snapshots = 0
    repeated_snapshots = 0
    counter_resets = 0
    malformed_records = 0
    invalid_records = 0

    cumulative = None
    usage = Usage()

    for line in lines:
        try:
            record = json_record(line)
        except (ValueError, UnicodeError):
            malformed_records += 1
            continue

        if observe is not None:
            observe(record)
        kind = record.get("type")
        payload = record.get("payload")

        if kind == "token_usage_record":
            response_records += 1

            try:
                if not isinstance(payload, dict):
                    raise ValueError("Invalid payload")

                session = identifier(payload, "session_id")
                thread = identifier(payload, "thread_id")
                turn = identifier(payload, "turn_id")
                response = identifier(payload, "response_id")

                item = Usage.from_mapping(payload.get("usage"))

            except ValueError:
                invalid_records += 1
                continue

            if binding is not None and (session, thread) != binding:
                raise ValueError("Rollout contains usage for another thread")

            sessions.add(session)
            threads.add((session, thread))
            turns.add((session, thread, turn))

            key = (session, thread, response)
            value = (turn, item)

            if key in responses:
                if responses[key] == value:
                    duplicate_responses += 1
                else:
                    conflicting_responses += 1

                continue

            responses[key] = value
            usage = usage + item

        elif (
            kind == "event_msg"
            and isinstance(payload, dict)
            and payload.get("type") == "token_count"
        ):
            try:
                info = payload.get("info")

                if not isinstance(info, dict):
                    raise ValueError("Missing usage info")

                current = Usage.from_mapping(
                    info.get("total_token_usage")
                )

            except ValueError:
                invalid_records += 1
                continue

            cumulative_snapshots += 1

            if cumulative is not None:
                delta = current.difference(cumulative)

                if current == cumulative:
                    repeated_snapshots += 1

                elif any(value < 0 for value in delta.values()):
                    counter_resets += 1

            cumulative = current

    if (
        malformed_records
        or invalid_records
        or conflicting_responses
        or counter_resets
    ):
        reconciliation = "INCOMPLETE"

    elif (
        not responses
        or cumulative is None
        or len(sessions) != 1
        or len(threads) != 1
    ):
        reconciliation = "NOT_COMPARABLE"

    elif usage == cumulative:
        reconciliation = "MATCH"

    else:
        reconciliation = "MISMATCH"

    return Report(
        response_records=response_records,
        unique_responses=len(responses),
        duplicate_responses=duplicate_responses,
        conflicting_responses=conflicting_responses,
        cumulative_snapshots=cumulative_snapshots,
        repeated_snapshots=repeated_snapshots,
        counter_resets=counter_resets,
        malformed_records=malformed_records,
        invalid_records=invalid_records,
        sessions=len(sessions),
        threads=len(threads),
        turns=len(turns),
        response_usage=usage,
        final_cumulative=cumulative,
        reconciliation=reconciliation,
    )


def snapshot_lines(stream):
    size = os.fstat(stream.fileno()).st_size

    if size > MAX_BYTES:
        raise ValueError("Rollout exceeds size limit")

    remaining = size
    while remaining > 0:
        line = stream.readline(remaining)
        if not line:
            break
        remaining -= len(line)
        yield line


def analyze_stream(stream):
    return analyze(snapshot_lines(stream))


def usage_observation(report):
    if not (report.unique_responses or report.final_cumulative is not None):
        return {"status": "incomplete" if report.reconciliation == "INCOMPLETE" else "unavailable"}
    data = asdict(report)
    if not report.unique_responses:
        data["response_usage"] = None
    return {
        "status": "measured" if report.reconciliation == "MATCH" else "incomplete",
        "report": data,
    }


COUNTERS = tuple(field.name for field in fields(Usage))
THREAD_ID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
MODEL_LABEL = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._/-]{0,95}")


def json_record(line):
    return read_json_object(io.StringIO(line) if isinstance(line, str) else io.BytesIO(line))


def exec_observation(events, excluded):
    thread = None
    counters = None
    completed = False
    with artifact(events, excluded) as location, location.open() as stream:
        for line in snapshot_lines(stream):
            try:
                event = json_record(line)
            except ValueError:
                # A killed writer can leave a partial final line after the identity.
                if thread is not None and not line.endswith(b"\n"):
                    break
                raise
            if event.get("type") == "thread.started":
                item = identifier(event, "thread_id")
                if not THREAD_ID.fullmatch(item) or (thread is not None and thread != item):
                    raise ValueError("Ambiguous native thread identity")
                thread = item
            elif event.get("type") == "turn.completed" and thread is not None:
                completed = True
                if not isinstance(event.get("usage"), dict):
                    continue
                item = {key: event["usage"].get(key) for key in COUNTERS}
                if any(type(value) is not int or value < 0
                       for value in item.values() if value is not None):
                    raise ValueError("Invalid streamed usage")
                # Codex exec emits default all-zero counters when no usage was reported.
                if not any(item.values()):
                    continue
                if (item["cached_input_tokens"] is not None and item["input_tokens"] is not None
                        and item["cached_input_tokens"] > item["input_tokens"]):
                    raise ValueError("Invalid streamed cache usage")
                if counters is not None and counters != item:
                    raise ValueError("Conflicting streamed usage")
                counters = item
    return thread, counters, completed


def rollout_candidates(sessions, thread):
    def raise_error(error):
        raise error

    if sessions.is_symlink():
        raise ValueError("Invalid rollout directory")
    for folder, _, names in os.walk(sessions, onerror=raise_error):
        for name in names:
            if name.startswith("rollout-") and name.endswith(f"-{thread}.jsonl"):
                yield Path(folder) / name


def native_observation(events, codex_home, current, *, rollout=None):
    """Match one native exec stream to one rollout without inspecting unrelated sessions."""
    try:
        thread, counters, completed = exec_observation(events, current.root_identity)
    except FileNotFoundError:
        return {"status": "unavailable", "discovery": "stream-unavailable"}
    except (OSError, ValueError, RuntimeError):
        return {"status": "incomplete", "discovery": "stream-invalid"}

    result = {"status": "incomplete" if counters else "unavailable", "discovery": "no-thread"}
    if thread is None:
        return result
    if counters:
        result["stream_usage"] = counters
    result["thread_id"] = thread
    try:
        if rollout is None:
            sessions = Path(codex_home) / "sessions"
            if not sessions.exists():
                return result | {"discovery": "rollout-unavailable"}
            candidates = rollout_candidates(sessions, thread)
            path = next(candidates, None)
            if path is None:
                return result | {"discovery": "rollout-unavailable"}
            if next(candidates, None) is not None:
                return {"status": "incomplete", "discovery": "ambiguous-rollout", "thread_id": thread}
        else:
            path = rollout
        models = set()

        def session_metadata(record):
            payload = record.get("payload")
            if (record.get("type") != "session_meta" or not isinstance(payload, dict)
                    or payload.get("id") != thread or payload.get("cwd") != str(current.root)):
                raise ValueError("Rollout session metadata does not match the exec stream")
            session = identifier({"session_id": payload.get("session_id", thread)}, "session_id")
            if not THREAD_ID.fullmatch(session):
                raise ValueError("Invalid rollout session ID")
            return session

        def observe(record):
            payload = record.get("payload")
            kind = record.get("type")
            if kind == "session_meta" and session_metadata(record) != session:
                raise ValueError("Conflicting rollout session metadata")
            if kind == "turn_context" and isinstance(payload, dict):
                model, effort = payload.get("model"), payload.get("effort")
                if isinstance(model, str) and MODEL_LABEL.fullmatch(model):
                    if not isinstance(effort, str) or not MODEL_LABEL.fullmatch(effort):
                        effort = None
                    models.add((model, effort))

        with artifact(path, current.root_identity) as location, location.open() as stream:
            before = location.verify(stream)
            lines = snapshot_lines(stream)
            session = session_metadata(json_record(next(lines, b"")))
            report = analyze(lines, binding=(session, thread), observe=observe)
            after = location.verify(stream)
            source = str(location.path)
            if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
                    after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError("Rollout changed during measurement")
    except (OSError, ValueError, RuntimeError):
        return {"status": "incomplete", "discovery": "rollout-invalid"}

    result.update(usage_observation(report), discovery="matched",
                  thread_id=thread, session_id=session, source=source, completed=completed)
    if counters and result["status"] == "unavailable":
        result["status"] = "incomplete"
    result["observed_model"] = [
        {"model": model, "reasoning_effort": effort}
        for model, effort in sorted(models, key=lambda item: (item[0], item[1] or ""))
    ] or None
    # Compare overlapping fields; the exec stream has no total counter.
    aggregate = report.final_cumulative or (report.response_usage if report.unique_responses else None)
    if counters and (aggregate is None or any(
        getattr(aggregate, key) != value for key, value in counters.items() if value is not None
    )):
        result["status"] = "incomplete"
    return result


def analyze_file(path):
    path = Path(path)

    if path.is_symlink() or not path.is_file():
        raise ValueError("Invalid rollout file")

    with path.open("rb") as stream:
        return analyze_stream(stream)


def latest_rollout():
    root = Path(os.environ.get(
        "CODEX_HOME", str(Path.home() / ".codex")
    ))

    candidates = [
        path for path in
        (root / "sessions").rglob("rollout-*.jsonl")
        if path.is_file() and not path.is_symlink()
    ]

    if not candidates:
        raise ValueError("No rollout files found")

    return max(candidates, key=lambda path: path.stat().st_mtime)


def print_usage(label, usage):
    print(f"\n=== {label} ===")

    for name, value in usage.difference(Usage()).items():
        print(f"{name}: {value}")

    print("uncached_input_tokens:", usage.uncached_input_tokens)

    ratio = usage.cache_hit_ratio

    print(
        "cache_hit_ratio:",
        "N/A" if ratio is None else f"{ratio:.2%}",
    )


def main():
    parser = argparse.ArgumentParser(
        description="Inspect local Codex token telemetry"
    )

    parser.add_argument("--file", type=Path)

    args = parser.parse_args()

    try:
        report = analyze_file(
            args.file if args.file else latest_rollout()
        )
    except (OSError, ValueError):
        raise SystemExit("BLOCKED: rollout unavailable or invalid")

    print("=== AI-AUTO TOKEN TELEMETRY ===")

    for key in (
        "response_records",
        "unique_responses",
        "duplicate_responses",
        "conflicting_responses",
        "cumulative_snapshots",
        "repeated_snapshots",
        "counter_resets",
        "malformed_records",
        "invalid_records",
        "sessions",
        "threads",
        "turns",
    ):
        print(f"{key}: {getattr(report, key)}")

    if report.unique_responses:
        print_usage("UNIQUE RESPONSE USAGE", report.response_usage)
    else:
        print("\nUNIQUE RESPONSE USAGE: unavailable")

    if report.final_cumulative is not None:
        print_usage("FINAL CUMULATIVE USAGE", report.final_cumulative)

        if report.unique_responses:
            print("\n=== RESPONSE MINUS CUMULATIVE ===")
            for name, value in report.response_usage.difference(report.final_cumulative).items():
                print(f"{name}: {value}")

    print("\n=== RECONCILIATION ===")
    print("Result:", report.reconciliation)

    print("\n=== LIMITATIONS ===")
    print("Single rollout snapshot.")
    print("Identifiers used locally, never printed.")
    print("Response identity semantics are provisional.")
    print("Equality does not establish billing completeness.")
    print("No pricing or subscription quota inference.")
    print("No raw session content printed.")
    print("No model inference performed.")


if __name__ == "__main__":
    main()
