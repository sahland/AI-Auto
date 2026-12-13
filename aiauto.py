"""AI-Auto command line entry point."""

import argparse
import json
import os
import platform
import re
import subprocess
import sys
import tomllib

from dataclasses import asdict
from pathlib import Path

from core.context.memory import add_memory_command, memory_command
from core.context.navigate import add_inspect_command, inspect_command
from core.routing.router import TaskAssessment, route
from core.execution.protocol import required_phases
from core.execution.project_identity import add_identity_command, identity_command
from core.execution.task import add_task_command, task_command
from aiauto_check import SetOnce
from core.quality.contract import load_contract, load_review
from core.quality.fingerprint import git, project_root, workspace_snapshot
from core.quality.gate import evaluate
from core.quality.receipt import validate_receipt
from adapters.codex.runtime import inspect_runtime
from adapters.codex.deployment import deploy, install_work, rollback
from adapters.antigravity.runtime import inspect_runtime as inspect_antigravity_runtime
from adapters.antigravity.deployment import install_work as install_antigravity_work


ROOT = Path(__file__).resolve().parent

REGISTRIES = {
    "codex": ROOT / "adapters/codex/routing/model_candidates.toml",
    "antigravity": ROOT / "adapters/antigravity/routing/model_candidates.toml",
}
REGISTRY = REGISTRIES["codex"]
RUNTIMES = ("codex", "antigravity")


def emit(data):
    print(json.dumps(data, indent=2, ensure_ascii=False))


