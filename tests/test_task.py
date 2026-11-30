import argparse
import io
import json
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from aiauto_check import SetOnce
from core.execution.task import add_task_command, task_command


class TaskTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.project = self.base / "project"
        self.source = self.project / "api.txt"
        self.make_project(self.project)
        self.store = self.base / "tasks"
        self.memory_store = self.base / "memory"
        self.contract = self.base / "contract.json"
        self.pause = self.base / "pause"
        self.ready = self.base / "ready"
        self.command = [sys.executable, "-c",
                        "import pathlib, time\n"
                        f"if pathlib.Path({str(self.pause)!r}).exists():\n"
                        f"    pathlib.Path({str(self.ready)!r}).touch()\n"
                        "    time.sleep(30)\n"
                        "print('verification')"]
        self.contract.write_text(json.dumps({
            "schema_version": 1, "project": str(self.project), "task_id": "task-1",
            "scope": "Synthetic API", "authorization": "verified", "risk": "ordinary",
            "complexity": "bounded", "checks": {"tests": self.command},
            "phases": ["INSPECT", "IMPLEMENT", "VERIFY"], "independent_review": False,
        }))

    @staticmethod
    def make_project(project):
        project.mkdir()
        (project / "api.txt").write_text("Stable API")
        for args in (("init", "-q"), ("add", "api.txt"), (
            "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture",
        )):
            subprocess.run(["git", "-C", str(project), *args], check=True)

    def cli(self, *args, code=0, module="aiauto"):
        result = subprocess.run(
            [sys.executable, "-m", module, *map(str, args)], capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout)
        return result.stdout

    def task_args(self, *args, project=None):
        return ["task", "--project", str(project or self.project), "--store",
                str(self.store), "--id", "task-1", *map(str, args)]

    def task(self, *args, code=0, project=None):
        return json.loads(self.cli(*self.task_args(*args, project=project), code=code))

    def start(self):
        return self.task("start", "--contract", self.contract, "--implementer-id", "worker")

    def update(self, revision, *args, code=0):
        return self.task("resume", "--expect-revision", revision, *args, code=code)

    def register(self, revision, receipt):
        result = self.update(revision, "--attempt", "tests", receipt)
        return result["attempts"][-1]["attempt_id"]

    def collector_args(self, receipt, attempt_id=None):
        attempt = () if attempt_id is None else ("--attempt-id", attempt_id)
        return ("--project", self.project, "--contract", self.contract, "--check-id",
                "tests", "--log", receipt.with_suffix(".log"), "--receipt", receipt,
                *attempt)

    def collect(self, receipt, attempt_id=None, *, code=0):
        self.cli(*self.collector_args(receipt, attempt_id),
                 "--", *self.command, code=code, module="aiauto_check")

    def interrupt_check(self, receipt, attempt_id):
        self.pause.touch()
        with subprocess.Popen([
            sys.executable, "-m", "aiauto_check",
            *map(str, self.collector_args(receipt, attempt_id)),
            "--timeout", "10", "--", *self.command,
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as check:
            deadline = time.monotonic() + 5
            while not self.ready.exists() and check.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            if check.poll() is None:
                check.send_signal(signal.SIGINT)
            _, stderr = check.communicate(timeout=10)
            self.assertTrue(self.ready.exists(), stderr)
            self.assertEqual(check.returncode, 130, stderr)
        self.pause.unlink()
        self.assertFalse(receipt.exists())

    def test_lifecycle_and_stale_evidence(self):
        self.assertEqual(self.start()["revision"], 1)
        memory = ("memory", "--project", self.project, "--store", self.memory_store)
        candidate = json.loads(self.cli(*memory, "candidate", "api", "--scope", ".",
                                       "--source", "api.txt", "--category", "invariant",
                                       "--statement", "Stable API"))
        self.cli(*memory, "approve", "api", "--approved-by", "developer",
                 "--expect", candidate["candidate_sha256"])
        (self.project / "AGENTS.md").write_text("Preserve the API")
        raw = self.cli(*self.task_args("context", "--scope", ".", "--term", "API",
                                      "--budget", 512, "--memory-store", self.memory_store))
        self.assertLessEqual(len(raw.encode()), 512)
        self.assertEqual(json.loads(raw)["records"][0]["id"], "api")
        self.assertEqual(json.loads(raw)["instructions"]["AGENTS.md"], "Preserve the API")
        self.update(1, "--complete", "INSPECT")
        self.update(2, "--complete", "IMPLEMENT")
        abandoned = self.base / "abandoned.json"
        receipt = self.base / "passed.json"
        self.interrupt_check(abandoned, self.register(3, abandoned))
        resumed = self.task("resume")
        self.assertEqual(resumed["next_action"], "resolve_verification")
        self.assertEqual(resumed["revision"], 4)
        self.collect(receipt, self.register(4, receipt))
        self.assertEqual(self.task("resume")["next_action"], "complete:VERIFY")
        self.update(5, "--complete", "VERIFY")
        gate = self.task("finalize", "--expect-revision", 6)
        self.assertEqual(gate["last_decision"]["outcome"], "ACCEPTED")
        self.assertEqual(gate["next_action"], "done")
        self.assertEqual(len(gate["attempts"]), 2)
        self.assertFalse(gate["history_complete"])
        self.source.write_text("Modified source")
        status = self.task("status")
        self.assertFalse(status["finalized"])
        self.assertEqual(status["checks"]["tests"], "stale_state")
        rejected = self.task("finalize", "--expect-revision", 7, code=2)
        self.assertEqual(rejected["last_decision"]["outcome"], "BLOCKED")

    def test_pending_attempt_never_falls_back_to_old_success(self):
        self.start()
        self.update(1, "--complete", "INSPECT")
        self.update(2, "--complete", "IMPLEMENT")
        old = self.base / "old.json"
        new = self.base / "new.json"
        old_id = self.register(3, old)
        self.collect(old, old_id)
        self.update(4, "--complete", "VERIFY")
        self.register(5, new)
        self.assertEqual(self.task("finalize", "--expect-revision", 6, code=2)
                         ["last_decision"]["outcome"], "BLOCKED")
        new.write_bytes(old.read_bytes())
        self.assertEqual(self.task("status")["checks"]["tests"], "wrong_attempt")

    def test_out_of_order_execution_cannot_be_handed_off_as_latest_attempt(self):
        self.start()
        self.update(1, "--complete", "INSPECT")
        self.update(2, "--complete", "IMPLEMENT")
        old, new, standalone = (self.base / f"{name}.json" for name in ("old", "new", "standalone"))
        old_id = self.register(3, old)
        new_id = self.register(4, new)
        self.assertNotEqual(old_id, new_id)
        self.collect(old, old_id)  # Starts after the newer registration.
        self.assertEqual(json.loads(old.read_bytes())["attempt_id"], old_id)
        self.update(5, "--complete", "VERIFY")
        new.write_bytes(old.read_bytes())
        self.assertEqual(self.task("finalize", "--expect-revision", 6, code=2)
                         ["checks"]["tests"], "wrong_attempt")
        new.unlink()
        self.collect(standalone)
        new.write_bytes(standalone.read_bytes())
        self.assertEqual(self.task("status")["checks"]["tests"], "unbound_attempt")
        new.unlink()
        self.collect(new, new_id)
        self.assertEqual(self.task("finalize", "--expect-revision", 7)
                         ["last_decision"]["outcome"], "ACCEPTED")

    def test_collector_rejects_attempt_from_another_contract(self):
        self.start()
        self.update(1, "--complete", "INSPECT")
        self.update(2, "--complete", "IMPLEMENT")
        receipt = self.base / "evidence.json"
        attempt_id = self.register(3, receipt)
        data = json.loads(self.contract.read_bytes())
        self.contract.write_text(json.dumps(data | {"scope": "Different approved contract"}))
        self.collect(receipt, attempt_id, code=2)
        self.assertFalse(receipt.exists())
        self.assertFalse(receipt.with_suffix(".log").exists())

    def test_start_rejects_conflicting_critical_and_ordinary_contracts(self):
        critical = self.base / "critical-contract.json"
        critical.write_text(json.dumps(json.loads(self.contract.read_bytes()) | {
            "risk": "critical", "independent_review": True,
            "phases": ["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"],
        }))
        for first, second in ((critical, self.contract), (self.contract, critical)):
            result = subprocess.run([
                sys.executable, "-m", "aiauto", *self.task_args(
                    "start", "--implementer-id", "worker",
                    "--contract", first, "--contract", second,
                ),
            ], capture_output=True, text=True)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn("--contract may only be supplied once", result.stderr)
        self.assertFalse(self.store.exists())
        registered = self.task("start", "--contract", critical, "--implementer-id", "worker")
        self.assertTrue(registered["route"]["independent_review"])
        self.task("start", "--contract", self.contract, "--implementer-id", "worker", code=2)
        self.assertTrue(self.task("status")["route"]["independent_review"])

    def test_start_rejects_repeated_singletons(self):
        base = self.task_args("start", "--contract", self.contract, "--implementer-id", "worker")
        for flag in ("--project", "--store", "--id", "--contract", "--implementer-id"):
            with self.subTest(flag=flag):
                index = base.index(flag)
                args = base[:index] + base[index:index + 2] + base[index:]
                result = subprocess.run([sys.executable, "-m", "aiauto", *args],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(f"{flag} may only be supplied once", result.stderr)
        self.assertFalse(self.store.exists())

    def test_critical_review_and_execution_history(self):
        contract = json.loads(self.contract.read_bytes())
        self.contract.write_text(json.dumps(contract | {
            "risk": "critical", "independent_review": True,
            "phases": ["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"],
        }))
        started = self.start()
        events = self.base / "events.jsonl"
        events.write_text('{"type":"synthetic fixture"}\n')
        self.update(1, "--history", events)
        self.update(2, "--complete", "INSPECT")
        self.update(3, "--complete", "PLAN")
        self.update(4, "--complete", "IMPLEMENT")
        receipt = self.base / "critical.json"
        self.collect(receipt, self.register(5, receipt))
        self.assertEqual(self.task("resume")["next_action"], "complete:VERIFY")
        self.update(6, "--complete", "VERIFY")
        self.assertEqual(self.task("resume")["next_action"], "obtain_independent_review")
        self.update(7, "--complete", "REVIEW")
        partial = self.task("finalize", "--expect-revision", 8, code=2)
        self.assertEqual(partial["last_decision"]["outcome"], "PARTIAL")
        review = self.base / "review.json"
        review.write_text(json.dumps({
            "schema_version": 1, "project": str(self.project), "task_id": "task-1",
            "contract_digest": started["contract_digest"], "reviewer_id": "reviewer",
            "status": "PASS", "reference": "synthetic test review",
            "state_id": partial["assessment"]["state_id"],
        }))
        self.update(9, "--review", review)
        accepted = self.task("finalize", "--expect-revision", 10)
        self.assertEqual(accepted["last_decision"]["outcome"], "ACCEPTED")
        self.assertEqual(accepted["history"], [str(events)])
        self.assertFalse(accepted["history_complete"])

    def test_invalid_transition_and_conflicting_update(self):
        self.start()
        self.update(1, "--complete", "VERIFY", code=2)
        self.update(1, "--complete", "INSPECT")
        self.assertIn("revision conflict", self.update(1, "--complete", "IMPLEMENT", code=2)
                      ["reason"])
        self.assertEqual(self.task("status")["completed"], ["INSPECT"])

    def test_malformed_state_and_project_isolation(self):
        self.start()
        other = self.base / "other"
        self.make_project(other)
        self.task("status", project=other, code=2)
        record = next(self.store.rglob("*.json"))
        record.write_text('{"revision":1,"revision":2}')
        self.assertEqual(self.task("status", code=2)["outcome"], "BLOCKED")

    def test_interrupted_publication_preserves_previous_revision(self):
        self.start()
        parser = argparse.ArgumentParser()
        add_task_command(parser.add_subparsers(), SetOnce)
        args = parser.parse_args(self.task_args(
            "resume", "--expect-revision", 1, "--complete", "INSPECT",
        ))
        with patch("core.context.memory.os.fsync", side_effect=KeyboardInterrupt):
            with redirect_stdout(io.StringIO()), self.assertRaises(KeyboardInterrupt):
                task_command(args)
        status = self.task("resume")
        self.assertEqual(status["revision"], 1)
        self.assertEqual(status["next_action"], "complete:INSPECT")
