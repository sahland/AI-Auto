import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from adapters.codex import interactive
from tests.test_telemetry import SAMPLE, response, snapshot


SESSION = "12345678-0000-0000-0000-000000000001"
ATTEMPT = "abc123"
START = "a" * 32
END = "b" * 32
START2 = "c" * 32
END2 = "d" * 32


def marker(attempt, edge):
    return json.dumps({"type": "response_item", "payload": {
        "type": "function_call_output", "call_id": edge + attempt,
        "output": 'Output:\n' + json.dumps({"telemetry_boundary": f"{attempt}:{edge}"}),
    }})


class BoundRolloutTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.project = home / "project"
        self.project.mkdir()
        self.path = home / "sessions/2026/12/13" / f"rollout-fixture-{SESSION}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.header = json.dumps({"type": "session_meta", "payload": {
            "id": SESSION, "session_id": SESSION, "cwd": str(self.project),
        }})
        self.current = SimpleNamespace(root=self.project, root_identity=[])
        self.binding = {"session": SESSION, "thread": SESSION, "path": str(self.path), "start": START, "end": END}

    def write(self, *lines):
        self.path.write_text("\n".join((self.header, *lines)) + "\n")

    def read(self, binding=None):
        return interactive.observe(binding or self.binding, self.current)

    def test_exact_metadata_and_no_latest_file_fallback(self):
        self.write()
        with patch.dict("os.environ", {"CODEX_HOME": str(self.path.parents[4])}, clear=True):
            self.assertIsNone(interactive.discover(self.current))
            with patch.dict("os.environ", {"CODEX_SESSION_ID": SESSION, "CODEX_THREAD_ID": SESSION}):
                self.assertEqual(interactive.discover(self.current)["path"], str(self.path))
                nested = self.project / "nested"
                nested.mkdir()
                self.assertIsNone(interactive.discover(SimpleNamespace(root=nested, root_identity=[])))

    def test_sequential_windows_and_append_do_not_change_first_observation(self):
        a = response("r1", session=SESSION, thread=SESSION)
        b = response("r2", session=SESSION, thread=SESSION)
        first = (marker(START, "start"), a, a, snapshot(), marker(END, "end"))
        self.write(*first)
        prior = self.read()
        self.write(*first, marker(START2, "start"), b, snapshot(SAMPLE + SAMPLE), marker(END2, "end"))
        self.assertEqual(self.read(), prior)
        self.assertEqual(prior["tokens"]["total_tokens"], 1100)
        self.assertEqual(prior["reconciliation"], "MATCH")
        self.assertEqual(self.read(self.binding | {"start": START2, "end": END2})["tokens"]["total_tokens"], 1100)

    def test_mismatch_and_interrupted_publication_are_not_measured(self):
        first = (marker(START, "start"), response(session=SESSION, thread=SESSION),
                 snapshot(replace(SAMPLE, input_tokens=1100, total_tokens=1200)))
        self.write(*first)
        self.assertIsNone(self.read())
        self.write(*first, marker(END, "end"))
        data = self.read()
        self.assertEqual(data["reconciliation"], "MISMATCH")
        self.assertEqual(data["status"], "incomplete")

    def test_conflicting_boundaries_are_rejected(self):
        self.write(marker(START, "start"), marker(END, "end"), marker(END, "end").replace("end" + END, "other-call"))
        with self.assertRaises(ValueError):
            self.read()

    def test_scoped_claim_is_idempotent_after_interrupted_task_write_and_rejects_overlap(self):
        from core.context.memory import store_directory

        store = self.path.parents[4] / "store"
        first = {"task": "one", "store": [1, 2]}
        second = {"task": "two", "store": [3, 4]}
        self.write(marker(START, "start"), marker(START2, "start"),
                   response(session=SESSION, thread=SESSION), snapshot(),
                   marker(END, "end"), marker(END2, "end"))
        with store_directory(store, {"root_identity": []}, create=True) as shared:
            recorded = interactive.claim(self.binding, ATTEMPT, self.current, shared, first)
            # Only the durable claim exists here, as after interruption before the task save.
            self.assertEqual(interactive.claim(self.binding, ATTEMPT, self.current, shared, first), recorded)
            with self.assertRaisesRegex(ValueError, "Overlapping"):
                interactive.claim(self.binding | {"start": START2, "end": END2}, "second", self.current, shared, second)
            self.write(marker(START, "start"),
                       response(session=SESSION, thread=SESSION, usage=SAMPLE + SAMPLE),
                       snapshot(SAMPLE + SAMPLE), marker(END, "end"))
            with self.assertRaisesRegex(ValueError, "prefix changed"):
                interactive.claim(self.binding, ATTEMPT, self.current, shared, first)

    def test_partial_json_and_foreign_session_remain_unattributed(self):
        self.write(marker(START, "start"))
        with self.path.open("ab") as stream:
            stream.write(marker(END, "end").encode()[:-4])
        self.assertIsNone(self.read())
        self.write(marker(START, "start"), response(session="foreign", thread=SESSION),
                   marker(END, "end"))
        with self.assertRaisesRegex(ValueError, "another thread"):
            self.read()

    def test_native_and_interactive_claims_cannot_share_a_thread(self):
        from adapters.codex.task_execution import native_usage
        from core.context.memory import save_record, store_directory

        self.write(marker(START, "start"), response(session=SESSION, thread=SESSION),
                   snapshot(), marker(END, "end"))
        owner = {"task": "one", "store": [1, 2]}
        native = {"directory": str(self.path.parent), "usage": {}, "codex_home": str(self.path.parents[4]),
                  "id": "native", "status": "PROCESS_COMPLETED", "exit_code": 0}
        observed = {"session_id": SESSION, "thread_id": SESSION, "discovery": "matched",
                    "status": "measured", "completed": True, "source": str(self.path)}
        for prior_mode in ("native", "interactive"):
            with store_directory(self.path.parents[4] / prior_mode, {"root_identity": []},
                                 create=True) as shared:
                if prior_mode == "native":
                    key, _ = interactive.thread_claim(shared, "telemetry-", SESSION)
                    save_record(shared, {"id": key, "session": SESSION})
                    with self.assertRaisesRegex(ValueError, "different execution mode"):
                        interactive.claim(self.binding, ATTEMPT, self.current, shared, owner)
                else:
                    interactive.claim(self.binding, ATTEMPT, self.current, shared, owner)
                    with patch("adapters.codex.telemetry.native_observation", return_value=observed):
                        with self.assertRaisesRegex(ValueError, "different execution mode"):
                            native_usage(native, self.current, shared, owner)

    def test_antigravity_cannot_rebind_after_interrupted_claim(self):
        from adapters.codex.task_execution import interactive_antigravity_usage
        from core.context import memory

        folder = self.path.parents[4]
        first, second = folder / "first.jsonl", folder / "second.jsonl"
        step = {"source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "fixture-model", "step_index": 1, "input_tokens": 25,
                "cache_read_tokens": 100, "output_tokens": 5}
        first.write_text(json.dumps(step) + "\n")
        second.write_text(json.dumps(step | {"input_tokens": 300}) + "\n")
        owner = {"task": "one", "store": [1, 2]}
        save = memory.save_record

        def fail_conversation_write(store, record):
            if record["id"].startswith("ag-telemetry-"):
                raise OSError("fixture: interrupted after attempt publication")
            return save(store, record)

        with memory.store_directory(folder / "claims", {"root_identity": []}, create=True) as shared:
            with patch.object(memory, "save_record", side_effect=fail_conversation_write):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    interactive_antigravity_usage(first, "1:1", shared, owner, ATTEMPT)
            with self.assertRaisesRegex(ValueError, "different transcript"):
                interactive_antigravity_usage(second, "1:1", shared, owner, ATTEMPT)
            with self.assertRaisesRegex(ValueError, "complete scoped observation"):
                interactive_antigravity_usage(first, "1:99", shared, owner, "new",
                                              require_endpoints=True)
            result = interactive_antigravity_usage(first, "1:1", shared, owner, ATTEMPT,
                                                   require_endpoints=True)
            self.assertEqual(result["scoped"]["usage"]["total_tokens"], 130)


