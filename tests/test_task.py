import argparse
import io
import json
import os
import re
import shlex
import signal
import subprocess
import sys
import tempfile
import time
import unittest

from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from core.platform_support import WINDOWS, decode_windows_handoff

ROOT = Path(__file__).resolve().parents[1]


def parse_host_command(command):
    if WINDOWS:
        match = re.search(r"--windows-handoff '([^']+)'$", command)
        if match:
            return [sys.executable, str(ROOT / "aiauto_local.py"), *decode_windows_handoff(match[1])]
    return shlex.split(command)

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
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        interrupt = signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT
        expected_code = 128 + (signal.SIGBREAK if WINDOWS else signal.SIGINT)
        with subprocess.Popen([
            sys.executable, "-m", "aiauto_check",
            *map(str, self.collector_args(receipt, attempt_id)),
            "--", *self.command,
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kwargs) as check:
            deadline = time.monotonic() + 5
            while not self.ready.exists() and check.poll() is None and time.monotonic() < deadline:
                time.sleep(0.02)
            if check.poll() is None:
                check.send_signal(interrupt)
            _, stderr = check.communicate(timeout=10)
            self.assertTrue(self.ready.exists(), stderr)
            self.assertEqual(check.returncode, expected_code, stderr)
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
        registered = self.update(1, "--history", events)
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
        self.assertEqual(accepted["history"], registered["history"])
        self.assertNotIn(str(events), json.dumps(accepted))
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

    def prepare(self, *, critical=False, failing_check=False, upgrade=True):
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
        if upgrade:
            self.upgrade()
        return revision

    def upgrade(self, *, stores=None, project=None, confirm=True, code=0):
        args = ["task", "--project", str(project or self.project), "upgrade"]
        if confirm:
            args.append("--confirm-inventory")
        for store in stores if stores is not None else (self.store,):
            args.extend(("--include-store", str(store)))
        observed, result, calls = self.controller(args)
        self.assertEqual((observed, calls), (code, 0), result)
        return result

    def execute(self, *args, launch=None, action="execute"):
        return self.controller(self.task_args(action, *args), launch=launch)

    def controller(self, argv, *, launch=None):
        import aiauto
        from adapters.codex import execution, task_execution

        if launch is None:
            launch = AssertionError("Unexpected native execution")
        output = io.BytesIO()
        with (patch.object(sys, "argv", ["aiauto", *argv]),
              patch.object(task_execution.task, "default_store", return_value=self.base / "default-tasks"),
              patch.object(task_execution, "coordination_root", return_value=self.base / "coordination"),
              patch.object(execution, "execute", side_effect=launch) as adapter,
              patch("sys.stdout") as stdout):
            stdout.buffer = output
            code = aiauto.main()
        return code, json.loads(output.getvalue()), adapter.call_count

    def host_argv(self, argv):
        # The real bridge runs in a separate process with disposable coordination.
        bootstrap = (
            "from pathlib import Path; import runpy,sys;"
            "from adapters.codex import task_execution;"
            "root=Path(sys.argv.pop(1)); task_execution.coordination_root=lambda:root;"
            "sys.argv=sys.argv[1:]; runpy.run_path(sys.argv[0],run_name='__main__')"
        )
        return [sys.executable, "-B", "-c", bootstrap, str(self.base / "coordination"), *argv[1:]]

    def host(self, handoff):
        return subprocess.run(self.host_argv(parse_host_command(handoff["command"])), capture_output=True)

    def recover_host(self, *args, code=0):
        observed, result, calls = self.controller(self.task_args("status", "--show-handoff", *args))
        self.assertEqual((observed, calls), (code, 0), result)
        return result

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

    def advance(self, *args, code=0):
        observed, result, calls = self.execute(*args, action="advance")
        self.assertEqual(observed, code, result)
        self.assertEqual(calls, 0)
        return result

    def test_final_remediation_unmigrated_checkout_blocks_other_store(self):
        self.prepare(upgrade=False)
        self.alternate_store("other", upgrade=False)
        record, = self.store.rglob("*.json")
        state = json.loads(record.read_bytes())
        state["interactive_attempts"] = [{"id": "legacy-attempt", "status": "STARTED"}]
        record.write_text(json.dumps(state))
        home = self.base / "dedicated"
        (home / ".codex").mkdir(parents=True)
        with patch.object(self, "store", self.base / "other"):
            for action in ("execute", "advance"):
                code, blocked, calls = self.execute("--allow-inference", "--native-home", home,
                                                    launch=self.fake, action=action)
                self.assertEqual((code, calls), (2, 0))
                self.assertIn("upgrade", blocked["reason"])
        blocked = self.upgrade(stores=(self.store, self.base / "other"), code=2)
        self.assertIn("Inventory store 2", blocked["reason"])
        self.assertIn("legacy-attempt", blocked["reason"])

    def test_final_remediation_migration_requires_inventory_and_explicit_reconciliation(self):
        self.prepare(upgrade=False)
        default = self.base / "default-tasks"
        self.alternate_store(default, upgrade=False)
        record, = default.rglob("*.json")
        state = json.loads(record.read_bytes())
        state["interactive_attempts"] = [{"id": "legacy-attempt", "status": "STARTED"}]
        record.write_text(json.dumps(state))
        self.assertIn("confirm", self.upgrade(confirm=False, code=2)["reason"])
        self.assertIn("legacy-attempt", self.upgrade(code=2)["reason"])
        self.assertEqual(json.loads(record.read_bytes())["interactive_attempts"][-1]["status"], "STARTED")
        self.assertIn("upgrade", self.advance(code=2)["reason"])
        with patch.object(self, "store", default):
            self.advance("--reconcile", "legacy-attempt", code=2)
        self.assertEqual(self.upgrade()["outcome"], "UPGRADED")
        self.assertEqual(self.advance("--interactive", "start", code=2)["next_action"],
                         "inspect_implementation")
        self.advance("--complete", "IMPLEMENT", code=2)
        self.assertEqual(self.advance("--verify-local")["next_action"], "done")
        self.assertEqual(self.advance()["next_action"], "done")

    def test_final_remediation_interrupted_upgrade_publication_is_fail_closed(self):
        self.prepare(upgrade=False)
        with patch("core.context.memory.os.fsync", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.upgrade()
        self.assertIn("upgrade", self.advance(code=2)["reason"])
        self.upgrade()
        self.assertEqual(self.advance(code=2)["next_action"],
                         "authorize_inference_or_implement_manually")
        self.alternate_store("unlisted", upgrade=False)
        with patch.object(self, "store", self.base / "unlisted"):
            self.assertIn("inventory", self.advance(code=2)["reason"])

    def test_inventory_expansion_blocks_ready_store_until_full_reconciliation(self):
        self.prepare()
        self.alternate_store("other", upgrade=False)
        other = self.base / "other"
        record, = other.rglob("*.json")
        state = json.loads(record.read_bytes())
        state["interactive_attempts"] = [{"id": "legacy-attempt", "status": "STARTED"}]
        record.write_text(json.dumps(state))
        inventory = (self.store, other)

        self.assertIn("legacy-attempt", self.upgrade(stores=inventory, code=2)["reason"])
        home = self.base / "dedicated"
        (home / ".codex").mkdir(parents=True)
        for action in ("advance", "execute"):
            code, denied, calls = self.execute("--allow-inference", "--native-home", home,
                                               action=action, launch=self.fake)
            self.assertEqual((code, calls), (2, 0))
            self.assertIn("pending", denied["reason"])
        self.assertIn("pending", self.advance("--interactive", "start", code=2)["reason"])
        self.assertIn("complete pending inventory", self.upgrade(code=2)["reason"])
        self.assertIn("pending", self.advance(code=2)["reason"])
        with patch.object(self, "store", other):
            self.advance("--reconcile", "legacy-attempt", code=2)
            self.assertIn("pending", self.advance("--interactive", "start", code=2)["reason"])

        self.assertEqual(self.upgrade(stores=inventory)["outcome"], "UPGRADED")
        code, result, calls = self.launch()
        self.assertEqual((code, calls), (2, 1))
        self.assertEqual(result["execution"]["status"], "PROCESS_COMPLETED")

    def test_inventory_expansion_scan_failure_preserves_pending(self):
        from adapters.codex import task_execution

        self.prepare()
        inventory = (self.store, self.base / "other")
        self.assertIn("no task namespace", self.upgrade(stores=inventory, code=2)["reason"])
        self.assertIn("pending", self.advance(code=2)["reason"])
        self.alternate_store("other", upgrade=False)
        with patch.object(task_execution, "check_legacy_attempts", side_effect=ValueError("invalid fixture")):
            self.assertIn("invalid fixture", self.upgrade(stores=inventory, code=2)["reason"])
        self.assertIn("pending", self.advance(code=2)["reason"])
        self.assertIn("complete pending inventory", self.upgrade(code=2)["reason"])
        self.assertEqual(self.upgrade(stores=inventory)["outcome"], "UPGRADED")

    def test_inventory_expansion_interruption_at_publication_boundaries(self):
        from adapters.codex import task_execution

        self.prepare()
        self.alternate_store("other", upgrade=False)
        inventory = (self.store, self.base / "other")
        save = task_execution.memory.save_record
        for boundary, after, remains_pending in ((1, False, False), (1, True, True),
                                                  (2, False, True), (2, True, False)):
            with self.subTest(boundary=boundary, after=after):
                # Restore the supported initial state for each boundary exercise.
                self.upgrade()
                publications = 0

                def interrupt_publication(*args):
                    nonlocal publications
                    publications += 1
                    if publications == boundary and not after:
                        raise KeyboardInterrupt
                    save(*args)
                    if publications == boundary:
                        raise KeyboardInterrupt

                with patch.object(task_execution.memory, "save_record", side_effect=interrupt_publication):
                    with self.assertRaises(KeyboardInterrupt):
                        self.upgrade(stores=inventory)
                result = self.advance(code=2)
                if remains_pending:
                    self.assertIn("pending", result["reason"])
                    self.upgrade(stores=inventory)
                else:
                    self.assertEqual(result["next_action"], "authorize_inference_or_implement_manually")

    def test_final_remediation_projects_arbitrary_history_paths(self):
        revision = self.prepare()
        identifier = "00000000-0000-4000-8000-000000000099"
        history = self.base / ("arbitrary_" + identifier + ".data")
        raw = b'{"fixture":"private transcript"}\n'
        history.write_bytes(raw)
        outputs = [self.update(revision, "--history", history)]
        outputs.extend(self.task(action) for action in ("status", "resume", "economics"))
        outputs.extend(self.execute(action=action)[1] for action in ("advance", "execute"))
        ref, = outputs[0]["history"]
        for output in outputs:
            self.assertEqual(output["history"], [ref])
            self.assertNotIn(identifier, json.dumps(output))
            self.assertNotIn("private transcript", json.dumps(output))
        missing = history.with_suffix(".missing")
        blocked = self.update(revision + 1, "--history", missing, code=2)
        self.assertNotIn(identifier, json.dumps(blocked))
        final = self.task("finalize", "--expect-revision", revision + 1, code=2)
        self.assertEqual(final["history"], [ref])
        self.assertNotIn(identifier, json.dumps(final))
        self.assertEqual(history.read_bytes(), raw)
        record, = self.store.rglob("*.json")
        self.assertEqual(json.loads(record.read_bytes())["history"], [str(history)])

    def test_remediation_checkout_owns_interactive_across_stores(self):
        self.prepare()
        self.alternate_store("other")
        self.advance("--interactive", "start", code=2)
        attempt = self.task("status")["interactive_attempts"][-1]["id"]
        unrelated = self.advance("--reconcile", "wrong-attempt", code=2)
        self.assertIn("exact interactive attempt", unrelated["reason"])
        other = self.base / "other"
        with patch.object(self, "store", other):
            for options in (("--interactive", "start"), ("--allow-inference",),
                            ("--interactive", "failed"), ("--reconcile", attempt)):
                denied = self.advance(*options, code=2)
                self.assertIn("another task store", denied["reason"])
        self.update(self.task("status")["revision"], "--complete", "IMPLEMENT", code=2)
        self.advance("--complete", "IMPLEMENT", code=2)
        with patch.object(self, "store", other):
            self.assertEqual(self.advance("--interactive", "start", code=2)["next_action"],
                             "inspect_implementation")

    def test_remediation_interactive_publication_interruption(self):
        from adapters.codex import task_execution

        self.prepare()
        save = task_execution.memory.save_record
        def fail_task_publication(store, state, *args):
            if state.get("interactive_attempts"):
                raise OSError("fixture stopped task publication")
            return save(store, state, *args)

        with patch.object(task_execution.memory, "save_record", side_effect=fail_task_publication):
            self.assertIn("fixture", self.advance("--interactive", "start", code=2)["reason"])
        self.assertFalse(self.task("status").get("interactive_attempts"))
        marker, = (self.base / "coordination").rglob("execution.json")
        attempt = json.loads(marker.read_bytes())["pending"]["id"]
        self.assertEqual(self.advance("--reconcile", attempt, code=2)["next_action"],
                         "authorize_inference_or_implement_manually")
        self.assertEqual(self.task("economics")["implementation_attempts"][0]["status"], "INTERRUPTED")
        self.advance("--interactive", "start", code=2)

    def test_remediation_daily_phases_require_evidence(self):
        self.prepare(critical=True)
        self.advance("--complete", "IMPLEMENT", code=2)
        before = self.task("status")
        self.assertIn("evidence", self.advance("--complete", "VERIFY", code=2)["reason"])
        self.assertEqual(self.task("status")["revision"], before["revision"])
        self.advance("--verify-local", code=2)
        before = self.task("status")
        self.assertIn("evidence", self.advance("--complete", "REVIEW", code=2)["reason"])
        self.assertEqual(self.task("status")["completed"], before["completed"])
        self.assertEqual(self.task("status")["revision"], before["revision"])

    def test_remediation_ordinary_verify_requires_evidence(self):
        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        before = self.task("status")
        self.assertIn("evidence", self.advance("--complete", "VERIFY", code=2)["reason"])
        self.assertEqual(self.task("status")["revision"], before["revision"])
        self.assertEqual(self.advance("--verify-local")["next_action"], "done")

    def test_remediation_retry_archives_prior_bridge_failure(self):
        self.prepare(failing_check=True)
        self.advance("--complete", "IMPLEMENT", code=2)
        first = self.advance("--register-check", "tests", code=2)["verification"]
        self.assertEqual(self.host(first).returncode, 1)
        self.advance("--register-check", "tests", code=2)
        Path(first["receipt"]).unlink()
        old, latest = self.task("economics")["verification_attempts"]
        self.assertEqual((old["status"], old["exit_code"]), ("FAIL", 7))
        self.assertIsNone(old["current_evidence"])
        self.assertEqual(latest["current_evidence"], "missing_receipt")

    def test_remediation_revalidates_recovery_lineage(self):
        self.prepare()
        recovery = self.base / "recovery.json"
        recovery.write_text(json.dumps(json.loads(self.contract.read_bytes()) | {"task_id": "recovery"}))
        prefix = ("task", "--project", self.project, "--store", self.store, "--id", "recovery")
        self.cli(*prefix, "start", "--contract", recovery, "--implementer-id", "worker",
                 "--recovery-of", "task-1")
        parent = next(path for path in self.store.rglob("*.json")
                      if json.loads(path.read_bytes()).get("task_id") == "task-1")
        record = json.loads(parent.read_bytes())
        for corrupt in ({"recovery_of": "recovery"}, {"recovery_of": "other"},
                        {"project": "/different/project"}, {"root_identity": [0, 0]}):
            parent.write_text(json.dumps(record | corrupt))
            self.cli(*prefix, "economics", code=2)
        parent.unlink()
        self.cli(*prefix, "status", code=2)

    def remediation_rollout(self):
        from test_telemetry import SAMPLE, response, snapshot

        home = self.base / "dedicated"
        sessions = home / ".codex" / "sessions"
        sessions.mkdir(parents=True)
        thread = "00000000-0000-4000-8000-000000000011"
        session = "00000000-0000-4000-8000-000000000012"
        rollout = sessions / f"rollout-2026-01-01T00-00-00-{thread}.jsonl"
        header = json.dumps({"type": "session_meta", "payload": {
            "id": thread, "session_id": session, "cwd": str(self.project),
        }})

        def write(extra=False):
            rows = [header, response(session=session, thread=thread)]
            if extra:
                rows.append(response(response_id="extra", session=session, thread=thread))
            rows.append(snapshot(SAMPLE + SAMPLE if extra else SAMPLE))
            rollout.write_text("\n".join(rows) + "\n")

        def fake(*args, interrupted=False, **kwargs):
            result = self.fake(*args, **kwargs)
            events = [{"type": "thread.started", "thread_id": thread}]
            if not interrupted:
                events.append({"type": "turn.completed"})
            result.events_path.write_text("\n".join(map(json.dumps, events)) + "\n")
            if interrupted:
                with result.events_path.open("a") as stream:
                    stream.write('{"type":')
                raise KeyboardInterrupt
            return result

        return home, rollout, thread, session, write, fake

    def test_remediation_provisional_interrupted_telemetry_refreshes(self):
        self.prepare()
        home, _, _, _, write, fake = self.remediation_rollout()
        write()
        _, result, _ = self.execute("--allow-inference", "--native-home", home,
                                    launch=lambda *a, **k: fake(*a, interrupted=True, **k))
        attempt = result["execution"]["id"]
        self.assertEqual(result["execution"]["status"], "INTERRUPTED")
        self.assertEqual(result["execution"]["usage"]["status"], "incomplete")
        self.assertTrue(result["execution"]["usage"]["provisional"])
        write(extra=True)
        self.advance(code=2)
        refreshed = self.task("economics")["implementation_attempts"][0]
        self.assertEqual(refreshed["tokens"]["total_tokens"], 2200)
        self.assertTrue(refreshed["provisional"])
        self.assertEqual(refreshed["status"], "INTERRUPTED")
        self.advance("--reconcile", attempt, code=2)
        reconciled = self.task("economics")["implementation_attempts"][0]
        self.assertEqual(reconciled["original_status"], "INTERRUPTED")
        self.assertEqual(reconciled["usage_status"], "incomplete")

    def test_remediation_rollout_attribution_and_cli_privacy(self):
        self.prepare()
        home, rollout, thread, session, write, fake = self.remediation_rollout()
        write()
        _, first, _ = self.execute("--allow-inference", "--native-home", home, launch=fake)
        attempt = first["execution"]["id"]
        self.assertEqual(first["execution"]["usage"]["status"], "measured")
        economics = self.task("economics", "--compact")
        self.assertEqual(economics["native_usage"]["usage_status"], "measured")
        self.assertEqual(economics["native_usage"]["tokens"]["total_tokens"], 1100)
        self.assertIsNone(economics["interactive_usage"])
        copied = self.base / "copied-observation.jsonl"
        copied.write_bytes(rollout.read_bytes())
        for path in (rollout, copied):
            code, duplicate, _ = self.execute("--usage", attempt, path)
            self.assertEqual(code, 0)
            self.assertEqual(duplicate["revision"], first["revision"])
        for output in (first, self.task("status"), self.task("economics"), self.advance(code=2)):
            for private_value in (thread, session, str(rollout)):
                self.assertNotIn(private_value, json.dumps(output))

        copied.write_bytes(rollout.read_bytes().replace(thread.encode(), b"foreign"))
        code, invalid, _ = self.execute("--usage", attempt, copied)
        self.assertEqual(code, 2)
        self.assertIn("recorded native exec identity", invalid["reason"])
        self.assertNotIn(str(copied), json.dumps(invalid))

        self.alternate_store("other")
        with patch.object(self, "store", self.base / "other"):
            _, second, calls = self.execute("--allow-inference", "--native-home", home, launch=fake)
            self.assertEqual(calls, 1)
            self.assertEqual(second["execution"]["usage"]["discovery"], "attribution-conflict")
            record = self.task("economics")["implementation_attempts"][0]
            self.assertIsNone(record["tokens"])
            code, conflict, _ = self.execute("--usage", second["execution"]["id"], rollout)
            self.assertEqual(code, 2)
            self.assertIn("already attributed", conflict["reason"])
            self.assertNotIn(str(rollout), json.dumps(conflict))

        recovery = self.base / "attribution-recovery.json"
        recovery.write_text(json.dumps(json.loads(self.contract.read_bytes()) | {"task_id": "recovery"}))
        prefix = ("task", "--project", self.project, "--store", self.store, "--id", "recovery")
        self.cli(*prefix, "start", "--contract", recovery, "--implementer-id", "worker",
                 "--recovery-of", "task-1")
        with patch.object(self, "task_args", side_effect=lambda *args: list(map(str, (*prefix, *args)))):
            self.advance("--complete", "INSPECT", code=2)
            _, linked, calls = self.execute("--allow-inference", "--native-home", home, launch=fake)
        self.assertEqual(calls, 1)
        self.assertEqual(linked["execution"]["usage"]["discovery"], "attribution-conflict")

    def test_remediation_legacy_native_import_is_unverified(self):
        from test_telemetry import response, snapshot

        self.prepare()
        _, result, _ = self.launch()
        attempt = result["execution"]["id"]
        record, = self.store.rglob("*.json")
        state = json.loads(record.read_bytes())
        del state["execution"]["codex_home"]
        record.write_text(json.dumps(state))
        rollout = self.base / "external-observation.jsonl"
        rollout.write_text(response() + "\n" + snapshot() + "\n")
        code, imported, _ = self.execute("--usage", attempt, rollout)
        self.assertEqual(code, 0)
        self.assertEqual(imported["execution"]["usage"]["status"], "unverified")
        observed = self.task("economics")["implementation_attempts"][0]
        self.assertIsNone(observed["tokens"])
        self.assertEqual(observed["unverified_tokens"]["total_tokens"], 1100)
        self.assertNotIn(str(rollout), json.dumps(self.task("status")))

    def test_approved_timeout_host_retry_and_binding(self):
        import shlex

        command = [sys.executable, "-c", "import time; time.sleep(0.35)",
                   "exact argv: é '$x'\nnext"]
        data = json.loads(self.contract.read_bytes())
        data["checks"]["tests"] = command
        self.contract.write_text(json.dumps(data))
        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)

        def register(timeout):
            handoff = self.advance("--register-check", "tests", "--timeout", timeout,
                                   code=2)["verification"]
            argv = parse_host_command(handoff["command"])
            self.assertEqual(argv[argv.index("--") + 1:], command)
            self.assertEqual(float(argv[argv.index("--timeout") + 1]), timeout)
            self.assertEqual(handoff["timeout_seconds"], timeout)
            return handoff, argv

        short, argv = register(0.1)
        altered = argv.copy()
        altered[altered.index("--timeout") + 1] = "3"
        self.assertNotEqual(subprocess.run(self.host_argv(altered), capture_output=True).returncode, 0)
        self.assertFalse(Path(short["receipt"]).exists())
        self.assertFalse(Path(short["log"]).exists())
        self.assertEqual(subprocess.run(self.host_argv(argv), capture_output=True).returncode, 1)
        self.assertEqual(self.task("status")["checks"]["tests"], "check_timed_out")
        self.assertEqual(self.task("economics")["verification_attempts"][0]["status"], "TIMEOUT")

        long, argv = register(3)
        self.assertNotEqual(short["attempt_id"], long["attempt_id"])
        self.assertEqual(subprocess.run(self.host_argv(argv), capture_output=True).returncode, 0)
        path = Path(long["receipt"])
        original = path.read_bytes()
        evidence = ("evidence", "--project", self.project, "--receipt", path)
        self.assertEqual(json.loads(self.cli(*evidence, "--contract", self.contract))["status"], "VALID")
        wrong_contract = self.base / "wrong-contract.json"
        wrong_contract.write_text(json.dumps(data | {"task_id": "wrong-task"}))
        self.assertEqual(json.loads(self.cli(*evidence, "--contract", wrong_contract, code=1))["reason"],
                         "wrong_contract")
        modified = json.loads(original)
        del modified["timeout_seconds"]
        modified["attempt_id"] = modified["attempt_id"].removeprefix("workspace.")
        path.write_text(json.dumps(modified))
        self.assertEqual(json.loads(self.cli(*evidence, code=1)),
                         {"status": "REJECTED", "reason": "attempt_contract_required"})
        self.assertEqual(json.loads(self.cli(*evidence, "--contract", self.contract, code=1))["reason"],
                         "invalid_attempt_binding")
        self.assertEqual(self.task("status")["checks"]["tests"], "wrong_attempt")

        path.write_bytes(original)
        self.assertEqual(json.loads(self.cli(*evidence, code=1)),
                         {"status": "REJECTED", "reason": "attempt_contract_required"})

        for value in (10**400, True, 0, -1, "invalid", float("nan"), float("inf"), None):
            with self.subTest(receipt_timeout=value):
                path.write_text(json.dumps(json.loads(original) | {"timeout_seconds": value}))
                self.assertEqual(self.task("status")["checks"]["tests"], "malformed_receipt")
        missing = json.loads(original)
        del missing["timeout_seconds"]
        path.write_text(json.dumps(missing))
        self.assertEqual(self.task("status")["checks"]["tests"], "malformed_receipt")
        path.write_text(json.dumps(json.loads(original) | {"timeout_seconds": 4}))
        self.assertEqual(self.task("status")["checks"]["tests"], "invalid_attempt_binding")
        path.write_bytes(original)
        self.assertEqual(self.advance()["outcome"], "ACCEPTED")

    def test_local_timeout_and_invalid_budget_leave_attempt_history_intact(self):
        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        before = self.task("status")
        for value in ("0", "-1", "nan", "inf", "1e999", "invalid", str(10**400)):
            with self.subTest(value=value):
                self.cli(*self.task_args("advance", "--verify-local", "--timeout", value), code=2)
                self.cli(*self.task_args("advance", "--register-check", "tests", "--timeout", value), code=2)
        self.cli(*self.task_args("advance", "--timeout", "3"), code=2)
        self.assertEqual(self.task("status"), before)
        self.assertEqual(self.advance("--verify-local", "--timeout", 3)["outcome"], "ACCEPTED")
        attempt, = self.task("economics")["verification_attempts"]
        self.assertEqual(attempt["timeout_seconds"], 3)
        self.assertEqual(attempt["current_evidence"], "PASS")

    def test_malformed_timeout_metadata_fails_closed(self):
        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        handoff = self.advance("--register-check", "tests", code=2)["verification"]
        path, = self.store.rglob("*.json")
        original = path.read_bytes()
        for value in (10**400, True, 0, -1, "invalid", float("nan"), float("inf"), None):
            with self.subTest(value=value):
                row = json.loads(original)
                row["attempts"][0]["timeout_seconds"] = value
                path.write_text(json.dumps(row))
                self.assertEqual(self.task("status", code=2)["outcome"], "BLOCKED")
                self.assertFalse(Path(handoff["log"]).exists())
        row = json.loads(original)
        row["attempts"][0].pop("timeout_seconds", None)
        path.write_text(json.dumps(row))
        self.assertEqual(self.task("status", code=2)["outcome"], "BLOCKED")
        path.write_bytes(original)

    def test_legacy_unbound_timeout_record_and_receipt_still_work(self):
        from core.quality.contract import load_contract
        from core.quality.fingerprint import workspace_snapshot
        from core.quality.receipt import attempt_identity

        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        handoff = self.advance("--register-check", "tests", code=2)["verification"]
        path, = self.store.rglob("*.json")
        row = json.loads(path.read_bytes())
        current = workspace_snapshot(self.project)
        contract = load_contract(self.contract, current)
        legacy = attempt_identity("0" * 32, current, contract, "tests")
        row["attempts"][0]["attempt_id"] = legacy
        del row["attempts"][0]["timeout_seconds"]
        del row["attempts"][0]["registration_state"]
        legacy_receipt = self.base / "legacy-receipt.json"
        row["attempts"][0]["receipt"] = str(legacy_receipt)
        path.write_text(json.dumps(row))
        self.cli(*TaskTests.collector_args(self, legacy_receipt, legacy),
                 "--timeout", "3", "--", *self.command, module="aiauto_check")
        receipt = json.loads(legacy_receipt.read_bytes())
        self.assertNotIn("timeout_seconds", receipt)
        evidence = ("evidence", "--project", self.project, "--receipt", legacy_receipt)
        self.assertEqual(json.loads(self.cli(*evidence, "--contract", self.contract))["status"], "VALID")
        self.assertEqual(json.loads(self.cli(*evidence, code=1)),
                         {"status": "REJECTED", "reason": "attempt_contract_required"})
        self.assertEqual(self.advance()["outcome"], "ACCEPTED")

    def test_universal_work_skill_only_recommends_an_approved_budget(self):
        skill = (Path(__file__).resolve().parents[1] / "core/skills/aiauto-work/SKILL.md").read_text()
        self.assertIn("`--check-budget CHECK SECONDS` for each already approved check budget", skill)
        for project_detail in ("FullBuy", "Gradle", "900"):
            self.assertNotIn(project_detail, skill)

    def test_local_verification_honors_short_timeout(self):
        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        self.pause.touch()
        result = self.advance("--verify-local", "--timeout", 0.25, code=2)
        self.assertEqual(result["checks"]["tests"], "check_timed_out")
        attempt, = self.task("economics")["verification_attempts"]
        self.assertEqual((attempt["timeout_seconds"], attempt["status"]), (0.25, "TIMEOUT"))

    def test_recover_authorized_host_handoff_without_duplicate_attempts(self):
        import shlex

        data = json.loads(self.contract.read_bytes())
        data["checks"]["other"] = [sys.executable, "-c", "print('second check')"]
        self.contract.write_text(json.dumps(data))
        self.prepare()
        self.advance("--interactive", "start", code=2)
        self.advance("--complete", "IMPLEMENT", code=2)
        original = self.task("status")
        # No registration occurred when the host action could not start.
        self.assertEqual(self.recover_host("tests", code=2)["outcome"], "BLOCKED")
        self.assertEqual(self.task("status"), original)

        for check, seconds in (("tests", 7), ("other", 11)):
            first = self.advance("--register-check", check, "--timeout", seconds, code=2)["verification"]
            registered = self.task("status")
            # A denied execution or lost response leaves the same registration available.
            recovered = self.recover_host(check)["verification"]
            self.assertEqual(recovered, first)
            self.assertEqual(self.task("status"), registered)
            argv = parse_host_command(recovered["command"])
            self.assertEqual(argv[argv.index("--") + 1:], data["checks"][check])
            self.assertEqual(float(argv[argv.index("--timeout") + 1]), seconds)
            result = subprocess.run(self.host_argv(argv), capture_output=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            # If the tool response is lost after publication, use the existing receipt.
            self.assertEqual(self.recover_host(check, code=2)["outcome"], "BLOCKED")
            self.assertEqual(self.task("status")["checks"][check], "PASS")

        self.assertEqual(self.advance()["outcome"], "ACCEPTED")
        last = self.task("status")
        self.assertEqual(len(last["attempts"]), 2)
        self.assertEqual(self.advance()["outcome"], "ACCEPTED")
        self.assertEqual(self.task("status")["attempts"], last["attempts"])

    def test_recover_authorized_host_handoff_preserves_interrupted_verification(self):
        import shlex

        self.prepare()
        self.alternate_store("other")
        self.advance("--complete", "IMPLEMENT", code=2)
        handoff = self.advance("--register-check", "tests", code=2)["verification"]
        self.pause.touch()
        kwargs = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if WINDOWS else {}
        interrupt = signal.CTRL_BREAK_EVENT if WINDOWS else signal.SIGINT
        expected_code = 128 + (signal.SIGBREAK if WINDOWS else signal.SIGINT)
        with subprocess.Popen(self.host_argv(parse_host_command(handoff["command"])), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, **kwargs) as process:
            try:
                deadline = time.monotonic() + 5
                while not self.ready.exists() and process.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                if process.poll() is not None:
                    self.fail(process.communicate()[1].decode())
                self.assertTrue(self.ready.exists())
                duplicate = self.host(handoff)
                self.assertEqual(duplicate.returncode, 2, duplicate.stderr)
                with patch.object(self, "store", self.base / "other"):
                    denied = self.advance("--interactive", "start", code=2)
                reason = denied["reason"].lower()
                self.assertTrue("temporarily unavailable" in reason or "already locked" in reason, reason)
                process.send_signal(interrupt)
                process.communicate(timeout=10)
                self.assertEqual(process.returncode, expected_code)
            finally:
                if process.poll() is None:
                    process.send_signal(interrupt)
                    process.communicate(timeout=10)
        before = self.task("status")
        self.assertTrue(Path(handoff["log"]).exists())
        self.assertFalse(Path(handoff["receipt"]).exists())
        self.assertNotEqual(before["checks"]["tests"], "PASS")
        self.assertEqual(self.recover_host("tests", code=2)["outcome"], "BLOCKED")
        self.assertEqual(self.task("status"), before)

    def test_host_handoff_rejects_workspace_drift_and_supersession(self):
        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        original = self.source.read_bytes()
        first = self.advance("--register-check", "tests", code=2)["verification"]
        self.assertEqual(self.recover_host("tests")["verification"], first)
        self.source.write_text("changed after recovery")
        self.assertIn("Workspace differs", self.recover_host("tests", code=2)["reason"])
        rejected = self.host(first)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn(b"Workspace differs", rejected.stderr)
        self.assertFalse(Path(first["log"]).exists())
        self.source.write_bytes(original)
        second = self.advance("--register-check", "tests", code=2)["verification"]
        self.assertNotEqual(first["attempt_id"], second["attempt_id"])
        self.assertEqual(self.host(first).returncode, 2)
        self.assertFalse(Path(first["log"]).exists())
        import shlex
        altered = parse_host_command(second["command"])
        altered.append("unapproved argument")
        rejected = subprocess.run(self.host_argv(altered), capture_output=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertFalse(Path(second["log"]).exists())
        self.assertEqual(self.host(second).returncode, 0)

    def test_host_handoff_rejects_other_store_reservation_before_recovery_and_execution(self):
        self.prepare()
        self.alternate_store("other")
        self.advance("--complete", "IMPLEMENT", code=2)
        first = self.advance("--register-check", "tests", code=2)["verification"]
        recovered = self.recover_host("tests")["verification"]
        with patch.object(self, "store", self.base / "other"):
            competing = self.advance("--interactive", "start", code=2)["interactive_attempt"]
        self.assertIn("reconciliation", self.recover_host("tests", code=2)["reason"])
        rejected = self.host(recovered)
        self.assertEqual(rejected.returncode, 2)
        self.assertIn(b"reconciliation", rejected.stderr)
        self.assertFalse(Path(first["log"]).exists())
        with patch.object(self, "store", self.base / "other"):
            self.advance("--reconcile", competing, code=2)
        self.assertEqual(self.host(recovered).returncode, 0)

    def test_legacy_a93_host_retry_requires_explicit_state_confirmation(self):
        from core.quality.contract import load_contract
        from core.quality.fingerprint import workspace_snapshot
        from core.quality.receipt import attempt_identity

        self.prepare()
        self.advance("--complete", "IMPLEMENT", code=2)
        handoff = self.advance("--register-check", "tests", "--timeout", 180, code=2)["verification"]
        path, = self.store.rglob("*.json")
        state = json.loads(path.read_bytes())
        current = workspace_snapshot(self.project)
        contract = load_contract(self.contract, current)
        legacy = attempt_identity("0" * 32, current, contract, "tests", 180)
        state["attempts"][0]["attempt_id"] = legacy
        del state["attempts"][0]["registration_state"]
        path.write_text(json.dumps(state))
        registered = path.read_bytes()
        self.assertIn("lacks workspace binding", self.recover_host("tests", code=2)["reason"])
        recovered = self.recover_host("tests", "--confirm-legacy-state",
                              current.state_id)["verification"]
        self.assertEqual((recovered["attempt_id"], recovered["timeout_seconds"]), (legacy, 180))
        self.assertIsNone(recovered["registration_state"])
        self.assertEqual(recovered["log"], handoff["log"])
        self.assertEqual(path.read_bytes(), registered)
        self.assertEqual(self.host(recovered).returncode, 0)
        self.assertEqual(self.advance()["outcome"], "ACCEPTED")

    def test_daily_integration_smoke(self):
        quoted_contract = self.base / "approved 'contract' $(fixture).json"
        self.contract.rename(quoted_contract)
        self.contract = quoted_contract
        self.upgrade(stores=())
        # Point the subprocess fixtures at the enrolled default-store namespace.
        self.store = self.base / "default-tasks"
        self.start()
        self.advance("--complete", "INSPECT", code=2)

        memory = ("memory", "--project", self.project, "--store", self.memory_store)
        candidate = json.loads(self.cli(*memory, "candidate", "api", "--scope", ".",
                                       "--source", "api.txt", "--category", "invariant",
                                       "--statement", "Stable API"))
        self.cli(*memory, "approve", "api", "--approved-by", "developer",
                 "--expect", candidate["candidate_sha256"])
        context = self.task("context", "--record", "--memory-store", self.memory_store,
                            "--scope", ".", "--term", "API", "--budget", 512)
        self.assertEqual([record["id"] for record in context["records"]], ["api"])

        self.advance("--interactive", "start", code=2)
        self.source.write_text("Implemented in the current session")
        self.assertEqual(self.advance("--complete", "IMPLEMENT", code=2)["next_action"],
                         "verify_locally")
        handoff = self.advance("--register-check", "tests", code=2)["verification"]
        self.assertEqual(handoff["timeout_seconds"], 120)
        import shlex
        argv = parse_host_command(handoff["command"])
        index = argv.index("--timeout") + 1
        self.assertEqual(float(argv[index]), 120)
        self.assertEqual(self.task("status")["attempts"][0]["timeout_seconds"], 120)
        argv[index] = "1"
        rejected = subprocess.run(self.host_argv(argv), capture_output=True)
        self.assertEqual(rejected.returncode, 2)
        self.assertFalse(Path(handoff["log"]).exists())
        self.assertFalse(Path(handoff["receipt"]).exists())
        local_cmd = (self.host_argv(parse_host_command(handoff["command"])) if WINDOWS
                     else ["/bin/sh", "-ec", shlex.join(self.host_argv(shlex.split(handoff["command"])))])
        local = subprocess.run(local_cmd, capture_output=True, text=True)
        self.assertEqual(local.returncode, 0, local.stderr)
        self.assertEqual(self.advance()["next_action"], "done")
        state = self.task("status")
        self.assertNotIn("execution", state)
        self.assertEqual(len(state["attempts"]), 1)

        economics = self.task("economics", "--compact")
        self.assertEqual((economics["outcome"], economics["last_recorded_outcome"]),
                         ("ACCEPTED", "ACCEPTED"))
        self.assertEqual(economics["interactive_usage"], "unknown")
        self.assertIsNone(economics["native_usage"])
        self.assertEqual(economics["implementation_attempts"], {"interactive": {"INSPECTED": 1}})
        self.assertEqual(economics["verification_attempts"], {"PASS": 1})
        self.assertEqual(economics["memory_records_returned"], 1)
        self.assertGreater(economics["operator_checkpoints"], 0)

    def test_daily_workflow_smoke(self):
        self.start()
        self.upgrade()
        self.assertEqual(self.advance("--complete", "INSPECT", code=2)["next_action"],
                         "authorize_inference_or_implement_manually")
        self.source.write_text("Implemented in the existing session")
        ready = self.advance("--complete", "IMPLEMENT", code=2)
        self.assertEqual(ready["next_action"], "verify_locally")
        self.assertFalse(self.task("status")["attempts"])
        final = self.advance("--verify-local")
        self.assertEqual(final["next_action"], "done")
        self.assertEqual(self.advance(), final)
        measurement = self.task("economics")
        self.assertEqual(len(measurement["implementation_attempts"]), 1)
        self.assertEqual(measurement["verification_attempts"][0]["status"], "PASS")
        self.assertIsNotNone(measurement["verification_attempts"][0]["duration_seconds"])
        self.assertIsNone(measurement["implementation_attempts"][0]["tokens"])
        self.source.write_text("Changed after acceptance")
        stale = self.advance("--verify-local", code=2)
        self.assertEqual(stale["next_action"], "resolve_verification")
        self.assertEqual(len(self.task("economics")["verification_attempts"]), 1)

    def test_daily_native_recovers_rollout_and_deduplicates_observations(self):
        from dataclasses import asdict
        from test_telemetry import SAMPLE, response, snapshot

        self.prepare()
        home = self.base / "dedicated"
        sessions = home / ".codex" / "sessions"
        sessions.mkdir(parents=True)
        thread = "00000000-0000-4000-8000-000000000001"
        session = "00000000-0000-4000-8000-000000000002"
        approved = ("--allow-inference", "--native-home", home)

        def fake(*args, **kwargs):
            result = self.fake(*args, **kwargs)
            streamed = asdict(SAMPLE)
            del streamed["total_tokens"]
            result.events_path.write_text(
                json.dumps({"type": "thread.started", "thread_id": thread}) + "\n"
                + json.dumps({"type": "turn.completed", "usage": streamed}) + "\n"
            )
            return result

        code, denied, calls = self.execute("--native-home", home, action="advance")
        self.assertEqual((code, calls), (2, 0))
        self.assertEqual(denied["next_action"], "authorize_inference_or_implement_manually")
        code, launched, calls = self.execute(*approved, launch=fake, action="advance")
        self.assertEqual((code, calls), (2, 1))
        self.assertEqual(launched["native"]["usage"], "incomplete")
        self.assertIsNone(self.task("economics")["implementation_attempts"][0]["tokens"]["total_tokens"])

        row = response(session=session, thread=thread)
        rollout = sessions / f"rollout-2026-01-01T00-00-00-{thread}.jsonl"
        header = json.dumps({"type": "session_meta", "payload": {
            "id": thread, "session_id": session, "cwd": str(self.project),
            "base_instructions": "private fixture content",
        }})
        model = json.dumps({"type": "turn_context", "payload": {"model": "fixture-model", "effort": "low"}})
        rollout.write_text("\n".join((header, model, row, row, snapshot(), snapshot())) + "\n")
        duplicate = sessions / f"rollout-2026-01-02T00-00-00-{thread}.jsonl"
        duplicate.write_bytes(rollout.read_bytes())
        _, ambiguous, _ = self.execute(action="advance")
        self.assertEqual(ambiguous["native"]["usage"], "incomplete")
        measurement = self.task("economics")["implementation_attempts"][0]
        self.assertIsNone(measurement["tokens"])
        self.assertIsNone(measurement["observed_model"])

        duplicate.unlink()
        complete = rollout.read_bytes()
        rollout.write_text("\n".join((header, model, snapshot())) + "\n")
        partial = self.advance(code=2)
        self.assertEqual(self.task("economics")["implementation_attempts"][0]["tokens"], asdict(SAMPLE))
        rollout.unlink()
        self.assertEqual(self.advance(code=2), partial)
        rollout.write_bytes(complete)
        _, measured, calls = self.execute(action="advance")
        self.assertEqual(calls, 0)
        self.assertEqual(measured["native"]["usage"], "measured")
        self.assertEqual(self.execute(action="advance")[1], measured)
        state = self.task("status")
        self.assertEqual(state["execution"]["usage"]["report"]["duplicate_responses"], 1)
        self.assertNotIn("private fixture content", json.dumps(state))
        measurement, = self.task("economics")["implementation_attempts"]
        self.assertEqual(measurement["tokens"], asdict(SAMPLE))
        self.assertEqual(measurement["observed_model"][0]["model"], "fixture-model")
        self.assertEqual(measurement["requested_model"]["reasoning_effort"], "low")
        self.assertEqual(measurement["duration_seconds"], 0.1)
        self.assertEqual(self.task("economics")["memory_retrievals"], 1)

    def test_daily_critical_bridge_and_independent_review(self):
        self.prepare(critical=True)
        self.advance("--interactive", "start", code=2)
        self.advance("--interactive", "failed", code=2)
        self.advance("--interactive", "start", code=2)
        code, blocked, calls = self.execute("--allow-inference", action="advance")
        self.assertEqual((code, calls), (2, 0))
        self.assertIn("interactive attempt", blocked["reason"])
        self.advance("--complete", "IMPLEMENT", code=2)
        handoff = self.advance("--register-check", "tests", code=2)["verification"]
        result = self.host(handoff)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.advance(code=2)["next_action"], "obtain_independent_review")
        state = self.task("status")
        review = self.base / "review.json"
        data = {
            "schema_version": 1, "task_id": "task-1", "project": str(self.project),
            "contract_digest": state["contract_digest"], "reviewer_id": "worker",
            "status": "PASS", "reference": "review fixture", "state_id": state["assessment"]["state_id"],
        }
        review.write_text(json.dumps(data))
        self.assertEqual(self.advance("--review", review, code=2)["next_action"],
                         "obtain_independent_review")
        review.write_text(json.dumps(data | {"reviewer_id": "another-reviewer"}))
        self.assertEqual(self.advance("--review", review)["outcome"], "ACCEPTED")
        record = self.task("economics")
        self.assertEqual(record["verification_attempts"][0]["status"], "PASS")
        self.assertEqual([attempt["status"] for attempt in record["implementation_attempts"]],
                         ["FAILED", "INSPECTED"])
        Path(handoff["receipt"]).unlink()
        observed = self.task("economics")["verification_attempts"][0]
        self.assertEqual(observed["status"], "PASS")
        self.assertEqual(observed["current_evidence"], "missing_receipt")

    def test_daily_preserves_a_failed_verification_for_linked_recovery(self):
        self.prepare(failing_check=True)
        self.advance("--complete", "IMPLEMENT", "--verify-local", code=2)
        self.assertEqual(self.advance("--verify-local", code=2)["checks"]["tests"], "check_failed")
        first = self.task("economics")
        failed, = first["verification_attempts"]
        self.assertEqual((failed["status"], failed["exit_code"]), ("FAIL", 7))
        self.assertIsNotNone(failed["duration_seconds"])

        recovery = self.base / "recovery.json"
        recovery.write_text(json.dumps(json.loads(self.contract.read_bytes()) | {
            "task_id": "recovery", "checks": {"tests": [sys.executable, "-c", "pass"]},
        }))
        prefix = ("task", "--project", self.project, "--store", self.store, "--id", "recovery")
        self.cli(*prefix, "start", "--contract", recovery, "--implementer-id", "worker",
                 "--recovery-of", "task-1")
        with patch.object(self, "task_args", side_effect=lambda *args: [*map(str, (*prefix, *args))]):
            self.advance("--complete", "INSPECT", code=2)
            self.advance("--complete", "IMPLEMENT", "--verify-local")
        linked = json.loads(self.cli(*prefix, "economics"))
        self.assertEqual(linked["logical_task_id"], first["logical_task_id"])
        self.assertNotEqual(linked["contract_digest"], first["contract_digest"])
        self.assertEqual(linked["implementation_attempts"], [])
        recovered, = linked["verification_attempts"]
        self.assertNotEqual(recovered["id"], failed["id"])
        self.assertEqual(recovered["status"], "PASS")
        self.assertEqual(self.task("economics")["verification_attempts"], [failed])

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
                                               next(self.store.rglob("events.jsonl")))
        self.assertEqual((code, calls), (2, 0))
        self.assertIn("recorded native exec identity", reconciled["reason"])
        self.update(launched["revision"], "--complete", "IMPLEMENT")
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
        self.assertEqual(linked["review_usage"]["status"], "unverified")
        observed = self.task("economics")["review_usage"]
        self.assertIsNone(observed["tokens"])
        self.assertEqual(observed["unverified_tokens"]["total_tokens"], 1100)
        self.assertNotIn(str(rollout), json.dumps(linked))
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
        self.assertTrue(next(self.store.rglob("events.jsonl")).exists())
        self.assertEqual(len(stopped["history"]), 1)
        self.assertEqual(self.launch()[1]["next_action"], "reconcile_implementation")
        self.update(stopped["revision"], "--complete", "IMPLEMENT", code=2)
        _, reconciled, _ = self.execute("--reconcile", stopped["execution"]["id"])
        self.assertEqual(reconciled["execution"]["status"], "RECONCILED")
        self.assertEqual(self.launch()[2], 0)
        self.update(reconciled["revision"], "--complete", "IMPLEMENT")
        self.assertEqual(self.execute()[0], 0)

    def alternate_store(self, name, project=None, *, upgrade=True):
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
        if upgrade:
            inventory = (self.store, store) if project.resolve() == self.project else (store,)
            self.upgrade(stores=inventory, project=project)
        return prefix

    def concurrent_execution(self, prefix, name, action="execute"):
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
            *prefix, action, "--allow-inference", "--native-home", str(home),
        ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

    def test_execute_coordinates_stores_and_allows_unrelated_checkout(self):
        self.prepare()
        if WINDOWS:
            second = self.alternate_store("second", self.project)
        else:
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
                for action in ("execute", "advance"):
                    with self.concurrent_execution(second, "second", action=action) as blocked:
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
