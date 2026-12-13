"""Measure equivalent disposable A10 and Phase 03 workflows without inference."""

import argparse
import io
import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch


def fixture(case, driven, work):
    from adapters.codex import task_execution
    from core.context.memory import encode
    from core.execution import task
    from core.quality.collector import collect
    from core.quality.contract import load_contract
    from core.quality.fingerprint import workspace_snapshot
    from core.quality.receipt import read_object, read_receipt
    from aiauto_check import SetOnce

    root = work / "project"
    root.mkdir()
    (root / "source").write_text("fixture\n")
    for argv in [("init", "-q"), ("add", "source"),
                 ("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                  "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")]:
        subprocess.run(["git", "-C", str(root), *argv], check=True)

    store, contract, failure = (work / name for name in ("tasks", "contract.json", "failure"))
    review = case == "B"
    host_only = case in "DE"
    checks = {name: ["/usr/bin/true"] for name in ("alpha", "beta", "gamma")}
    if case == "E":
        del checks["gamma"]
    if case == "C":
        failure.touch()
        checks["beta"] = [sys.executable, "-c", "import pathlib,sys;sys.exit(pathlib.Path(sys.argv[1]).exists())",
                          str(failure)]
    budgets = {check: (8 + i if host_only else 8) for i, check in enumerate(checks)}
    phases = ["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"] if review else ["INSPECT", "IMPLEMENT", "VERIFY"]
    contract.write_text(json.dumps({
        "schema_version": 1, "project": str(root), "task_id": "benchmark", "scope": "disposable fixture",
        "authorization": "verified", "risk": "critical" if review else "ordinary", "complexity": "bounded",
        "checks": checks, "phases": phases, "independent_review": review,
    }))
    counters = dict(controller_invocations=0, host_verification_invocations=0, required_operator_actions=0,
                    response_bytes=0, advance_bytes=0, controller_ms=0, host_bridge_ms=0)
    actions = []
    parser = argparse.ArgumentParser()
    task.add_task_command(parser.add_subparsers(), SetOnce)

    def cli(*args, expected=2, checkout=False):
        prefix = ["task", "--project", str(root)]
        if not checkout:
            prefix.extend(("--id", "benchmark", "--store", str(store)))
        arguments = parser.parse_args([*prefix, *map(str, args)])
        buffer = io.BytesIO()
        started = time.monotonic_ns()
        with redirect_stdout(io.TextIOWrapper(buffer)):
            code = task.task_command(arguments)
            body = buffer.getvalue()
        counters["controller_ms"] += (time.monotonic_ns() - started) / 1e6
        counters["controller_invocations"] += 1
        counters["response_bytes"] += len(body)
        if args[0] == "advance":
            counters["advance_bytes"] += len(body)
        if code != expected:
            raise AssertionError((args, expected, code, body))
        return json.loads(body)

    def advance(*options, expected=2):
        return cli("advance", *(("--drive",) if driven else ()), *options, expected=expected)

    def budget_options(*names):
        return tuple(v for check in names for v in ("--check-budget", check, str(budgets[check])))

    def execute_host(handoff):
        check = handoff["check_id"]
        args = SimpleNamespace(project=root, task_store=store, task_id="benchmark", contract=contract,
                               check_id=check, log=Path(handoff["log"]), receipt=Path(handoff["receipt"]),
                               attempt_id=handoff["attempt_id"], confirm_legacy_state=None)
        av = shlex.split(handoff["command"])
        command = tuple(av[av.index("--") + 1:])
        assert command == tuple(checks[check]) and handoff["timeout_seconds"] == budgets[check]
        started = time.monotonic_ns()
        with task_execution.host_verification(args, command, budgets[check]) as expected:
            result = collect(root, check, command, args.log, budgets[check], receipt_path=args.receipt,
                             contract_path=contract, attempt_id=args.attempt_id, expected_state=expected)
        assert result.evidence.status == "PASS"
        counters["host_bridge_ms"] += (time.monotonic_ns() - started) / 1e6
        counters["host_verification_invocations"] += 1
        actions.append("exact_host_permission")

    with patch.object(task_execution, "coordination_root", return_value=work / "coordination"), \
         patch.object(task, "default_store", return_value=store):
        # Identical administrative setup is outside the task measurements.
        cli("upgrade", "--confirm-inventory", expected=0, checkout=True)
        for key in counters:
            counters[key] = 0
        started = time.monotonic_ns()
        actions.append("approve_contract_and_listed_checks")
        cli("start", "--contract", contract, "--implementer-id", "implementer", expected=0)
        if review:
            advance("--complete", "INSPECT")
            advance("--complete", "PLAN", "--interactive", "start")
        else:
            advance("--complete", "INSPECT", "--interactive", "start")

        if not host_only:
            expected = 0 if case == "A" else 2
            if driven:
                result = advance("--complete", "IMPLEMENT", "--verify-local", *budget_options(*checks), expected=expected)
            else:
                advance("--complete", "IMPLEMENT")
                result = advance("--verify-local", "--timeout", "8", expected=expected)
            if case == "C":
                assert result["next_action"] == "resolve_verification"
                failure.unlink()
                actions.append("authorize_failed_check_continuation")
                option = budget_options("beta") if driven else ("--timeout", "8")
                execute_host(advance("--register-check", "beta", *option)["verification"])
                option = budget_options("gamma") if driven else ("--timeout", "8")
                result = advance("--verify-local", *option, expected=0)
            if review:
                assert result["next_action"] == "obtain_independent_review"
                current = workspace_snapshot(root)
                path = work / "review.json"
                path.write_bytes(encode({"schema_version": 1, "project": str(root), "task_id": "benchmark",
                    "contract_digest": load_contract(contract, current).digest, "reviewer_id": "independent",
                    "status": "PASS", "reference": "fixture", "state_id": current.state_id}))
                actions.append("independent_review")
                result = advance("--review", path, expected=0)
        else:
            if not driven:
                advance("--complete", "IMPLEMENT")
            for i, check in enumerate(checks):
                options = (("--complete", "IMPLEMENT") if i == 0 else ()) + budget_options(*checks) if driven else (
                    "--register-check", check, "--timeout", str(budgets[check])
                )
                if case == "E" and i == 0:
                    with patch.object(task_execution, "verification_handoff", side_effect=OSError("interrupted publication")):
                        blocked = advance(*options)
                    assert "interrupted" in blocked["reason"]
                    actions.append("confirm_no_execution_before_recovery")
                    report = cli("status", "--show-handoff", check, expected=0)
                else:
                    report = advance(*options)
                execute_host(report["verification"])
            result = advance(expected=0)
        counters["workflow_wall_ms"] = (time.monotonic_ns() - started) / 1e6
    assert result["outcome"] == "ACCEPTED", result

    # Read-only fixture instrumentation is outside the measured workflow.
    current = workspace_snapshot(root)
    key = {"project": str(root), "root_identity": list(current.root_identity)}
    import hashlib
    namespace = hashlib.sha256(encode(key)).hexdigest()
    filename = hashlib.sha256(b"benchmark").hexdigest() + ".json"
    record = read_object(store / namespace / filename)
    receipts = [read_receipt(entry["receipt"], current.root_identity) for entry in record["attempts"]]
    evidence = [{"check": item.check_id, "status": item.status, "timeout": item.timeout_seconds,
                 "argv_matches_contract": tuple(item.argv) == tuple(checks[item.check_id]),
                 "current_workspace": item.before_state == item.after_state == current.state_id}
                for item in receipts]
    assert all(item["argv_matches_contract"] and item["current_workspace"] for item in evidence)
    return counters | {"required_operator_actions": len(actions), "operator_actions": actions,
                       "controller_checkpoints": len(record["checkpoints"]),
                       "durable_revision": record["revision"], "phase_transitions": record["completed"],
                       "evidence": evidence, "outcome": record["last_decision"]["outcome"],
                       "workspace_binding": [bool(entry.get("registration_state")) for entry in record["attempts"]]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--controller", type=Path, required=True)
    parser.add_argument("--driven", action="store_true")
    args = parser.parse_args()
    sys.path.insert(0, str(args.controller.resolve(strict=True)))
    # Fixtures always leave interactive usage unknown.
    with patch.dict(os.environ, {"CODEX_SESSION_ID": "", "CODEX_THREAD_ID": ""}), \
         tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary).resolve()
        results = {}
        for case in "ABCDE":
            work = root / case
            work.mkdir()
            results[case] = fixture(case, args.driven, work)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
