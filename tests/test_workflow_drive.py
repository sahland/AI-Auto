import json
import re
import shlex
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import test_interactive_attribution
import test_task
from core.platform_support import WINDOWS, decode_windows_handoff

ROOT = Path(__file__).resolve().parents[1]
TRUE_CMD = [sys.executable, "-c", "pass"]
FALSE_CMD = [sys.executable, "-c", "raise SystemExit(1)"]


def parse_host_command(command):
    if WINDOWS:
        match = re.search(r"--windows-handoff '([^']+)'$", command)
        if match:
            return [sys.executable, str(ROOT / "aiauto_local.py"), *decode_windows_handoff(match[1])]
    return shlex.split(command)


class DriveTests(unittest.TestCase):
    def setUp(self):
        fixture = test_task.TaskTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.enterContext(patch.dict("os.environ", {"CODEX_SESSION_ID": "", "CODEX_THREAD_ID": ""}))
        fixture.cli = test_interactive_attribution.InteractiveLifecycleTests().in_process
        self.enterContext(patch("adapters.codex.task_execution.coordination_root",
                                return_value=fixture.base / "coordination"))
        self.enterContext(patch("core.execution.task.default_store", return_value=fixture.store))
        self.terminal = fixture.base / "fail"
        self.checks = {name: list(TRUE_CMD) for name in ("alpha", "beta", "gamma")}
        self.budgets = ("--check-budget", "alpha", "3", "--check-budget", "beta", "4",
                        "--check-budget", "gamma", "5")

    def initialize(self, risk="ordinary", complexity="bounded", deterministic=False, checks=None):
        data = json.loads(self.fixture.contract.read_bytes())
        phases = ["INSPECT", "IMPLEMENT", "VERIFY"]
        if risk == "critical":
            phases = ["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"]
        elif complexity == "complex":
            phases.insert(1, "PLAN")
        elif complexity == "mechanical":
            phases = ["EXECUTE", "VERIFY"]
        data.update(risk=risk, complexity=complexity, phases=phases, deterministic=deterministic,
                    independent_review=risk == "critical", checks=checks or self.checks)
        self.fixture.contract.write_text(json.dumps(data))
        self.fixture.start()
        self.fixture.cli("task", "--project", self.fixture.project, "upgrade", "--confirm-inventory")

    def drive(self, *args, code=2):
        return self.fixture.task("advance", "--drive", *args, code=code)

    def start_implementation(self):
        return self.drive("--complete", "INSPECT", "--interactive", "start")

    def test_standard_local_approved_batch_uses_exact_budgets_and_is_idempotent(self):
        self.initialize()
        boundary = self.start_implementation()
        self.assertEqual(boundary["phase"], "IMPLEMENT")
        result = self.drive("--complete", "IMPLEMENT", "--verify-local", *self.budgets, code=0)
        self.assertEqual((result["outcome"], result["stop_reason"]), ("ACCEPTED", "accepted"))
        self.assertNotIn("history", result)
        detail = self.fixture.task("status")
        self.assertEqual([(a["check_id"], a["timeout_seconds"]) for a in detail["attempts"]],
                         [("alpha", 3), ("beta", 4), ("gamma", 5)])
        self.assertTrue(all(a["registration_state"] == detail["last_decision"]["state_id"]
                            for a in detail["attempts"]))
        self.assertEqual(self.drive("--verify-local", *self.budgets, code=0)["revision"], result["revision"])

    def test_one_host_handoff_then_no_implicit_reissue(self):
        self.initialize()
        self.start_implementation()
        ready = self.drive("--complete", "IMPLEMENT", *self.budgets)
        self.assertEqual(ready["verification"]["check_id"], "alpha")
        self.assertEqual(ready["verification"]["timeout_seconds"], 3)
        blocked = self.drive(*self.budgets)
        self.assertEqual(blocked["next_action"], "recover_registered_check")
        self.assertNotIn("verification", blocked)
        self.assertEqual(len(self.fixture.task("status")["attempts"]), 1)

    def test_missing_budget_stops_before_batch(self):
        self.initialize()
        self.start_implementation()
        result = self.drive("--complete", "IMPLEMENT", "--verify-local", "--check-budget", "alpha", "3")
        self.assertEqual(result["next_action"], "authorize_verification")
        self.assertEqual(result["authorization"]["missing_budgets"], ["beta", "gamma"])
        self.assertEqual(self.fixture.task("status")["attempts"], [])

    def execute_host(self, verification):
        from pathlib import Path
        from types import SimpleNamespace
        from adapters.codex.task_execution import host_verification
        from core.quality.collector import collect

        argv = parse_host_command(verification["command"])
        command = tuple(argv[argv.index("--") + 1:])
        get = lambda key: Path(argv[argv.index(key) + 1])
        task_id = next(x.partition("=")[2] for x in argv if x.startswith("--task-id="))
        check = verification["check_id"]
        args = SimpleNamespace(
            project=self.fixture.project, task_store=get("--task-store"), task_id=task_id,
            contract=get("--contract"), check_id=check, log=get("--log"), receipt=get("--receipt"),
            attempt_id=verification["attempt_id"], confirm_legacy_state=None,
        )
        with host_verification(args, command, verification["timeout_seconds"]) as state:
            return collect(args.project, check, command, args.log, verification["timeout_seconds"],
                           receipt_path=args.receipt, contract_path=args.contract,
                           attempt_id=args.attempt_id, expected_state=state)

    def test_direct_stops_for_explicit_completion(self):
        self.initialize(complexity="mechanical", deterministic=True)
        self.assertEqual(self.drive()["next_action"], "complete:EXECUTE")
        result = self.drive("--complete", "EXECUTE", "--verify-local", *self.budgets, code=0)
        self.assertEqual(result["outcome"], "ACCEPTED")

    def test_complex_requires_plan_before_starting_implementation(self):
        self.initialize(complexity="complex")
        self.assertEqual(self.drive("--complete", "INSPECT")["next_action"], "complete:PLAN")
        self.drive("--complete", "PLAN", "--interactive", "start")
        self.assertEqual(self.drive("--complete", "IMPLEMENT", "--verify-local",
                                    *self.budgets, code=0)["outcome"], "ACCEPTED")

    def test_critical_stops_for_independent_review(self):
        self.initialize(risk="critical")
        self.drive("--complete", "INSPECT")
        self.drive("--complete", "PLAN", "--interactive", "start")
        waiting = self.drive("--complete", "IMPLEMENT", "--verify-local", *self.budgets)
        self.assertEqual(waiting["next_action"], "obtain_independent_review")
        state = self.fixture.task("status")
        review = self.fixture.base / "review.json"
        data = {"schema_version": 1, "task_id": "task-1", "project": str(self.fixture.project),
                "contract_digest": state["contract_digest"], "reviewer_id": "worker", "status": "PASS",
                "reference": "fixture", "state_id": state["assessment"]["state_id"]}
        review.write_text(json.dumps(data))
        self.assertEqual(self.drive("--review", review)["next_action"], "obtain_independent_review")
        review.write_text(json.dumps(data | {"reviewer_id": "independent"}))
        self.assertEqual(self.drive("--review", review, code=0)["outcome"], "ACCEPTED")

    def test_failed_batch_requires_explicit_continuation_and_reuses_receipts(self):
        import sys

        self.terminal.touch()
        self.initialize(checks=self.checks | {"beta": [sys.executable, "-c",
            f"import pathlib,sys;sys.exit(pathlib.Path({str(self.terminal)!r}).exists())"]})
        self.start_implementation()
        fail = self.drive("--complete", "IMPLEMENT", "--verify-local", *self.budgets)
        self.assertEqual(fail["verification_issues"], {"beta": "check_failed"})
        self.assertEqual(len(self.fixture.task("status")["attempts"]), 2)
        self.assertEqual(self.drive("--verify-local", *self.budgets)["next_action"], "resolve_verification")
        self.terminal.unlink()
        continuation = ("--register-check", "beta", "--check-budget", "beta", "4")
        handoff = self.drive(*continuation)["verification"]
        self.assertEqual(self.drive(*continuation)["stop_reason"], "previous_attempt_not_confirmed_terminal")
        self.assertEqual(self.execute_host(handoff).evidence.status, "PASS")
        self.assertEqual(self.drive("--verify-local", "--check-budget", "gamma", "5", code=0)["outcome"], "ACCEPTED")
        self.assertEqual([a["check_id"] for a in self.fixture.task("status")["attempts"]],
                         ["alpha", "beta", "beta", "gamma"])

    def test_denial_and_interrupted_handoff_do_not_start_the_next_check(self):
        from pathlib import Path

        self.initialize()
        self.start_implementation()
        entry = self.drive("--complete", "IMPLEMENT", *self.budgets)["verification"]
        # The client denial is represented by withholding the host invocation.
        self.assertFalse(Path(entry["log"]).exists())
        self.assertFalse(Path(entry["receipt"]).exists())
        self.assertEqual(self.drive()["next_action"], "recover_registered_check")
        recovery = self.fixture.task("status", "--show-handoff", "alpha")["verification"]
        self.assertEqual(recovery["command"], entry["command"])
        Path(entry["log"]).touch()
        self.assertEqual(self.drive(*self.budgets)["next_action"], "resolve_verification")
        refused = self.fixture.task("status", "--show-handoff", "alpha", code=2)
        self.assertEqual(refused["outcome"], "BLOCKED")
        self.assertEqual(len(self.fixture.task("status")["attempts"]), 1)

    def test_stale_workspace_blocks_pending_handoff_and_reuse(self):
        self.initialize()
        self.start_implementation()
        entry = self.drive("--complete", "IMPLEMENT", *self.budgets)["verification"]
        self.assertEqual(self.execute_host(entry).evidence.status, "PASS")
        self.fixture.source.write_text("changed after first check")
        report = self.drive("--verify-local", *self.budgets)
        self.assertEqual(report["verification_issues"]["alpha"], "stale_state")
        self.assertEqual(len(self.fixture.task("status")["attempts"]), 1)

    def test_partial_local_checkpoint_reuses_published_receipt(self):
        from core.context import memory

        self.initialize()
        self.start_implementation()
        save = memory.save_record

        def interrupt(store, record, before_commit=lambda: None):
            attempts = record.get("attempts", [])
            if attempts and attempts[-1].get("result", {}).get("status") == "PASS":
                raise OSError("fixture: interrupted after receipt publication")
            return save(store, record, before_commit)

        with patch.object(memory, "save_record", side_effect=interrupt):
            blocked = self.drive("--complete", "IMPLEMENT", "--verify-local", *self.budgets)
        self.assertIn("interrupted", blocked["reason"])
        self.assertEqual(self.drive("--verify-local", *self.budgets, code=0)["outcome"], "ACCEPTED")
        self.assertEqual([a["check_id"] for a in self.fixture.task("status")["attempts"]],
                         ["alpha", "beta", "gamma"])

    def test_coordination_blocks_foreign_ownership_and_lock_contention(self):
        from adapters.codex.task_execution import checkout_execution, set_pending
        from core.quality.fingerprint import workspace_snapshot

        self.initialize()
        checkout = workspace_snapshot(self.fixture.project)
        with checkout_execution(checkout) as (shared, _):
            self.assertEqual(self.drive()["outcome"], "BLOCKED")
            set_pending(shared, {"task": "different", "store": [1, 2], "id": "other", "kind": "interactive"})
        blocked = self.drive("--check-budget", "alpha", "3")
        self.assertIn("belongs to another task store", blocked["reason"])
        self.assertEqual(self.fixture.task("status")["attempts"], [])

    def test_drive_refuses_enrolled_identity_discontinuity(self):
        from dataclasses import replace
        from core.execution import project_identity
        from core.quality.fingerprint import workspace_snapshot

        self.initialize()
        checkout = workspace_snapshot(self.fixture.project)
        project_identity.register(checkout, (self.fixture.store,), ())
        dev, ino = checkout.root_identity
        with patch("core.execution.task.workspace_snapshot", return_value=replace(checkout, root_identity=(dev + 1, ino))):
            blocked = self.drive()
        self.assertIn("identity changed", blocked["reason"])
        self.assertEqual(self.fixture.task("status")["attempts"], [])

    def test_pending_codex_observation_materializes_on_existing_drive(self):
        from test_interactive_attribution import SESSION, SAMPLE, marker, response, snapshot

        self.initialize()
        home = self.fixture.base / "codex"
        rollout = home / "sessions/2026/12/14" / f"rollout-fixture-{SESSION}.jsonl"
        rollout.parent.mkdir(parents=True)
        with patch.dict("os.environ", {"CODEX_HOME": str(home), "CODEX_SESSION_ID": SESSION,
                                       "CODEX_THREAD_ID": SESSION}):
            meta = json.dumps({"type": "session_meta", "payload": {
                "id": SESSION, "session_id": SESSION, "cwd": str(self.fixture.project),
            }})
            rollout.write_text(meta + "\n")
            first = self.start_implementation()["telemetry_boundary"].split(":")[0]
            with rollout.open("a") as stream:
                stream.write("\n".join([marker(first, "start"), response(session=SESSION, thread=SESSION),
                                         snapshot(SAMPLE)]) + "\n")
            close = self.drive("--complete", "IMPLEMENT", "--verify-local", *self.budgets, code=0)
            self.assertEqual(close["economics"]["scoped_interactive_usage"][0]["usage_status"], "pending")
            with rollout.open("a") as stream:
                stream.write(marker(close["telemetry_boundary"].split(":")[0], "end") + "\n")
            final = self.drive(code=0)
            self.assertEqual(final["economics"]["interactive_usage"], "measured")

    def test_explicit_host_registration_cannot_skip_a_denied_or_unregistered_check(self):
        self.initialize()
        self.start_implementation()
        skip = ("--register-check", "beta", "--check-budget", "beta", "4")
        blocked = self.drive("--complete", "IMPLEMENT", *skip)
        self.assertEqual(blocked["stop_reason"], "earlier_or_conflicting_verification")
        self.assertNotIn("verification", blocked)
        alpha = self.drive(*self.budgets)["verification"]
        self.assertEqual(alpha["check_id"], "alpha")
        blocked = self.drive(*skip)
        self.assertEqual(blocked["stop_reason"], "earlier_or_conflicting_verification")
        self.assertNotIn("verification", blocked)
        self.assertEqual(len(self.fixture.task("status")["attempts"]), 1)

    def test_archived_host_metadata_cannot_prove_terminal_after_log_loss(self):
        from pathlib import Path

        self.initialize(checks=self.checks | {"alpha": list(FALSE_CMD)})
        self.start_implementation()
        handoff = self.drive("--complete", "IMPLEMENT", *self.budgets)["verification"]
        self.assertEqual(self.execute_host(handoff).evidence.status, "FAIL")
        self.drive()
        Path(handoff["log"]).unlink()
        blocked = self.drive("--register-check", "alpha", "--check-budget", "alpha", "3")
        self.assertEqual(blocked["stop_reason"], "previous_attempt_not_confirmed_terminal")
        self.assertNotIn("verification", blocked)
        self.assertEqual(len(self.fixture.task("status")["attempts"]), 1)

    def test_signal_during_receipt_publication_stops_before_next_attempt(self):
        import signal
        from core.quality import collector

        self.initialize()
        self.start_implementation()
        write_receipt = collector.write_receipt

        def signal_at_commit(artifact, record):
            signal.raise_signal(signal.SIGINT)
            return write_receipt(artifact, record)

        with patch.object(collector, "write_receipt", side_effect=signal_at_commit):
            result = self.drive("--complete", "IMPLEMENT", "--verify-local", *self.budgets)
        self.assertEqual(result["stop_reason"], "verification_interrupted")
        state = self.fixture.task("status")
        self.assertEqual(state["checks"]["alpha"], "PASS")
        self.assertEqual(len(state["attempts"]), 1)
        self.assertEqual(self.drive("--verify-local", *self.budgets, code=0)["outcome"], "ACCEPTED")