class InteractiveLifecycleTests(unittest.TestCase):
    def setUp(self):
        from test_task import TaskTests

        import sys

        self.fixture = TaskTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.command = [sys.executable, "-c", "print('ok')"]
        data = json.loads(self.fixture.contract.read_bytes())
        data["checks"] = {"tests": self.fixture.command}
        self.fixture.contract.write_text(json.dumps(data))
        self.home = self.fixture.base / "codex"
        self.path = self.home / "sessions/2026/12/13" / f"rollout-fixture-{SESSION}.jsonl"
        self.path.parent.mkdir(parents=True)
        self.append(json.dumps({"type": "session_meta", "payload": {
            "id": SESSION, "session_id": SESSION, "cwd": str(self.fixture.project),
        }}))
        self.env = patch.dict("os.environ", {"CODEX_HOME": str(self.home),
                                            "CODEX_SESSION_ID": SESSION, "CODEX_THREAD_ID": SESSION})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.setup_store()

    def setup_store(self):
        # Use the established checkout coordinator under a disposable account root.
        patcher = patch("adapters.codex.task_execution.coordination_root",
                        return_value=self.fixture.base / "coordination")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.fixture.cli = self.in_process
        self.fixture.start()
        self.in_process("task", "--project", self.fixture.project, "upgrade",
                        "--confirm-inventory", "--include-store", self.fixture.store)

    def in_process(self, *args, code=0):
        import argparse
        import io
        from contextlib import redirect_stdout

        from aiauto_check import SetOnce
        from core.execution.task import add_task_command, task_command

        parser = argparse.ArgumentParser()
        add_task_command(parser.add_subparsers(), SetOnce)
        fd = io.BytesIO()
        with redirect_stdout(io.TextIOWrapper(fd)):
            rc = task_command(parser.parse_args(list(map(str, args))))
            output = fd.getvalue().decode()
        self.assertEqual(rc, code, output)
        return output

    def append(self, *records):
        with self.path.open("a") as out:
            out.write("\n".join(records) + "\n")

    def ordinary(self, number, before):
        task = self.fixture.task
        result = task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        attempt = result["interactive_attempt"]
        self.assertRegex(result["telemetry_boundary"], r"^[a-f0-9]{32}:start$")
        self.append(marker(result["telemetry_boundary"].split(":")[0], "start"), response(f"r{number}", session=SESSION, thread=SESSION),
                    snapshot(before + SAMPLE))
        close = task("advance", "--complete", "IMPLEMENT", "--verify-local")
        self.assertEqual(close["outcome"], "ACCEPTED")
        self.assertRegex(close["telemetry_boundary"], r"^[a-f0-9]{32}:end$")
        self.assertEqual(close["economics"]["scoped_interactive_usage"][0]["usage_status"], "pending")
        self.append(marker(close["telemetry_boundary"].split(":")[0], "end"))
        result = task("economics", "--compact")
        usage = result["scoped_interactive_usage"]
        self.assertEqual(usage[0]["tokens"]["total_tokens"], 1100)
        self.assertEqual(result["outcome"], "ACCEPTED")
        self.assertEqual(result, task("economics", "--compact"))
        return attempt

    def test_two_accepted_tasks_need_no_extra_workflow_call(self):
        from core.measurement.usage import Usage

        first = self.ordinary(1, Usage())
        original = self.fixture.task_args
        self.fixture.task_args = lambda *a, **k: [
            "task-2" if item == "task-1" else item for item in original(*a, **k)
        ]
        data = json.loads(self.fixture.contract.read_bytes())
        data["task_id"] = "task-2"
        self.fixture.contract = self.fixture.base / "second-contract.json"
        self.fixture.contract.write_text(json.dumps(data))
        self.fixture.start()
        second = self.ordinary(2, SAMPLE)
        self.assertNotEqual(first, second)
        self.fixture.task_args = original
        self.assertEqual(self.fixture.task("economics", "--compact")["scoped_interactive_usage"][0]["id"], first)

    def test_no_session_metadata_preserves_legacy_economics_and_gate(self):
        from os import environ

        for key in ("CODEX_SESSION_ID", "CODEX_THREAD_ID"):
            environ.pop(key, None)
        task = self.fixture.task
        start = task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        self.assertNotIn("telemetry_boundary", start)
        close = task("advance", "--complete", "IMPLEMENT", "--verify-local")
        self.assertEqual(close["outcome"], "ACCEPTED")
        self.assertEqual(task("economics", "--compact")["interactive_usage"], "unknown")
        self.assertNotIn("telemetry_boundary", close)

    def test_antigravity_explicit_scope_on_close_does_not_add_a_call(self):
        from os import environ

        for key in ("CODEX_SESSION_ID", "CODEX_THREAD_ID"):
            environ.pop(key, None)
        transcript = self.fixture.base / "antigravity.jsonl"
        step = {"source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
                "model": "fixture-model", "step_index": 1, "input_tokens": 25,
                "cache_read_tokens": 100, "output_tokens": 5}
        transcript.write_text(json.dumps(step) + "\n")
        task = self.fixture.task
        task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        close = task("advance", "--complete", "IMPLEMENT", "--verify-local",
                     "--antigravity-usage", transcript, "1:1")
        self.assertEqual(close["outcome"], "ACCEPTED")
        usage = close["economics"]["scoped_interactive_usage"][0]
        self.assertEqual(usage["counter_semantics"], "inferred")
        self.assertEqual(usage["tokens"]["total_tokens"], 130)

    def test_collection_save_failure_preserves_gate_and_retries_the_claim(self):
        from core.context import memory

        task = self.fixture.task
        start = task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        self.append(marker(start["telemetry_boundary"].split(":")[0], "start"),
                    response(session=SESSION, thread=SESSION), snapshot())
        close = task("advance", "--complete", "IMPLEMENT", "--verify-local")
        self.append(marker(close["telemetry_boundary"].split(":")[0], "end"))
        real_save = memory.save_record

        def fail_task_write(store, record, *args, **kwargs):
            if "task_id" in record:
                raise OSError("fixture: failed task write after durable claim")
            return real_save(store, record, *args, **kwargs)

        with patch.object(memory, "save_record", side_effect=fail_task_write):
            failed = task("economics", "--compact")
        self.assertEqual(failed["outcome"], "ACCEPTED")
        self.assertEqual(failed["scoped_interactive_usage"][0]["usage_status"], "pending")
        self.assertEqual(set(failed["interactive_telemetry_issues"].values()), {"collection_unavailable"})
        self.assertEqual(task("economics", "--compact")["interactive_usage"], "measured")

    def test_missing_antigravity_artifact_cannot_pass_failed_verification(self):
        from os import environ

        for key in ("CODEX_SESSION_ID", "CODEX_THREAD_ID"):
            environ.pop(key, None)
        task = self.fixture.task
        task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        with patch("adapters.codex.task_execution.collect", side_effect=OSError("fixture verification failure")):
            result = task("advance", "--complete", "IMPLEMENT", "--verify-local",
                          "--antigravity-usage", self.fixture.base / "missing.jsonl", "1:2", code=2)
        self.assertNotEqual(result["outcome"], "ACCEPTED")
        self.assertEqual(result["next_action"], "resolve_verification")
        self.assertEqual(set(result["interactive_telemetry_issues"].values()),
                         {"unavailable_or_conflicting_transcript"})
