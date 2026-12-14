"""Measure unchanged gate requirements against released A10 in disposable checkouts."""

import argparse
import io
import json
import os
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import patch


def measure(root, case, candidate):
    from adapters.codex import task_execution
    from aiauto_check import SetOnce
    from core.context import memory
    from core.execution import task
    from core.quality import collector
    from core.quality.contract import load_contract
    from core.quality.fingerprint import workspace_snapshot

    project = root / "project"
    project.mkdir()
    paths = {"frontend/app.txt": "frontend", "shared/model.txt": "shared", "build.gradle": "build",
             "pnpm-lock.yaml": "lock", "configuration.txt": "unknown"}
    for path, data in paths.items():
        dest = project / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(data)
    for args in (("init", "-q"), ("add", "."), ("-c", "user.name=Fixture", "-c",
                 "user.email=fixture@example.invalid", "-c", "commit.gpgsign=false",
                 "commit", "-qm", "Fixture")):
        subprocess.run(["git", "-C", str(project), *args], check=True)

    critical = case == "G"
    names = ("frontend", "release-qualification", "shared")
    phases = ["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"] if critical else ["INSPECT", "IMPLEMENT", "VERIFY"]
    contract = root / "contract.json"
    contract.write_bytes(memory.encode({
        "schema_version": 1, "project": str(project), "task_id": "benchmark", "scope": "disposable project",
        "authorization": "verified", "risk": "critical" if critical else "ordinary", "complexity": "bounded",
        "checks": {name: ["/usr/bin/true"] for name in names}, "phases": phases, "independent_review": critical,
    }))
    manifest = root / "components.json"
    manifest.write_bytes(memory.encode({"schema_version": 1, "components": {
        "frontend": {"paths": ["frontend"], "depends_on": ["shared"], "diagnostics": ["frontend"]},
        "shared": {"paths": ["shared"], "depends_on": [], "diagnostics": ["shared"]},
    }}))
    store = root / "tasks"
    parser = argparse.ArgumentParser()
    task.add_task_command(parser.add_subparsers(), SetOnce)
    metrics = dict(calls=0, bytes=0, required_launches=0, diagnostic_launches=0,
                   fingerprint_ms=0, verification_ms=0)

    def cli(*args, expected=2, checkout=False):
        prefix = ["task", "--project", str(project)]
        if not checkout:
            prefix.extend(("--id", "benchmark", "--store", str(store)))
        opts = parser.parse_args([*prefix, *map(str, args)])
        output = io.BytesIO()
        with redirect_stdout(io.TextIOWrapper(output)):
            code = task.task_command(opts)
            raw = output.getvalue()
        assert code == expected, (args, code, raw)
        metrics["calls"] += 1
        metrics["bytes"] += len(raw)
        return json.loads(raw)

    def advance(*options, expected=2):
        return cli("advance", *(("--drive",) if candidate else ()), *options, expected=expected)

    def timed_fingerprint(*args, **kwargs):
        start = time.monotonic_ns()
        try:
            return workspace_snapshot(*args, **kwargs)
        finally:
            metrics["fingerprint_ms"] += (time.monotonic_ns() - start) / 1e6

    execute = collector.execute

    def timed_verify(*args, **kwargs):
        start = time.monotonic_ns()
        metrics["required_launches"] += 1
        try:
            return execute(*args, **kwargs)
        finally:
            metrics["verification_ms"] += (time.monotonic_ns() - start) / 1e6

    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, {"CODEX_SESSION_ID": "", "CODEX_THREAD_ID": ""}))
        stack.enter_context(patch.object(task_execution, "coordination_root", return_value=root / "coordination"))
        stack.enter_context(patch.object(task, "default_store", return_value=store))
        cli("upgrade", "--confirm-inventory", checkout=True, expected=0)
        for key in metrics:
            metrics[key] = 0
        for module in (task, task_execution, collector):
            stack.enter_context(patch.object(module, "workspace_snapshot", timed_fingerprint))
        stack.enter_context(patch.object(collector, "execute", side_effect=timed_verify))

        cli("start", "--contract", contract, "--implementer-id", "implementer", expected=0)
        if critical:
            advance("--complete", "INSPECT")
            advance("--complete", "PLAN", "--interactive", "start")
        else:
            advance("--complete", "INSPECT", "--interactive", "start")
        budget = tuple(v for name in names for v in ("--check-budget", name, "120")) if candidate else ()
        if case == "F":
            save = memory.save_record

            def interrupt(store_, record, before_commit=lambda: None):
                attempts = record.get("attempts", [])
                if attempts and attempts[-1].get("result", {}).get("status") == "PASS":
                    raise OSError("fixture: interrupted after first receipt")
                return save(store_, record, before_commit)

            with patch.object(memory, "save_record", side_effect=interrupt):
                interrupted = advance("--complete", "IMPLEMENT", "--verify-local", *budget)
            assert "interrupted" in interrupted["reason"]
            resumed = advance("--verify-local", *budget, expected=0)
            assert resumed["outcome"] == "ACCEPTED"
        else:
            verified = advance("--complete", "IMPLEMENT", "--verify-local", *budget,
                               expected=2 if critical else 0)
            if critical:
                assert verified["next_action"] == "obtain_independent_review"
                current = workspace_snapshot(project)
                review = root / "review.json"
                review.write_bytes(memory.encode({
                    "schema_version": 1, "project": str(project), "task_id": "benchmark",
                    "contract_digest": load_contract(contract, current).digest, "reviewer_id": "independent",
                    "status": "PASS", "reference": "fixture", "state_id": current.state_id,
                }))
                advance("--review", review, expected=0)
        replacements = {"B": ("frontend/app.txt",), "C": ("shared/model.txt",),
                        "D": ("build.gradle", "pnpm-lock.yaml"), "E": ("configuration.txt",)}
        for path in replacements.get(case, ()):
            (project / path).write_text("changed")
        before = metrics["required_launches"]
        decision = advance(expected=2 if case in replacements else 0)
        assert metrics["required_launches"] == before
        workflow = metrics.copy()
        # Equivalent evidence collection through status is fixture instrumentation.
        status = cli("status", expected=0)
        assert decision["outcome"] == status["assessment"]["outcome"]
        verified_current = [name for name, result in status["checks"].items() if result == "PASS"]
        stale = [name for name, result in status["checks"].items() if result == "stale_state"]
        assert len(status["attempts"]) == len(names)
        extra = None
        if candidate:
            start = time.monotonic_ns()
            prior = metrics.copy()
            plan = cli("verification-plan", "--base", workspace_snapshot(project).head,
                       "--impact-map", manifest, expected=0)
            planning_ms = (time.monotonic_ns() - start) / 1e6
            assert plan["gate_outcome"] == status["assessment"]["outcome"]
            assert plan["current_pass"] == verified_current
            assert plan["remaining_mandatory"] == stale
            assert metrics["required_launches"] == prior["required_launches"]
            extra = dict(calls=1, bytes=metrics["bytes"] - prior["bytes"], elapsed_ms=planning_ms,
                         fingerprint_ms=metrics["fingerprint_ms"] - prior["fingerprint_ms"],
                         suggested=plan["impact"]["diagnostic_suggestions"])

        return workflow | {"current_receipts": len(verified_current), "stale_receipts": len(stale),
                           "reused_after_interruption": 1 if case == "F" else 0,
                           "outcome": status["assessment"]["outcome"], "plan": extra}


if __name__ == "__main__":
    cli = argparse.ArgumentParser()
    cli.add_argument("--controller", type=Path, required=True)
    cli.add_argument("--candidate", action="store_true")
    args = cli.parse_args()
    sys.path.insert(0, str(args.controller.resolve(strict=True)))
    with tempfile.TemporaryDirectory() as path:
        root = Path(path).resolve()
        output = {}
        for case in "ABCDEFG":
            work = root / case
            work.mkdir()
            output[case] = measure(work, case, args.candidate)
        print(json.dumps(output, indent=2))
