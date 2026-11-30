"""Deterministic evidence collection CLI."""

import argparse
from pathlib import Path

from core.quality.collector import collect


def main():
    parser = argparse.ArgumentParser(
        description="Run a trusted deterministic verification command."
    )

    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--check-id", required=True)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("command", nargs=argparse.REMAINDER)

    args = parser.parse_args()

    command = args.command

    if command and command[0] == "--":
        command = command[1:]

    if not command:
        parser.error("Explicit command required")

    if args.timeout <= 0:
        parser.error("Timeout must be positive")

    result = collect(
        args.project.resolve(strict=True),
        args.check_id,
        tuple(command),
        args.log.absolute(),
        timeout=args.timeout,
    )

    evidence = getattr(result, "evidence", result)
    status = str(getattr(evidence, "status", "")).upper()

    print("Check:", args.check_id)
    print("Status:", status or "UNKNOWN")
    print("Model inference: NONE")

    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
