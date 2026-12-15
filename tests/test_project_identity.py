import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from core.execution import project_identity as projects
from core.quality.fingerprint import workspace_snapshot


class ProjectIdentityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.root = self.base / "checkout"
        self.root.mkdir()
        (self.root / "source.txt").write_text("baseline")
        self.git("init", "-q")
        self.git("add", "source.txt")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")
        self.snapshot = workspace_snapshot(self.root)
        self.enterContext(patch.object(projects, "identity_root", return_value=self.base / "identities"))
        self.enterContext(patch("adapters.codex.task_execution.coordination_root",
                                return_value=self.base / "coordination"))

    def git(self, *args):
        return subprocess.check_output(["git", "-C", str(self.root), *args], stderr=subprocess.PIPE)

    def test_registration_is_idempotent_and_does_not_change_fingerprint(self):
        self.assertEqual(projects.status(self.snapshot)["status"], "UNREGISTERED")
        first = projects.register(self.snapshot, (), ())
        self.assertEqual(first["status"], "BOUND")
        self.assertEqual(projects.register(self.snapshot, (), ()), first)
        self.assertEqual(workspace_snapshot(self.root), self.snapshot)

    def test_remount_requires_expectation_and_preserves_history(self):
        projects.register(self.snapshot, (), ())
        dev, ino = self.snapshot.root_identity
        moved = replace(self.snapshot, root_identity=(dev + 1, ino))
        self.assertEqual(projects.status(moved)["status"], "REMOUNT")
        plan = projects.inspect(moved)
        self.assertEqual(plan["status"], "RECOVERY_READY")
        with self.assertRaisesRegex(ValueError, "Recovery plan changed"):
            projects.recover(moved, "0" * 64)
        with patch.object(projects, "workspace_snapshot", return_value=moved):
            result = projects.recover(moved, plan["confirmation"])
            self.assertEqual(result["status"], "BOUND")
            self.assertEqual(result["historical"][0]["root_identity"], [dev, ino])
            self.assertEqual(projects.recover(moved, plan["confirmation"]), result)

    def test_missing_marker_and_clone_cannot_inherit(self):
        projects.register(self.snapshot, (), ())
        clone = self.base / "clone"
        self.git("clone", "-q", "--no-local", str(self.root), str(clone))
        self.git("config", "remote.origin.url", "https://example.invalid/fixture")
        subprocess.run(["git", "-C", str(clone), "remote", "set-url", "origin",
                        "https://example.invalid/fixture"], check=True)
        other = workspace_snapshot(clone)
        self.assertEqual(other.head, self.snapshot.head)
        self.assertEqual(projects.status(other)["status"], "UNREGISTERED")
        (self.root / ".git" / projects.MARKER).unlink()
        self.assertEqual(projects.status(self.snapshot)["status"], "AMBIGUOUS")

    def test_separate_worktree_and_replacement_with_copied_marker(self):
        projects.register(self.snapshot, (), ())
        linked = self.base / "linked"
        self.git("worktree", "add", "--detach", str(linked), "HEAD")
        self.assertEqual(projects.status(workspace_snapshot(linked))["status"], "UNREGISTERED")
        linked_record = projects.register(workspace_snapshot(linked), (), ())
        self.assertNotEqual(linked_record["persistent_id"], projects.status(self.snapshot)["persistent_id"])
        retired = self.base / "retired"
        self.root.rename(retired)
        subprocess.run(["git", "clone", "-q", "--no-local", str(retired), str(self.root)], check=True)
        marker = retired / ".git" / projects.MARKER
        copy = self.root / ".git" / projects.MARKER
        copy.write_bytes(marker.read_bytes())
        copy.chmod(0o600)
        self.assertEqual(projects.status(workspace_snapshot(self.root))["status"], "AMBIGUOUS")

    def memory_record(self, store, record_id, status):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from core.context import memory

        binding = projects.binding(self.snapshot)
        record = memory.create_candidate(SimpleNamespace(
            id=record_id, category="invariant", statement="A durable fact", scope=".",
            tag=[], source=["source.txt"],
        ), binding)
        record["status"] = status
        record["approval"] = {"approved_by": "fixture",
                              "approved_at": datetime.now(timezone.utc).isoformat(),
                              "candidate_sha256": record["candidate_sha256"]}
        with memory.store_directory(store, binding, create=True) as handle:
            memory.save_record(handle, record)
        return record

    def test_legacy_history_memory_match_mismatch_stale_and_ambiguity(self):
        first, second = self.base / "memory1", self.base / "memory2"
        approved = self.memory_record(first, "knowledge", "approved")
        self.memory_record(first, "stale", "stale")
        self.memory_record(second, "knowledge", "approved")
        source = list(self.snapshot.root_identity)
        moved = replace(self.snapshot, root_identity=(source[0] + 1, source[1]))
        # Source validation uses the real project device in this sanitized fixture. Only the
        # registry/namespace selection in the remount-specific tests substitutes a device ID.
        def observe(snapshot, paths, record):
            return projects.inspect(snapshot, source, (), paths, record)

        self.assertEqual(observe(moved, (first,), None)["status"], "UNASSOCIATED_HISTORY")
        match = observe(self.snapshot, (first,), "knowledge")["memory_stores"][0]["records"][0]
        self.assertEqual(match["recovery"], "explicit_new_approval_required")
        self.assertEqual(match["original_approval"], approved["approval"])
        self.assertEqual(match["expected_candidate_sha256"], approved["candidate_sha256"])
        self.assertIn("candidate", match["candidate_argv"])
        stale = observe(self.snapshot, (first,), "stale")["memory_stores"][0]["records"][1]
        self.assertEqual(stale["recovery"], "requires_previously_approved_record")
        duplicate = observe(self.snapshot, (first, second), "knowledge")
        self.assertTrue(all(item["recovery"] == "ambiguous_record_in_registered_stores"
                            for store in duplicate["memory_stores"] for item in store["records"]
                            if item["id"] == "knowledge"))
        (self.root / "source.txt").write_text("changed")
        changed = observe(self.snapshot, (first,), "knowledge")["memory_stores"][0]["records"][0]
        self.assertEqual(changed["recovery"], "source_or_scope_mismatch")
        self.assertEqual(changed["status"], "approved")

    def create_task(self, fixture, name):
        import json
        import sys

        store = self.base / ("tasks-" + name)
        contract = self.base / (name + "-contract.json")
        data = json.loads(fixture.contract.read_bytes())
        data["project"], data["task_id"] = str(self.root), name
        data["checks"] = {"tests": [sys.executable, "-c", "pass"]}
        contract.write_text(json.dumps(data))
        fixture.task_args = lambda *a, **k: ["task", "--project", self.root, "--id", name, "--store", store, *a]
        fixture.task("start", "--contract", contract, "--implementer-id", "fixture")
        return store

    def task_fixtures(self):
        from test_interactive_attribution import InteractiveLifecycleTests
        from test_task import TaskTests

        task_fixture = TaskTests()
        task_fixture.setUp()
        self.addCleanup(task_fixture.doCleanups)
        cli_fixture = InteractiveLifecycleTests()
        task_fixture.cli = cli_fixture.in_process
        return task_fixture

    def test_historical_accepted_tasks_and_evidence_are_not_current(self):
        from core.execution import task
        from core.quality.receipt import validate_receipt
        from core.quality.contract import load_contract

        fixture = self.task_fixtures()
        first = self.create_task(fixture, "completed")
        second = self.create_task(fixture, "other")
        self.enterContext(patch.object(task, "default_store", return_value=self.base / "default"))
        fixture.cli("task", "--project", self.root, "upgrade", "--confirm-inventory",
                    "--include-store", first, "--include-store", second)
        fixture.task_args = lambda *a, **k: ["task", "--project", self.root, "--id", "completed",
                                             "--store", first, *a]
        fixture.task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        fixture.task("advance", "--complete", "IMPLEMENT", "--verify-local")
        state = fixture.task("status")
        self.assertEqual(state["last_decision"]["outcome"], "ACCEPTED")
        receipt = state["attempts"][0]
        contract = load_contract(state["contract"], self.snapshot)
        self.assertEqual(validate_receipt(receipt["receipt"], self.snapshot, contract,
                                         attempt=("tests", receipt["attempt_id"]))[1], None)
        immutable = {path: path.read_bytes() for path in (Path(receipt["receipt"]), Path(state["contract"]))}
        stores = (first, second, self.base / "default")
        projects.register(self.snapshot, stores, ())
        dev, ino = self.snapshot.root_identity
        moved = replace(self.snapshot, root_identity=(dev + 1, ino))
        plan = projects.inspect(moved)
        self.assertEqual(plan["status"], "RECOVERY_READY")
        with self.assertRaisesRegex(ValueError, "identity changed"):
            projects.require_current(moved)
        with patch.object(projects, "workspace_snapshot", return_value=moved):
            projects.recover(moved, plan["confirmation"])
        historical = projects.inspect(moved, [dev, ino])
        record = next(t for s in historical["task_stores"] for t in s["tasks"] if t["task_id"] == "completed")
        self.assertEqual(record["historical_decision"]["outcome"], "ACCEPTED")
        self.assertIsNone(record["current_acceptance"])
        self.assertEqual(record["receipts"][0]["recorded_receipt"], "PASS")
        self.assertEqual(validate_receipt(receipt["receipt"], moved, contract,
                                         attempt=("tests", receipt["attempt_id"]))[1], "invalid_attempt_binding")
        for path, before in immutable.items():
            self.assertEqual(path.read_bytes(), before)

    def test_outstanding_checkout_reservation_blocks_recovery(self):
        from adapters.codex.task_execution import checkout_execution, set_pending

        projects.register(self.snapshot, (), ())
        with checkout_execution(self.snapshot) as (shared, _):
            set_pending(shared, {"task": "older", "store": [1, 2], "id": "in-flight", "kind": "interactive"})
        dev, ino = self.snapshot.root_identity
        moved = replace(self.snapshot, root_identity=(dev + 1, ino))
        report = projects.inspect(moved)
        self.assertEqual(report["status"], "RECOVERY_BLOCKED")
        self.assertIn("in-flight", report["blockers"][0])
        self.assertNotIn("confirmation", report)

    def test_interrupted_and_concurrent_recovery_is_retryable(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        from core.context import memory

        projects.register(self.snapshot, (), ())
        dev, ino = self.snapshot.root_identity
        moved = replace(self.snapshot, root_identity=(dev + 1, ino))
        plan = projects.inspect(moved)
        authorized = plan["confirmation"]
        published, release = Event(), Event()
        save = memory.save_record

        def interrupt_after_locks(store, record, before_commit=lambda: None):
            if record["id"] == projects.CATALOG:
                published.set()
                if not release.wait(5):
                    raise AssertionError("Fixture lock was not released")
                raise OSError("fixture: interrupted before atomic publication")
            return save(store, record, before_commit)

        with patch.object(projects, "workspace_snapshot", return_value=moved):
            with patch.object(memory, "save_record", side_effect=interrupt_after_locks):
                with ThreadPoolExecutor() as executor:
                    future = executor.submit(projects.recover, moved, authorized)
                    try:
                        self.assertTrue(published.wait(5))
                        with self.assertRaises(BlockingIOError):
                            projects.recover(moved, authorized)
                    finally:
                        release.set()
                    with self.assertRaisesRegex(OSError, "interrupted"):
                        future.result(timeout=5)
            self.assertEqual(projects.inspect(moved)["confirmation"], authorized)
            self.assertEqual(projects.recover(moved, authorized)["status"], "BOUND")

    def test_missing_or_replaced_coordinator_keeps_ownership_unknown(self):
        from adapters.codex.task_execution import coordination_root

        projects.register(self.snapshot, (), ())
        dev, ino = self.snapshot.root_identity
        moved = replace(self.snapshot, root_identity=(dev + 1, ino))
        directory = coordination_root() / projects.digest({"root_identity": [dev, ino]})
        marker = directory / "execution.json"
        marker.unlink()
        self.assertEqual(projects.inspect(moved)["status"], "RECOVERY_BLOCKED")
        directory.rename(directory.with_name("retired"))
        self.assertEqual(projects.inspect(moved)["status"], "RECOVERY_BLOCKED")
        directory.mkdir(mode=0o700)
        (directory / ".lock").touch(mode=0o600)
        (directory / "execution.json").write_text('{"id":"execution","pending":null}\n')
        self.assertIn("Ownership is unknown", projects.inspect(moved)["blockers"][0])

    def test_confirmation_does_not_cover_later_workspace_changes(self):
        projects.register(self.snapshot, (), ())
        dev, ino = self.snapshot.root_identity
        first = replace(self.snapshot, root_identity=(dev + 1, ino))
        prior = projects.inspect(first)["confirmation"]
        (self.root / "source.txt").write_text("Later change")
        changed = replace(workspace_snapshot(self.root), root_identity=first.root_identity)
        self.assertNotEqual(projects.inspect(changed)["confirmation"], prior)
        with self.assertRaisesRegex(ValueError, "Recovery plan changed"):
            projects.recover(changed, prior)

    def test_interrupted_enrollment_reuses_only_its_original_marker(self):
        from core.context import memory

        save = memory.save_record

        def stop_before_catalog(store, record, before_commit=lambda: None):
            if record["id"] == projects.CATALOG:
                raise OSError("fixture: enrollment interrupted")
            return save(store, record, before_commit)

        with patch.object(memory, "save_record", side_effect=stop_before_catalog):
            with self.assertRaisesRegex(OSError, "interrupted"):
                projects.register(self.snapshot, (), ())
        marker = (self.root / ".git" / projects.MARKER).read_bytes()
        self.assertEqual(projects.status(self.snapshot)["status"], "AMBIGUOUS")
        self.assertEqual(projects.register(self.snapshot, (), ())["status"], "BOUND")
        self.assertEqual((self.root / ".git" / projects.MARKER).read_bytes(), marker)

    def test_device_mapping_applies_to_admin_marker_and_coordinator_inodes(self):
        from adapters.codex import task_execution

        dev, ino = self.snapshot.root_identity
        prior = replace(self.snapshot, root_identity=(dev - 1, ino))
        actual_store_id = task_execution.store_identity

        def mapped_stat(metadata):
            return dev - 1, metadata.st_ino

        def mapped_store(store):
            return [dev - 1, actual_store_id(store)[1]]

        with (patch.object(projects, "identity", side_effect=mapped_stat),
              patch.object(task_execution, "store_identity", side_effect=mapped_store),
              patch.object(projects, "workspace_snapshot", return_value=prior)):
            first = projects.register(prior, (), ())
        plan = projects.inspect(self.snapshot)
        self.assertEqual(plan["status"], "RECOVERY_READY")
        recovered = projects.recover(self.snapshot, plan["confirmation"])
        self.assertEqual(recovered["persistent_id"], first["persistent_id"])
        self.assertEqual(recovered["historical"][0]["root_identity"], list(prior.root_identity))

    def test_missing_historical_log_leaves_host_registration_unresolved(self):
        import shlex
        from core.execution import task
        from core.quality.collector import collect

        fixture = self.task_fixtures()
        store = self.create_task(fixture, "host")
        self.enterContext(patch.object(task, "default_store", return_value=store))
        fixture.cli("task", "--project", self.root, "upgrade", "--confirm-inventory")
        projects.register(self.snapshot, (store,), ())
        fixture.task("advance", "--complete", "INSPECT", "--interactive", "start", code=2)
        closed = fixture.task("advance", "--complete", "IMPLEMENT", "--register-check", "tests", code=2)
        import sys
        from test_workflow_drive import parse_host_command

        handoff = closed["verification"]
        argv = parse_host_command(handoff["command"])
        contract = argv[argv.index("--contract") + 1]
        collect(self.root, "tests", (sys.executable, "-c", "pass"), handoff["log"], handoff["timeout_seconds"],
                receipt_path=handoff["receipt"], contract_path=contract, attempt_id=handoff["attempt_id"],
                expected_state=handoff["registration_state"])
        dev, ino = self.snapshot.root_identity
        moved = replace(self.snapshot, root_identity=(dev + 1, ino))
        self.assertEqual(projects.inspect(moved)["status"], "RECOVERY_READY")
        Path(handoff["log"]).unlink()
        blocked = projects.inspect(moved)
        self.assertEqual(blocked["status"], "RECOVERY_BLOCKED")
        self.assertIn("Unresolved verification for host/tests", blocked["blockers"])

    def test_remounted_memory_preview_requires_separate_current_approval(self):
        from datetime import datetime, timezone
        from types import SimpleNamespace
        from core.context import memory

        dev, ino = self.snapshot.root_identity
        previous = replace(self.snapshot, root_identity=(dev - 1, ino))
        store = self.base / "memory"
        args = SimpleNamespace(id="lesson", category="invariant", statement="A durable fact",
                               scope=".", tag=[], source=["source.txt"])
        current_binding = projects.binding(self.snapshot)
        source_binding = projects.binding(previous)
        original = memory.create_candidate(args, current_binding) | source_binding
        original["candidate_sha256"] = memory.candidate_digest(original)
        original["status"] = "approved"
        original["approval"] = {"approved_by": "original owner",
                                "approved_at": datetime.now(timezone.utc).isoformat(),
                                "candidate_sha256": original["candidate_sha256"]}
        with memory.store_directory(store, source_binding, create=True) as handle:
            memory.save_record(handle, original)
        with patch.object(projects, "workspace_snapshot", return_value=previous):
            projects.register(previous, (), (store,))
        plan = projects.inspect(self.snapshot)
        projects.recover(self.snapshot, plan["confirmation"])
        historical = projects.inspect(self.snapshot, list(previous.root_identity), selected="lesson")
        preview = next(record for row in historical["memory_stores"] for record in row["records"])
        self.assertEqual(preview["recovery"], "explicit_new_approval_required")
        self.assertNotEqual(preview["expected_candidate_sha256"], original["candidate_sha256"])
        with self.assertRaises(memory.MissingStore):
            with memory.store_directory(store, current_binding, create=False):
                self.fail("Recovery wrote to the current memory namespace")
        with memory.store_directory(store, current_binding, create=True) as handle:
            args.memory_action = "candidate"
            candidate, _ = memory.run(args, current_binding, handle)
            self.assertEqual(candidate["status"], "candidate")
            self.assertEqual(candidate["candidate_sha256"], preview["expected_candidate_sha256"])
            approved, _ = memory.run(SimpleNamespace(
                id="lesson", memory_action="approve", approved_by="current owner",
                expect=candidate["candidate_sha256"], evidence_ref=preview["proposed_evidence_ref"],
            ), current_binding, handle)
            self.assertEqual(approved["approval"]["approved_by"], "current owner")
        with memory.store_directory(store, source_binding, create=False) as handle:
            self.assertEqual(memory.read_records(handle, source_binding)["lesson"], original)