def build_plan(assessment, runtime="codex"):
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

    registry_path = REGISTRY if runtime == "codex" else REGISTRIES[runtime]
    registry = tomllib.loads(
        registry_path.read_text(encoding="utf-8")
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


def commit_id(value):
    if not re.fullmatch(r"[a-fA-F0-9]{40}|[a-fA-F0-9]{64}", value):
        raise argparse.ArgumentTypeError("Expected a complete Git commit ID")
    return value.lower()


def controller_identity(expected_commit):
    root = ROOT.resolve()
    result = {
        "root": str(root), "commit": None, "branch": None, "detached": None,
        "git_clean": None, "expected_commit": expected_commit, "comparison": "UNAVAILABLE",
        "runtime_observations": {"ignored_paths": None},
    }
    try:
        project_root(root)
        commit = git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
        branch = git(root, "branch", "--show-current").decode(errors="replace").strip()
        clean = not git(root, "status", "--porcelain=v1", "--untracked-files=all", "--ignore-submodules=none")
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return result

    try:
        ignored = git(root, "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
        result["runtime_observations"]["ignored_paths"] = sorted(
            os.fsdecode(path) for path in ignored.split(b"\0") if path
        )
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        pass

    comparison = "NOT_REQUESTED"
    if expected_commit is not None:
        comparison = "MATCH" if commit == expected_commit else "MISMATCH"
    return result | {
        "commit": commit, "branch": branch or None, "detached": not branch,
        "git_clean": clean, "comparison": comparison,
    }


def doctor(expected_commit=None, runtime="codex"):
    python_ok = sys.version_info >= (3, 11)

    result = {
        "python": platform.python_version(),
        "python_supported": python_ok,
        "platform": platform.system(),
        "architecture": platform.machine(),
        "controller": controller_identity(expected_commit),
    }

    inspector = (
        inspect_runtime if runtime == "codex" else inspect_antigravity_runtime
    )
    try:
        result.update(inspector())
    except (
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ):
        result["compatibility"] = "BLOCKED"

    emit(result)

    compatible = (
        result.get("compatibility") == "TESTED_VERSION"
        if runtime == "codex"
        else result.get("compatibility") in {"TESTED_VERSION", "DETECTED_UNQUALIFIED"}
    )

    return (
        0 if python_ok
        and compatible
        and (expected_commit is None or result["controller"]["comparison"] == "MATCH")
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


def emit_handoff(data):
    print(json.dumps(data, separators=(",", ":")))


def task_assessment(args):
    return TaskAssessment(
        authorization=args.authorization,
        risk=args.risk,
        complexity=args.complexity,
        deterministic=args.deterministic,
    )


def add_assessment_arguments(parser):
    parser.add_argument(
        "--authorization", required=True,
        choices=("verified", "unknown", "denied"),
    )
    parser.add_argument(
        "--risk", required=True,
        choices=("ordinary", "critical", "unknown"),
    )
    parser.add_argument(
        "--complexity", required=True,
        choices=("mechanical", "bounded", "complex", "unknown"),
    )
    parser.add_argument("--deterministic", action="store_true")


def handoff_error(command, reason):
    if command == "evidence":
        emit_handoff({"status": "REJECTED", "reason": reason})
    else:
        emit_handoff({"outcome": "BLOCKED", "reasons": [reason]})
    return 2


class HandoffParser(argparse.ArgumentParser):
    handoff_command = None

    def error(self, message):
        if self.handoff_command:
            self.exit(handoff_error(self.handoff_command, "invalid_arguments"))
        super().error(message)


def publish(args, current, payload, code):
    try:
        latest = workspace_snapshot(current.root)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return handoff_error(args.command, "state_unavailable")
    if latest != current:
        return handoff_error(args.command, "state_changed")
    emit_handoff(payload)
    return code


def evidence_handoff(args):
    try:
        current = workspace_snapshot(args.project)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        return handoff_error(args.command, "state_unavailable")

    contract = None
    if args.contract is not None:
        try:
            contract = load_contract(args.contract, current)
        except (ValueError, OSError, TypeError, RuntimeError):
            rejected = ({"status": "REJECTED", "reason": "invalid_contract"}
                        if args.command == "evidence" else
                        {"outcome": "BLOCKED", "reasons": ["invalid_contract"]})
            return publish(args, current, rejected, 2)

    if args.command == "evidence":
        evidence, reason = validate_receipt(args.receipt, current, contract)
        if reason:
            return publish(args, current, {"status": "REJECTED", "reason": reason}, 1)
        return publish(args, current, {
            "status": "VALID",
            "check_id": evidence.check_id,
            "state_id": evidence.state_id,
        }, 0)

    evidence = []
    blockers = list(args.blocker)
    for number, receipt in enumerate(args.receipt, start=1):
        item, reason = validate_receipt(receipt, current, contract)
        if item is None:
            blockers.append(f"Receipt {number}: {reason}")
        else:
            evidence.append(item)

    try:
        review = load_review(args.review, current, contract) if args.review else None
        decision = evaluate(
            route=contract.selected_route,
            completed=tuple(args.completed),
            required_checks=tuple(contract.checks),
            evidence=tuple(evidence),
            state_id=current.state_id,
            implementer_id=args.implementer_id,
            review=review,
            blockers=tuple(blockers),
            useful_work=bool(args.useful_work),
            recovery_exhausted=bool(args.recovery_exhausted),
        )
    except (OSError, ValueError, TypeError, RuntimeError):
        return publish(args, current, {
            "outcome": "BLOCKED", "reasons": ["invalid_gate_inputs"],
        }, 2)

    code = {"ACCEPTED": 0, "FAILED": 1, "PARTIAL": 2, "BLOCKED": 2}[decision.outcome]
    return publish(args, current, asdict(decision), code)


def main():
    parser = HandoffParser(
        prog="aiauto",
        description="AI-Auto engineering infrastructure",
    )

    commands = parser.add_subparsers(
        dest="command",
        required=True,
    )

    diagnostic = commands.add_parser("doctor")
    diagnostic.add_argument("--expect-commit", type=commit_id, action=SetOnce)
    diagnostic.add_argument("--runtime", choices=RUNTIMES, default="codex")
    add_memory_command(commands)
    add_inspect_command(commands)
    add_task_command(commands, SetOnce)
    add_identity_command(commands)

    validation = commands.add_parser("validate")
    validation.add_argument(
        "--native",
        action="store_true",
    )

    routing = commands.add_parser("route")
    add_assessment_arguments(routing)
    routing.add_argument("--runtime", choices=RUNTIMES, default="codex")

    evidence = commands.add_parser(
        "evidence", help="Validate one local receipt", allow_abbrev=False,
    )
    evidence.handoff_command = "evidence"
    evidence.add_argument("--project", type=Path, required=True, action=SetOnce)
    evidence.add_argument("--receipt", type=Path, required=True, action=SetOnce)
    evidence.add_argument("--contract", type=Path, action=SetOnce)

    gate = commands.add_parser(
        "gate", help="Evaluate a developer-approved acceptance contract",
        allow_abbrev=False,
    )
    gate.handoff_command = "gate"
    gate.add_argument("--project", type=Path, required=True, action=SetOnce)
    gate.add_argument("--contract", type=Path, required=True, action=SetOnce)
    gate.add_argument("--receipt", type=Path, action="append", default=[])
    gate.add_argument("--completed", action="append", default=[])
    gate.add_argument("--implementer-id", required=True, action=SetOnce)
    gate.add_argument("--review", type=Path, action=SetOnce)
    gate.add_argument("--blocker", action="append", default=[])
    gate.add_argument("--useful-work", action=SetOnce, nargs=0, const=True)
    gate.add_argument("--recovery-exhausted", action=SetOnce, nargs=0, const=True)

    measurement = commands.add_parser("measure")
    measurement.add_argument("--file", type=Path)
    measurement.add_argument("--runtime", choices=RUNTIMES, default="codex")
    measurement.add_argument("--steps", metavar="START:END")

    for operation in ("deploy", "rollback"):
        deployment = commands.add_parser(operation)
        deployment.add_argument(
            "--project", type=Path, required=True
        )
        deployment.add_argument(
            "--apply", action="store_true"
        )

    work_install = commands.add_parser("install-work", allow_abbrev=False)
    work_install.add_argument("--project", type=Path, required=True)
    work_install.add_argument("--runtime", choices=RUNTIMES, default="codex")
    work_install.add_argument("--replace", action="store_true")

    args, extra = parser.parse_known_args()
    if extra:
        if args.command in {"evidence", "gate"}:
            return handoff_error(args.command, "invalid_arguments")
        parser.error("unrecognized arguments: " + " ".join(extra))

    if args.command == "install-work":
        installer = (
            install_work if args.runtime == "codex" else install_antigravity_work
        )
        try:
            emit(installer(args.project, replace=args.replace))
        except (OSError, ValueError) as error:
            emit({"status": "BLOCKED", "reason": str(error)})
            return 2
        return 0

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

    if args.command in {"evidence", "gate"}:
        return evidence_handoff(args)

    if args.command == "identity":
        return identity_command(args)

    if args.command == "task":
        return task_command(args)

    if args.command == "memory":
        return memory_command(args)

    if args.command == "inspect":
        return inspect_command(args)

    if args.command == "doctor":
        return doctor(args.expect_commit, runtime=args.runtime)

    if args.command == "validate":
        return validate(args.native)

    if args.command == "measure":
        if args.runtime == "antigravity":
            if not args.file:
                emit({
                    "status": "BLOCKED",
                    "reason": "Antigravity telemetry requires an explicit --file transcript path",
                })
                return 2
            command = [
                "-m", "adapters.antigravity.telemetry",
                "--file", os.path.abspath(str(args.file.expanduser())),
            ]
            if args.steps is not None:
                command.extend(["--steps", args.steps])
            return local_command(*command)

        if args.steps is not None:
            emit({
                "status": "BLOCKED",
                "reason": "--steps is supported only with --runtime antigravity",
            })
            return 2

        command = ["-m", "adapters.codex.telemetry"]

        if args.file:
            command.extend([
                "--file",
                str(args.file.expanduser().resolve()),
            ])

        return local_command(*command)

    if args.command == "route":
        result = build_plan(task_assessment(args), runtime=args.runtime)

        emit(result)

        return (
            0 if result["route"]["status"] == "READY"
            else 2
        )

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
