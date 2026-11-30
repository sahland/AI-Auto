"""Read-only Codex rollout telemetry reconciliation."""

import argparse
import json
import os

from dataclasses import dataclass
from pathlib import Path

from core.measurement.usage import Usage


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


def analyze(lines):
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
            record = json.loads(line)
        except (ValueError, UnicodeError):
            malformed_records += 1
            continue

        if not isinstance(record, dict):
            malformed_records += 1
            continue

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


def analyze_stream(stream):
    size = os.fstat(stream.fileno()).st_size

    if size > MAX_BYTES:
        raise ValueError("Rollout exceeds size limit")

    def snapshot_lines():
        remaining = size
        while remaining > 0:
            line = stream.readline(remaining)
            if not line:
                break
            remaining -= len(line)
            yield line

    return analyze(snapshot_lines())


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

    print_usage(
        "UNIQUE RESPONSE USAGE",
        report.response_usage,
    )

    if report.final_cumulative is not None:
        print_usage(
            "FINAL CUMULATIVE USAGE",
            report.final_cumulative,
        )

        print("\n=== RESPONSE MINUS CUMULATIVE ===")

        for name, value in report.response_usage.difference(
            report.final_cumulative
        ).items():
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
