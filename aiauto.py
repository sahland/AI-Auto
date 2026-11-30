"""AI-Auto command line entry point."""

import argparse
import json
import platform
import subprocess
import sys
import tomllib

from dataclasses import asdict
from pathlib import Path

from core.routing.router import TaskAssessment, route
from core.execution.protocol import required_phases
from adapters.codex.runtime import inspect_runtime
from adapters.codex.deployment import deploy, rollback


ROOT = Path(__file__).resolve().parent

REGISTRY = (
    ROOT / "adapters/codex/routing/model_candidates.toml"
)


def emit(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_plan(assessment):
    selected = route(assessment)

    result = {
        "route": asdict(selected),
        "execution_allowed": False,
        "required_phases": [],
        "candidate_profile": None,
        "independent_review_candidate": None,
    }

    if selected.status != "READY":
        return result

    registry = tomllib.loads(
        REGISTRY.read_text(encoding="utf-8")
    )

    if registry.get("status") != "unverified":
        raise ValueError("Unexpected model registry status")

    profiles = registry["profiles"]

    result["required_phases"] = list(
        required_phases(selected)
    )

    result["candidate_profile"] = {
        "name": selected.profile,
        "status": "unverified",
        **profiles[selected.profile],
    }

    if selected.independent_review:
        result["independent_review_candidate"] = {
            "name": "independent_review",
            "status": "unverified",
            **profiles["independent_review"],
        }

    return result


def local_command(*args):
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
    ).returncode


def doctor():
    python_ok = sys.version_info >= (3, 11)

    result = {
        "python": platform.python_version(),
        "python_supported": python_ok,
        "platform": platform.system(),
        "architecture": platform.machine(),
    }

    try:
        result.update(inspect_runtime())
    except (
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ):
        result["compatibility"] = "BLOCKED"

    emit(result)

    return (
        0 if python_ok
        and result["compatibility"] == "TESTED_VERSION"
        else 2
    )


def validate(native=False):
    code = local_command(
        "-m", "unittest", "discover", "-s", "tests", "-v"
    )

    if code:
        return code

    if native:
        if doctor():
            return 2

        for script in (
            "agent_templates_smoke.py",
            "skill_templates_smoke.py",
        ):
            code = local_command(
                str(ROOT / "experiments" / script)
            )

            if code:
                return code

    return 0


def main():
    parser = argparse.ArgumentParser(
        prog="aiauto",
        description="AI-Auto engineering infrastructure",
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    commands.add_parser("doctor")

    validation = commands.add_parser("validate")
    validation.add_argument(
        "--native",
        action="store_true",
    )

    routing = commands.add_parser("route")

    routing.add_argument(
        "--authorization",
        required=True,
        choices=("verified", "unknown", "denied"),
    )

    routing.add_argument(
        "--risk",
        required=True,
        choices=("ordinary", "critical", "unknown"),
    )

    routing.add_argument(
        "--complexity",
        required=True,
        choices=(
            "mechanical", "bounded", "complex", "unknown"
        ),
    )

    routing.add_argument(
        "--deterministic",
        action="store_true",
    )

    measurement = commands.add_parser("measure")
    measurement.add_argument("--file", type=Path)

    for operation in ("deploy", "rollback"):
        deployment = commands.add_parser(operation)
        deployment.add_argument(
            "--project", type=Path, required=True
        )
        deployment.add_argument(
            "--apply", action="store_true"
        )

    args = parser.parse_args()

    if args.command in {"deploy", "rollback"}:
        operation = (
            deploy if args.command == "deploy" else rollback
        )

        try:
            emit(operation(args.project, args.apply))
        except (OSError, ValueError) as error:
            emit({
                "status": "BLOCKED",
                "reason": str(error),
            })
            return 2

        return 0

    if args.command == "doctor":
        return doctor()

    if args.command == "validate":
        return validate(args.native)

    if args.command == "measure":
        command = ["-m", "adapters.codex.telemetry"]

        if args.file:
            command.extend([
                "--file",
                str(args.file.expanduser().resolve()),
            ])

        return local_command(*command)

    if args.command == "route":
        assessment = TaskAssessment(
            authorization=args.authorization,
            risk=args.risk,
            complexity=args.complexity,
            deterministic=args.deterministic,
        )

        result = build_plan(assessment)

        emit(result)

        return (
            0 if result["route"]["status"] == "READY"
            else 2
        )

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
