import io
import json
import os
import signal
import time
import subprocess
import sys
import tempfile
import unittest

from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import aiauto

from core.platform_support import WINDOWS, lock_exclusive

from core.quality.fingerprint import workspace_fingerprint, workspace_snapshot
from core.quality.receipt import validate_receipt
from core.quality.collector import collect
from core.quality.gate import evaluate

from core.routing.router import TaskAssessment, route
from core.execution.protocol import required_phases


ROOT = Path(__file__).resolve().parents[1]


class EvidenceTests(unittest.TestCase):

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)

        self.base = Path(self.temp.name)
        self.root = self.base / "repository"
        self.root.mkdir()

        subprocess.run(
            ["git", "init", "-q", str(self.root)],
            check=True,
            capture_output=True,
        )

        self.source = self.root / "source.txt"
        self.source.write_text("original\n")

        self.git("add", "source.txt")

        self.git(
            "-c", "user.name=AI-Auto Test",
            "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false",
            "commit", "-qm", "Initial state",
        )

        self.log = self.base / "evidence.log"

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), *args],
            check=True,
            capture_output=True,
        )

    def fingerprint(self):
        return workspace_fingerprint(self.root)

    def check(self, code):
        return collect(
            self.root,
            "tests",
            (sys.executable, "-c", code),
            self.log,
        )

    def cli(self, module, *args):
        return subprocess.run(
            [sys.executable, "-m", module, *map(str, args)],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

    @property
    def receipt(self):
        return self.base / "receipt.json"

    def collect_cli(self, code, module="aiauto_check", options=(), receipt=True, bind=True):
        if bind and self.contract.exists():
            options = (*options, "--contract", self.contract)
        return self.cli(
            module, "--project", self.root, "--check-id", "tests",
            "--log", self.log, *options,
            *(("--receipt", self.receipt) if receipt else ()),
            "--", sys.executable, "-c", code,
        )

    def handoff(self, *args, project=None):
        result = self.cli(
            "aiauto", *args, "--project", project or self.root,
            "--receipt", self.receipt,
        )
        self.assertEqual(len(result.stdout.splitlines()), 1, result.stderr)
        return result.returncode, json.loads(result.stdout)

    def validation(self, project=None):
        return self.handoff("evidence", project=project)

    @property
    def contract(self):
        return self.base / "contract.json"

    def approve(self, code, *, risk="ordinary", extra_checks=None):
        assessment = TaskAssessment("verified", risk, "bounded")
        selected = route(assessment)
        self.contract.write_text(json.dumps({
            "schema_version": 1, "project": str(self.root.resolve()),
            "task_id": "synthetic-task", "scope": "Verify synthetic project",
            "authorization": assessment.authorization, "risk": risk,
            "complexity": assessment.complexity,
            "checks": {"tests": [sys.executable, "-c", code], **(extra_checks or {})},
            "phases": required_phases(selected),
            "independent_review": selected.independent_review,
        }))

    def gate(self, *args, completed=("INSPECT", "IMPLEMENT", "VERIFY")):
        return self.handoff(
            "gate", "--contract", self.contract,
            "--implementer-id", "worker", "--useful-work",
            *(arg for phase in completed for arg in ("--completed", phase)),
            *args,
        )

    def test_legacy_receipt_cannot_satisfy_contract(self):
        self.approve("pass")
        self.assertEqual(self.collect_cli("pass", bind=False).returncode, 0)
        self.assertEqual(self.validation()[0], 0)
        self.assertEqual(self.gate()[1]["outcome"], "BLOCKED")

    def test_contract_rejects_incorrect_command_before_spawning(self):
        self.approve("pass")
        result = self.collect_cli("open('unexpected', 'w').close()")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.log.exists())
        self.assertFalse((self.root / "unexpected").exists())

    def test_acceptance_rejects_duplicate_singletons_and_risk_override(self):
        self.approve("pass", risk="critical")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        for arg in (("--contract", self.contract), ("--project", self.root),
                    ("--implementer-id", "worker"), ("--useful-work",),
                    ("--risk", "ordinary")):
            with self.subTest(arg=arg):
                code, decision = self.gate(*arg)
                self.assertEqual(code, 2)
                self.assertEqual(decision["outcome"], "BLOCKED")

    def test_altered_critical_contract_cannot_reuse_approved_receipt(self):
        self.approve("pass", risk="critical")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        data = json.loads(self.contract.read_text())
        self.contract.write_text(json.dumps(data | {"independent_review": False}))
        self.assertEqual(self.gate()[1]["reasons"], ["invalid_contract"])

        self.approve("pass", risk="ordinary")
        self.assertIn("wrong_contract", self.gate()[1]["reasons"][0])

    def test_gate_rejects_unapproved_argv_even_with_matching_binding(self):
        self.approve("pass")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        data = json.loads(self.receipt.read_text())
        data["argv"] = [sys.executable, "-c", "print('not the approved command')"]
        self.receipt.write_text(json.dumps(data))
        self.assertIn("unapproved_command", self.gate()[1]["reasons"][0])

    def test_old_fingerprint_version_is_rejected(self):
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        data = json.loads(self.receipt.read_text())
        self.receipt.write_text(json.dumps(data | {"fingerprint_version": 1}))
        self.assertEqual(self.validation()[1]["reason"], "unsupported_fingerprint")

    def test_persistent_mutation_between_snapshot_and_publication(self):
        self.approve("pass")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        for command in ("evidence", "gate"):
            with self.subTest(command=command):
                original = self.source.read_text()

                def mutate(*args, **kwargs):
                    result = validate_receipt(*args, **kwargs)
                    self.source.write_text("changed during validation")
                    return result

                argv = ["aiauto", command, "--project", str(self.root),
                        "--receipt", str(self.receipt)]
                if command == "gate":
                    argv += ["--contract", str(self.contract), "--implementer-id", "worker"]
                output = io.StringIO()
                with (patch.object(sys, "argv", argv),
                      patch.object(aiauto, "validate_receipt", side_effect=mutate),
                      redirect_stdout(output)):
                    self.assertEqual(aiauto.main(), 2)
                self.assertIn("state_changed", output.getvalue())
                self.source.write_text(original)

    def test_unsupported_index_flags(self):
        for flag in ("skip-worktree", "assume-unchanged"):
            with self.subTest(flag=flag):
                self.git("update-index", f"--{flag}", "source.txt")
                try:
                    with self.assertRaises(ValueError):
                        self.fingerprint()
                finally:
                    self.git("update-index", f"--no-{flag}", "source.txt")
        (self.root / "intent.txt").touch()
        self.git("add", "-N", "intent.txt")
        with self.assertRaises(ValueError):
            self.fingerprint()

    def test_symlink_loop_errors_are_structured(self):
        loop = self.base / "loop"
        loop.symlink_to(loop.name)
        code, data = self.validation(project=loop)
        self.assertEqual((code, data["reason"]), (2, "state_unavailable"))
        code, data = self.handoff("gate", "--contract", self.contract,
                                  "--implementer-id", "worker", project=loop)
        self.assertEqual((code, data["outcome"]), (2, "BLOCKED"))

    def test_artifact_directory_symlink_refused_by_streaming_bridge(self):
        real = self.base / "artifacts"
        real.mkdir()
        alias = self.base / "alias"
        alias.symlink_to(real, target_is_directory=True)
        self.log = alias / "evidence.log"
        result = self.collect_cli("pass", module="aiauto_local")
        self.assertEqual(result.returncode, 2)
        self.assertFalse((real / self.log.name).exists())

    def test_symlink_and_hardlink_logs_are_rejected(self):
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        alias = self.base / "other.log"
        alias.hardlink_to(self.log)
        self.assertEqual(self.validation()[1]["reason"], "log_unavailable")
        self.log.unlink()
        self.log.symlink_to(alias)
        self.assertEqual(self.validation()[1]["reason"], "log_unavailable")

    def descendant_command(self, wait_for_leader):
        ready = self.base / "ready"
        lock = self.base / "child.lock"
        child = (
            "import pathlib, sys, time;"
            f"sys.path.insert(0, {str(ROOT)!r});"
            "from core.platform_support import lock_exclusive;"
            f"f = open({str(lock)!r}, 'wb');"
            "lock_exclusive(f, False);"
            f"pathlib.Path({str(ready)!r}).touch();"
            "time.sleep(60)"
        )
        command = (
            "import pathlib, subprocess, sys, time\n"
            f"subprocess.Popen([sys.executable, '-c', {child!r}])\n"
            f"while not pathlib.Path({str(ready)!r}).exists(): time.sleep(0.01)\n"
        )
        if wait_for_leader:
            command += "time.sleep(60)\n"
        return command, ready, lock

    def assert_child_terminated(self, lock):
        deadline = time.monotonic() + 5
        with lock.open("r+b" if WINDOWS else "rb") as stream:
            while True:
                try:
                    lock_exclusive(stream, True)
                    return
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        self.fail("Managed child still holds its process lock")
                    time.sleep(0.02)

    def test_timeout_terminates_managed_child(self):
        command, ready, lock = self.descendant_command(wait_for_leader=True)
        result = self.collect_cli(command, options=("--timeout", 3))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(ready.exists())
        self.assert_child_terminated(lock)
        self.assertEqual(self.validation()[1]["reason"], "check_timed_out")

    def test_successful_leader_with_managed_child_cannot_publish_pass(self):
        command, ready, lock = self.descendant_command(wait_for_leader=False)
        result = self.collect_cli(command, options=("--timeout", 5))
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertTrue(ready.exists())
        self.assert_child_terminated(lock)
        self.assertEqual(self.validation()[1]["reason"], "check_incomplete")

    def test_streaming_bridge_interrupt_cancels_managed_child(self):
        command, ready, lock = self.descendant_command(wait_for_leader=True)
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        interrupt = signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT
        expected_code = 128 + (signal.SIGBREAK if WINDOWS else signal.SIGINT)
        with subprocess.Popen([
            sys.executable, "-m", "aiauto_local",
            "--project", str(self.root), "--check-id", "tests",
            "--log", str(self.log), "--receipt", str(self.receipt),
            "--timeout", "10", "--", sys.executable, "-c", command,
        ], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs) as process:
            deadline = time.monotonic() + 5
            while not ready.exists() and process.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            if process.poll() is None:
                process.send_signal(interrupt)
            _, stderr = process.communicate(timeout=10)
            self.assertTrue(ready.exists(), stderr)
            self.assertEqual(process.returncode, expected_code, stderr)
        self.assert_child_terminated(lock)
        self.assertFalse(self.receipt.exists())

    def interrupt_at_publication(self, boundary, *, receipt=True):
        script = """
import signal
import sys
from unittest.mock import patch

import aiauto_check
from core.quality import collector

boundary = sys.argv.pop(1)
owner = collector.Cancellation if boundary == "commit" else collector
name = "commit" if boundary == "commit" else "write_receipt"
original = getattr(owner, name)

def interrupt(*args, **kwargs):
    signal.raise_signal(signal.SIGINT)
    return original(*args, **kwargs)

with patch.object(owner, name, interrupt):
    raise SystemExit(aiauto_check.main(standalone=True))
"""
        args = ["--receipt", str(self.receipt)] if receipt else []
        return subprocess.run([
            sys.executable, "-c", script, boundary,
            "--project", str(self.root), "--check-id", "tests",
            "--log", str(self.log), *args, "--", sys.executable, "-c", "pass",
        ], cwd=ROOT, capture_output=True, text=True)

    def test_cancellation_before_publication_commit_prevents_success(self):
        for receipt in (True, False):
            with self.subTest(receipt=receipt):
                result = self.interrupt_at_publication("commit", receipt=receipt)
                self.assertEqual(result.returncode, 128 + signal.SIGINT, result.stderr)
                self.assertNotIn("Status: PASS", result.stdout)
                self.assertFalse(self.receipt.exists())
                self.log.unlink()

    def test_cancellation_after_commit_preserves_publication_and_exit(self):
        result = self.interrupt_at_publication("write_receipt")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Status: PASS", result.stdout)
        self.assertEqual(self.validation()[0], 0)

    def test_workspace_case_alias_cannot_contain_evidence(self):
        alias = self.base / "REPOSITORY"
        if not alias.exists():
            # Multiple spellings of a workspace are implementation-dependent.
            self.assertNotEqual(alias, self.root)
            return
        self.log = alias / "evidence.log"
        result = self.collect_cli("pass")
        self.assertEqual(result.returncode, 2)
        self.assertFalse(self.log.exists())

    def test_replaced_log_with_same_bytes_is_rejected(self):
        self.assertEqual(self.collect_cli("print('verified')").returncode, 0)
        replacement = self.log.with_suffix(".new")
        replacement.write_bytes(self.log.read_bytes())
        replacement.replace(self.log)
        self.assertEqual(self.validation()[1]["reason"], "log_replaced")

    def test_receipt_from_local_bridge(self):
        self.approve("print('verified')")
        result = self.collect_cli("print('verified')", module="aiauto_local")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("verified", result.stdout)
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt["schema_version"], 2)
        self.assertEqual(receipt["head"], self.git("rev-parse", "HEAD").stdout.decode().strip())
        self.assertEqual(receipt["before_state"], self.fingerprint())
        self.assertEqual(receipt["after_state"], self.fingerprint())
        self.assertEqual(receipt["status"], "PASS")
        self.assertEqual(receipt["exit_code"], 0)
        self.assertTrue(receipt["limitations"])
        self.assertEqual(self.validation()[0], 0)
        self.assertEqual(self.gate()[1]["outcome"], "ACCEPTED")

    def test_failed_receipt_from_actual_exit_status(self):
        self.approve("print('PASS'); raise SystemExit(7)")
        result = self.collect_cli("print('PASS'); raise SystemExit(7)")
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.validation()[1]["reason"], "check_failed")
        self.assertEqual(self.gate("--recovery-exhausted")[1]["outcome"], "FAILED")

    def test_rejects_stale_receipt(self):
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        self.source.write_text("changed after collection")
        self.assertEqual(self.validation()[1]["reason"], "stale_state")

    def test_rejects_receipt_in_an_identical_checkout(self):
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        clone = self.base / "clone"
        self.git("clone", "-q", str(self.root), str(clone))
        self.assertEqual(self.validation(clone)[1]["reason"], "wrong_project")

    def test_rejects_missing_and_modified_log(self):
        self.assertEqual(self.collect_cli("print('verified')").returncode, 0)
        self.log.write_text("different")
        self.assertEqual(self.validation()[1]["reason"], "log_changed")
        self.log.unlink()
        self.assertEqual(self.validation()[1]["reason"], "log_unavailable")

    def test_rejects_check_that_modified_state(self):
        result = self.collect_cli(
            "from pathlib import Path; Path('source.txt').write_text('changed')"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(self.validation()[1]["reason"], "workspace_changed")

    def test_rejects_incomplete_check(self):
        result = self.cli(
            "aiauto_check", "--project", self.root, "--check-id", "tests",
            "--log", self.log, "--receipt", self.receipt,
            "--", self.base / "missing-executable",
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(self.receipt.read_text())["after_state"], self.fingerprint())
        self.assertEqual(self.validation()[1]["reason"], "check_incomplete")

    def test_rejects_timeout(self):
        result = self.collect_cli(
            "import time; time.sleep(60)", options=("--timeout", 1)
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        receipt = json.loads(self.receipt.read_text())
        self.assertEqual(receipt["status"], "TIMEOUT")
        self.assertIsNone(receipt["exit_code"])
        self.assertEqual(self.validation()[1]["reason"], "check_timed_out")

    def test_rejects_unavailable_after_state(self):
        result = self.collect_cli(
            "from pathlib import Path; Path('link').symlink_to('source.txt')"
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIsNone(json.loads(self.receipt.read_text())["after_state"])
        (self.root / "link").unlink()
        self.assertEqual(self.validation()[1]["reason"], "state_unavailable")

    def test_validation_executes_no_commands(self):
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        current = workspace_snapshot(self.root)
        with patch("subprocess.Popen", side_effect=AssertionError("command executed")):
            evidence, reason = validate_receipt(self.receipt, current)
        self.assertIsNone(reason)
        self.assertEqual(evidence.status, "PASS")

    def test_rejects_malformed_and_unsupported_receipts(self):
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        current = workspace_snapshot(self.root)
        data = json.loads(self.receipt.read_text())
        variants = (
            ("{", "malformed_receipt"),
            ('{"schema_version":1,"schema_version":1}', "malformed_receipt"),
            (json.dumps({**data, "exit_code": False}), "malformed_receipt"),
            (json.dumps({**data, "after_state": []}), "malformed_receipt"),
            (json.dumps({**data, "duration_seconds": float("inf")}), "malformed_receipt"),
            (json.dumps({**data, "schema_version": 99}), "unsupported_schema"),
        )
        for content, reason in variants:
            with self.subTest(content=content):
                self.receipt.write_text(content)
                self.assertEqual(validate_receipt(self.receipt, current), (None, reason))

    def test_receipt_destination_validated_before_command(self):
        result = self.collect_cli(
            "from pathlib import Path; Path('unexpected').touch()",
            options=("--receipt", self.root / "receipt.json"),
            receipt=False,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertFalse((self.root / "unexpected").exists())
        self.assertFalse(self.log.exists())

    def test_gate_requires_declared_checks_and_phases(self):
        self.approve("pass", extra_checks={"lint": [sys.executable, "-c", "pass"]})
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        _, decision = self.gate()
        self.assertEqual(decision["outcome"], "PARTIAL")
        self.assertIn("Missing evidence: lint", decision["reasons"])
        self.assertEqual(self.gate(completed=())[1]["outcome"], "PARTIAL")

    def test_critical_gate_requires_independent_review(self):
        self.approve("pass", risk="critical")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        phases = ("INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW")
        _, decision = self.gate(completed=phases)
        self.assertEqual(decision["outcome"], "PARTIAL")
        self.assertIn("Independent review missing", decision["reasons"])

    def test_critical_gate_can_accept_explicit_current_review(self):
        self.approve("pass", risk="critical")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        phases = ("INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW")
        review = self.base / "review.json"
        receipt = json.loads(self.receipt.read_text())
        data = {
            "schema_version": 1,
            "project": str(self.root.resolve()),
            "task_id": "synthetic-task",
            "contract_digest": receipt["contract_digest"],
            "reviewer_id": "other-worker",
            "status": "PASS",
            "state_id": self.fingerprint(),
            "reference": "synthetic review",
            "unresolved_findings": [],
        }
        for overrides, outcome in (
            ({}, "ACCEPTED"),
            ({"reviewer_id": "worker"}, "PARTIAL"),
            ({"state_id": "0" * 64}, "PARTIAL"),
            ({"project": str(self.base)}, "BLOCKED"),
            ({"task_id": "another-task"}, "BLOCKED"),
            ({"contract_digest": "0" * 64}, "BLOCKED"),
        ):
            with self.subTest(overrides=overrides):
                review.write_text(json.dumps(data | overrides))
                _, decision = self.gate("--review", review, completed=phases)
                self.assertEqual(decision["outcome"], outcome)

    def test_gate_rejects_duplicate_and_unexpected_receipts(self):
        self.approve("pass")
        self.assertEqual(self.collect_cli("pass").returncode, 0)
        self.assertEqual(self.gate("--receipt", self.receipt)[1]["outcome"], "BLOCKED")

        data = json.loads(self.receipt.read_text())
        self.receipt.write_text(json.dumps(data | {"check_id": "unexpected"}))
        self.assertEqual(self.gate()[1]["outcome"], "BLOCKED")

    def test_legacy_cli_without_receipts(self):
        for module in ("aiauto_check", "aiauto_local"):
            with self.subTest(module=module):
                result = self.collect_cli("print('verified')", module=module, receipt=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("Status: PASS", result.stdout)
                self.assertFalse(self.receipt.exists())
                self.assertEqual(self.log.read_text(), "verified\n")
                self.log.unlink()

    def test_stable_fingerprint(self):
        self.assertEqual(
            self.fingerprint(), self.fingerprint()
        )
        self.assertEqual(len(self.fingerprint()), 64)

    def test_modified_file(self):
        before = self.fingerprint()
        self.source.write_text("modified\n")

        self.assertNotEqual(before, self.fingerprint())

    def test_untracked_file(self):
        before = self.fingerprint()

        (self.root / "new.txt").write_text("new\n")

        self.assertNotEqual(before, self.fingerprint())

    def test_deleted_file(self):
        before = self.fingerprint()
        self.source.unlink()

        self.assertNotEqual(before, self.fingerprint())

    def test_index_change(self):
        self.source.write_text("modified\n")
        before = self.fingerprint()

        self.git("add", "source.txt")

        self.assertNotEqual(before, self.fingerprint())

    def test_symlink_rejected(self):
        (self.root / "link").symlink_to(self.source)

        with self.assertRaises(ValueError):
            self.fingerprint()

    def test_pass_evidence(self):
        result = self.check("print('test passed')")

        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.evidence.status, "PASS")
        self.assertEqual(
            result.evidence.state_id, self.fingerprint()
        )
        self.assertEqual(len(result.log_sha256), 64)

        self.assertIn(
            "test passed", self.log.read_text()
        )

    def test_failed_evidence(self):
        result = self.check("raise SystemExit(7)")

        self.assertEqual(result.exit_code, 7)
        self.assertEqual(result.evidence.status, "FAIL")

    def test_workspace_mutation_invalidates_evidence(self):
        result = self.check(
            "from pathlib import Path; "
            "Path('source.txt').write_text('changed')"
        )

        self.assertEqual(result.exit_code, 0)
        self.assertIsNone(result.evidence)

    def test_acceptance_gate_integration(self):
        result = self.check("raise SystemExit(0)")

        selected = route(TaskAssessment(
            "verified", "ordinary", "bounded"
        ))

        def decision():
            return evaluate(
                route=selected,
                completed=required_phases(selected),
                required_checks=("tests",),
                evidence=(result.evidence,),
                state_id=self.fingerprint(),
                implementer_id="synthetic-worker",
                useful_work=True,
            )

        self.assertEqual(
            decision().outcome, "ACCEPTED"
        )

        self.source.write_text("changed after tests")

        self.assertNotEqual(
            decision().outcome, "ACCEPTED"
        )


if __name__ == "__main__":
    unittest.main()
