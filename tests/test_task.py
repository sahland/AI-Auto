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


class TaskExecutionTests(unittest.TestCase):
    setUp = TaskTests.setUp
    make_project = staticmethod(TaskTests.make_project)
    cli = TaskTests.cli
    task_args = TaskTests.task_args
    task = TaskTests.task
    start = TaskTests.start
    update = TaskTests.update

    def prepare(self, *, critical=False, failing_check=False):
        data = json.loads(self.contract.read_bytes())
        if critical:
            data.update(risk="critical", independent_review=True,
                        phases=["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"])
        if failing_check:
            data["checks"]["tests"] = [sys.executable, "-c", "raise SystemExit(7)"]
        self.contract.write_text(json.dumps(data))
        self.start()
        revision = 1
        for phase in (("INSPECT", "PLAN") if critical else ("INSPECT",)):
            self.update(revision, "--complete", phase)
            revision += 1
        return revision

    def execute(self, *args, launch=None):
        import aiauto
        from adapters.codex import execution, task_execution

        if launch is None:
            launch = AssertionError("Unexpected native execution")
        output = io.BytesIO()
        with (patch.object(sys, "argv", ["aiauto", *self.task_args("execute", *args)]),
              patch.object(task_execution, "coordination_root", return_value=self.base / "coordination"),
              patch.object(execution, "execute", side_effect=launch) as adapter,
              patch("sys.stdout") as stdout):
            stdout.buffer = output
            code = aiauto.main()
        return code, json.loads(output.getvalue()), adapter.call_count

    def fake(self, root, profile, prompt, home, path, *, allow_inference, status="PROCESS_COMPLETED"):
        from adapters.codex.execution import NativeResult

        self.assertTrue(allow_inference)
        self.assertIn("Synthetic API", prompt)
        self.assertNotEqual(profile, "independent_review")
        path.mkdir(mode=0o700)
        events, diagnostics, final = (path / name for name in
                                      ("events.jsonl", "stderr.log", "final-message.txt"))
        for file in (events, diagnostics, final):
            file.touch()
        return NativeResult(status, 0 if status == "PROCESS_COMPLETED" else 7,
                            0.1, events, diagnostics, final)

    def launch(self, fake=None, *options):
        home = self.base / "dedicated"
        (home / ".codex").mkdir(parents=True, exist_ok=True)
        return self.execute("--allow-inference", "--native-home", home, *options,
                            launch=fake or self.fake)

    def test_execute_successful_lifecycle(self):
        self.prepare()
        memory = ("memory", "--project", self.project, "--store", self.memory_store)
        candidate = json.loads(self.cli(*memory, "candidate", "api", "--scope", ".",
                                       "--source", "api.txt", "--category", "invariant",
                                       "--statement", "Stable API"))
        self.cli(*memory, "approve", "api", "--approved-by", "developer",
                 "--expect", candidate["candidate_sha256"])
        (self.project / "AGENTS.md").write_text("Preserve the API")

        def fake(*args, **kwargs):
            self.assertIn("Stable API", args[2])
            self.assertIn("Preserve the API", args[2])
            self.source.write_text("Implemented API")
            return self.fake(*args, **kwargs)

        code, launched, calls = self.launch(fake, "--memory-store", self.memory_store,
                                           "--term", "API", "--budget", 512)
        self.assertEqual((code, calls), (2, 1))
        self.assertEqual(launched["completed"], ["INSPECT"])
        self.assertEqual(launched["execution"]["usage"]["status"], "unavailable")
        self.assertEqual(self.launch()[2], 0)
        code, reconciled, calls = self.execute("--usage", launched["execution"]["id"],
                                               launched["history"][0])
        self.assertEqual((code, calls), (0, 0))
        self.update(reconciled["revision"], "--complete", "IMPLEMENT")
        code, final, calls = self.execute()
        self.assertEqual((code, calls), (0, 0))
        self.assertEqual(final["last_decision"]["outcome"], "ACCEPTED")
        self.assertEqual(final["completed"], ["INSPECT", "IMPLEMENT", "VERIFY"])
        attempt = final["attempts"][0]
        receipt = json.loads(Path(attempt["receipt"]).read_bytes())
        self.assertEqual(receipt["attempt_id"], attempt["attempt_id"])
        self.assertEqual(self.execute()[1]["revision"], final["revision"])
        self.source.write_text("Later edit")
        code, stale, _ = self.execute()
        self.assertEqual(code, 2)
        self.assertEqual(stale["checks"]["tests"], "stale_state")
        self.assertEqual(len(stale["attempts"]), 1)

    def test_execute_critical_requests_distinct_review(self):
        revision = self.prepare(critical=True)
        self.update(revision, "--complete", "IMPLEMENT")
        code, pending, calls = self.execute()
        self.assertEqual((code, calls), (2, 0))
        self.assertEqual(pending["next_action"], "obtain_independent_review")
        self.assertEqual(pending["last_decision"]["outcome"], "PARTIAL")
        review = self.base / "review.json"
        review.write_text(json.dumps({
            "schema_version": 1, "task_id": "task-1", "project": str(self.project),
            "contract_digest": pending["contract_digest"], "reviewer_id": "reviewer",
            "status": "PASS", "reference": "independent synthetic fixture",
            "state_id": pending["assessment"]["state_id"],
        }))
        updated = self.update(pending["revision"], "--review", review)
        rollout = self.base / "rollout.jsonl"
        from test_telemetry import response, snapshot
        rollout.write_text(response() + "\n" + snapshot() + "\n")
        code, linked, _ = self.execute("--usage", "review", rollout)
        self.assertEqual(code, 0)
        self.assertGreater(linked["revision"], updated["revision"])
        self.assertEqual(linked["review_usage"]["status"], "measured")
        code, final, calls = self.execute()
        self.assertEqual((code, calls), (0, 0))
        self.assertIn("REVIEW", final["completed"])

    def test_execute_requires_inference_consent(self):
        revision = self.prepare()
        code, result, calls = self.execute()
        self.assertEqual((code, calls), (2, 0))
        self.assertEqual(result["revision"], revision)
        self.assertEqual(result["next_action"], "authorize_inference_or_implement_manually")

    def test_execute_does_not_retry_failed_implementation_or_verification(self):
        self.prepare(failing_check=True)
        code, result, calls = self.launch(
            lambda *args, **kwargs: self.fake(*args, **kwargs, status="PROCESS_FAILED"),
        )
        self.assertEqual((code, calls), (2, 1))
        self.assertEqual(result["execution"]["exit_code"], 7)
        self.assertEqual(self.launch()[2], 0)
        # Simulate the operator resolving the implementation failure manually.
        self.update(result["revision"], "--complete", "IMPLEMENT")
        code, failed, calls = self.execute()
        self.assertEqual((code, calls), (2, 0))
        self.assertEqual(failed["checks"]["tests"], "check_failed")
        self.assertEqual(failed["attempts"][0]["result"]["exit_code"], 7)
        self.assertEqual(len(self.execute()[1]["attempts"]), 1)

    def test_execute_interruption_requires_reconciliation(self):
        self.prepare()

        def interrupted(*args, **kwargs):
            self.fake(*args, **kwargs)
            raise KeyboardInterrupt

        code, stopped, calls = self.launch(interrupted)
        self.assertEqual((code, calls), (2, 1))
        self.assertEqual(stopped["execution"]["status"], "INTERRUPTED")
        self.assertTrue(Path(stopped["history"][0]).exists())
        self.assertEqual(self.launch()[1]["next_action"], "reconcile_implementation")
        self.update(stopped["revision"], "--complete", "IMPLEMENT", code=2)
        _, reconciled, _ = self.execute("--reconcile", stopped["execution"]["id"])
        self.assertEqual(reconciled["execution"]["status"], "RECONCILED")
        self.assertEqual(self.launch()[2], 0)
        self.update(reconciled["revision"], "--complete", "IMPLEMENT")
        self.assertEqual(self.execute()[0], 0)

    def alternate_store(self, name, project=None):
        project = project or self.project
        contract = self.contract
        if project.resolve() != self.project:
            contract = self.base / (name + "-contract.json")
            data = json.loads(self.contract.read_bytes())
            contract.write_text(json.dumps(data | {"project": str(project)}))
        store = self.base / name
        prefix = ["task", "--project", str(project), "--store", str(store), "--id", "task-1"]
        self.cli(*prefix, "start", "--contract", contract, "--implementer-id", "worker")
        self.cli(*prefix, "resume", "--expect-revision", 1, "--complete", "INSPECT")
        return prefix

    def concurrent_execution(self, prefix, name):
        script = """
import sys, time
from pathlib import Path
from unittest.mock import patch
import aiauto
from adapters.codex import execution, task_execution

coordination, entered, release = map(Path, sys.argv[1:4])
del sys.argv[1:4]

def fake(root, profile, prompt, home, path, *, allow_inference):
    path.mkdir()
    entered.touch()
    deadline = time.monotonic() + 12
    while release.name != "none" and not release.exists():
        if time.monotonic() >= deadline:
            raise RuntimeError("fixture barrier timed out")
        time.sleep(0.02)
    return execution.NativeResult("PROCESS_COMPLETED", 0, 0.1, path / "events.jsonl",
                                  path / "stderr.log", path / "final-message.txt")

with (patch.object(task_execution, "coordination_root", return_value=coordination),
      patch.object(execution, "execute", side_effect=fake)):
    raise SystemExit(aiauto.main())
"""
        home = self.base / "dedicated"
        (home / ".codex").mkdir(parents=True, exist_ok=True)
        return subprocess.Popen([
            sys.executable, "-c", script, str(self.base / "coordination"),
            str(self.base / (name + "-entered")),
            str(self.base / ("release" if name == "first" else "none")),
            *prefix, "execute", "--allow-inference", "--native-home", str(home),
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_execute_coordinates_stores_and_allows_unrelated_checkout(self):
        self.prepare()
        alias = self.base / "alias"
        alias.symlink_to(self.project, target_is_directory=True)
        second = self.alternate_store("second", alias)
        other = self.base / "other-project"
        self.make_project(other)
        independent = self.alternate_store("independent", other)
        with self.concurrent_execution(self.task_args(), "first") as first:
            try:
                deadline = time.monotonic() + 6
                while not (self.base / "first-entered").exists() and first.poll() is None:
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.02)
                self.assertTrue((self.base / "first-entered").exists())
                with self.concurrent_execution(second, "second") as blocked:
                    out, error = blocked.communicate(timeout=6)
                    self.assertEqual(blocked.returncode, 2, error)
                    self.assertEqual(json.loads(out)["outcome"], "BLOCKED")
                    self.assertFalse((self.base / "second-entered").exists())
                with self.concurrent_execution(independent, "other") as unrelated:
                    out, error = unrelated.communicate(timeout=6)
                    self.assertEqual(unrelated.returncode, 2, error)
                    self.assertEqual(json.loads(out)["execution"]["status"], "PROCESS_COMPLETED")
                    self.assertIsNone(first.poll())
            finally:
                (self.base / "release").touch()
                out, error = first.communicate(timeout=6)
            self.assertEqual(first.returncode, 2, error)
            self.assertEqual(json.loads(out)["execution"]["status"], "PROCESS_COMPLETED")

    def test_execute_shared_uncertainty_requires_owning_store_reconciliation(self):
        self.prepare()
        second = self.alternate_store("second")
        _, interrupted, _ = self.launch(KeyboardInterrupt)
        execution_id = interrupted["execution"]["id"]
        with self.concurrent_execution(second, "second") as blocked:
            out, error = blocked.communicate(timeout=6)
            self.assertEqual(blocked.returncode, 2, error)
            self.assertIn(execution_id, json.loads(out)["reason"])
            self.assertFalse((self.base / "second-entered").exists())
        original_store = self.store
        self.store = self.base / "second"
        try:
            code, denied, _ = self.execute("--reconcile", execution_id)
            self.assertEqual(code, 2)
            self.assertIn("another task store", denied["reason"])
        finally:
            self.store = original_store
        _, repaired, _ = self.execute("--reconcile", execution_id)
        self.assertEqual(repaired["execution"]["status"], "RECONCILED")
        with self.concurrent_execution(second, "second") as allowed:
            out, error = allowed.communicate(timeout=6)
            self.assertEqual(allowed.returncode, 2, error)
            self.assertEqual(json.loads(out)["execution"]["status"], "PROCESS_COMPLETED")
