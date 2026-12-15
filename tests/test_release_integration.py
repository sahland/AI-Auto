"""Cross-phase regressions for release qualification."""

import unittest
from dataclasses import replace
from unittest.mock import patch

import test_interactive_attribution
from core.platform_support import WINDOWS
import test_knowledge_lifecycle
import test_project_identity


class ReleaseIntegrationTests(unittest.TestCase):
    def test_remount_preserves_telemetry_exclusion_across_physical_coordinators(self):
        from adapters.codex import interactive, task_execution
        from core.context.memory import save_record
        from core.execution import project_identity

        fixture = test_project_identity.ProjectIdentityTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        old = fixture.snapshot
        project_identity.register(old, (), ())
        session = test_interactive_attribution.SESSION
        with task_execution.checkout_execution(old) as (shared, _):
            claim, _ = interactive.thread_claim(shared, "telemetry-", session)
            save_record(shared, {"id": claim})
        dev, ino = old.root_identity
        current = replace(old, root_identity=(dev + 1, ino))
        plan = project_identity.inspect(current)
        with patch.object(project_identity, "workspace_snapshot", return_value=current):
            project_identity.recover(current, plan["confirmation"])

        interactive.require_no_historical_claim(current, *interactive.codex_claim_keys("another-thread"))
        with self.assertRaisesRegex(ValueError, "already attributed"):
            interactive.require_no_historical_claim(current, *interactive.codex_claim_keys(session))

    def test_interrupted_acceptance_can_publish_knowledge_without_duplicate_checks(self):
        from core.context import memory

        fixture = test_knowledge_lifecycle.KnowledgeTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        fixture.flow.initialize()
        fixture.flow.start_implementation()
        publish = memory.save_record

        def interrupted(store, record, before_commit=lambda: None):
            if (record.get("last_decision") or {}).get("outcome") == "ACCEPTED":
                raise OSError("fixture: interrupted before acceptance publication")
            return publish(store, record, before_commit)

        flags = ("--propose-knowledge", fixture.payload, "--memory-store", fixture.memory_store)
        with patch.object(memory, "save_record", side_effect=interrupted):
            stopped = fixture.flow.drive("--complete", "IMPLEMENT", "--verify-local",
                                         *fixture.flow.budgets, *flags)
        self.assertIn("interrupted", stopped["reason"])
        self.assertFalse(fixture.memory_store.exists())
        final = fixture.flow.drive(*flags, code=0)
        self.assertEqual(final["knowledge"]["status"], "candidate")
        self.assertEqual(len(fixture.task.task("status")["attempts"]), 3)
        self.assertEqual(fixture.memory("pending")["candidates"][0]["id"], final["knowledge"]["id"])

    @unittest.skipIf(WINDOWS, "Windows directory guards deny delete/rename sharing while open, preventing lock-directory displacement at the OS level")
    def test_batch_checks_custody_before_starting_the_next_check(self):
        import test_workflow_drive
        from adapters.codex.task_execution import checkout_execution, set_pending
        from core.quality import collector
        from core.quality.fingerprint import workspace_snapshot

        flow = test_workflow_drive.DriveTests()
        flow.setUp()
        self.addCleanup(flow.fixture.doCleanups)
        flow.initialize()
        flow.start_implementation()
        current = workspace_snapshot(flow.fixture.project)
        with checkout_execution(current) as (shared, _):
            directory = shared[0].path.parent
        publish = collector.write_receipt

        def rotate_after_receipt(location, receipt):
            publish(location, receipt)
            if receipt.check_id == "alpha":
                directory.rename(directory.with_name("displaced"))
                with checkout_execution(current) as (replacement, _):
                    set_pending(replacement, {"id": "test", "task": "other", "store": [1, 2]})

        with patch.object(collector, "write_receipt", side_effect=rotate_after_receipt):
            output = flow.drive("--complete", "IMPLEMENT", "--verify-local", *flow.budgets)
        self.assertIn("directory was replaced", output["reason"])
        persisted = flow.fixture.task("status")
        self.assertEqual(persisted["checks"], {"alpha": "PASS", "beta": "unregistered", "gamma": "unregistered"})
        self.assertNotEqual((persisted["last_decision"] or {}).get("outcome"), "ACCEPTED")

    def test_missing_catalog_with_surviving_marker_blocks_new_identity(self):
        from adapters.codex.task_execution import checkout_execution, set_pending
        from core.execution import project_identity

        fixture = test_project_identity.ProjectIdentityTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        previous = fixture.snapshot
        project_identity.register(previous, (), ())
        with checkout_execution(previous) as (shared, _):
            set_pending(shared, {"id": "reserved", "task": "existing", "store": [1, 2]})
        catalog = project_identity.identity_root() / project_identity.digest(project_identity.catalog_key(previous))
        (catalog / (project_identity.CATALOG + ".json")).unlink()
        dev, ino = previous.root_identity
        moved = replace(previous, root_identity=(dev + 1, ino))
        self.assertEqual(project_identity.status(moved)["status"], "AMBIGUOUS")
        with self.assertRaisesRegex(ValueError, "identity changed"):
            project_identity.require_current(moved)

    @unittest.skipIf(WINDOWS, "Windows directory guards deny delete/rename sharing while open, preventing lock-directory displacement at the OS level")
    def test_loss_of_custody_before_publication_yields_no_passing_receipt(self):
        import test_workflow_drive
        from adapters.codex.task_execution import checkout_execution, set_pending
        from core.quality import collector
        from core.quality.fingerprint import workspace_snapshot

        flow = test_workflow_drive.DriveTests()
        flow.setUp()
        self.addCleanup(flow.fixture.doCleanups)
        flow.initialize()
        flow.start_implementation()
        current = workspace_snapshot(flow.fixture.project)
        with checkout_execution(current) as (shared, _):
            directory = shared[0].path.parent
        execute = collector.execute

        def rotate_before_receipt(*args, **kwargs):
            result = execute(*args, **kwargs)
            directory.rename(directory.with_name("displaced"))
            with checkout_execution(current) as (replacement, _):
                set_pending(replacement, {"id": "test", "task": "other", "store": [1, 2]})
            return result

        with patch.object(collector, "execute", side_effect=rotate_before_receipt):
            output = flow.drive("--complete", "IMPLEMENT", "--verify-local", *flow.budgets)
        self.assertIn("directory was replaced", output["reason"])
        self.assertEqual(flow.fixture.task("status")["checks"],
                         {"alpha": "missing_receipt", "beta": "unregistered", "gamma": "unregistered"})
