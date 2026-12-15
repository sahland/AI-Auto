import json
import sys
import unittest

import test_workflow_drive
from core.platform_support import WINDOWS


class VerificationPlanTests(unittest.TestCase):
    def setUp(self):
        flow = test_workflow_drive.DriveTests()
        flow.setUp()
        self.addCleanup(flow.doCleanups)
        self.flow = flow
        self.fixture = flow.fixture

    def test_existing_passes_stay_current_but_unrelated_changes_are_stale(self):
        self.flow.initialize()
        self.flow.start_implementation()
        self.flow.drive("--complete", "IMPLEMENT", "--verify-local", *self.flow.budgets, code=0)
        first = self.fixture.task("verification-plan")
        self.assertEqual(first["current_pass"], ["alpha", "beta", "gamma"])
        self.assertEqual(first["remaining_mandatory"], [])
        (self.fixture.project / "unrelated.md").write_text("outside the apparent scope")
        later = self.fixture.task("verification-plan")
        self.assertEqual(later["current_pass"], [])
        self.assertEqual(later["remaining_mandatory"], ["alpha", "beta", "gamma"])
        self.assertEqual([x["current"] for x in later["checks"]], ["stale_state"] * 3)
        self.assertEqual([x["recorded_result"] for x in later["checks"]], ["PASS"] * 3)
        self.assertEqual(self.fixture.task("status")["last_decision"]["outcome"], "ACCEPTED")

    def test_declared_reverse_dependencies_are_advisory_only(self):
        from core.quality.fingerprint import workspace_snapshot

        project = self.fixture.project
        for directory in ("shared", "front", "unknown"):
            (project / directory).mkdir()
        (project / "shared/model.txt").write_text("update")
        (project / "unknown/extra.txt").write_text("unknown")
        self.flow.initialize()
        manifest = self.fixture.base / "components.json"
        manifest.write_text(json.dumps({"schema_version": 1, "components": {
            "shared": {"paths": ["shared"], "depends_on": [], "diagnostics": ["alpha"]},
            "front": {"paths": ["front"], "depends_on": ["shared"], "diagnostics": ["beta"]},
        }}))
        result = self.fixture.task("verification-plan", "--base", workspace_snapshot(project).head,
                                   "--impact-map", manifest)
        self.assertEqual(result["impact"]["affected_components"], ["front", "shared"])
        self.assertEqual(result["impact"]["diagnostic_suggestions"], ["alpha", "beta"])
        self.assertEqual(result["impact"]["unmapped_change_count"], 1)
        self.assertEqual(result["remaining_mandatory"], ["alpha", "beta", "gamma"])
        self.assertFalse(result["impact"]["dependency_closure_proven"])

    def test_change_classes_exact_rename_and_ignored_external_limits(self):
        import subprocess
        from core.quality.fingerprint import workspace_snapshot

        project = self.fixture.project
        for name, value in {"build.gradle": "build", "pnpm-lock.yaml": "lock", "old.txt": "exact",
                            "gone/nested.txt": "remove", ".gitignore": "ignored.bin\n"}.items():
            path = project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value, encoding="utf-8", newline="\n")
        def git(*args):
            subprocess.run(["git", "-C", str(project), *args], check=True)

        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Planner baseline")
        base = workspace_snapshot(project).head
        (project / "old.txt").rename(project / "new.txt")
        (project / "gone/nested.txt").unlink()
        (project / "gone").rmdir()
        (project / "build.gradle").write_text("different build")
        (project / "pnpm-lock.yaml").write_text("updated lock")
        (project / "created.txt").write_text("added")
        (project / "ignored.bin").write_text("not tracked")
        (self.fixture.base / "external.txt").write_text("not tracked")
        self.flow.initialize()
        result = self.fixture.task("verification-plan", "--base", base)["impact"]
        changes = {item["path"]: item for item in result["changes"]}
        self.assertEqual(changes["new.txt"]["old_path"], "old.txt")
        self.assertEqual(changes["new.txt"]["status"], "renamed_exact")
        self.assertEqual(changes["gone/nested.txt"]["status"], "deleted")
        self.assertEqual(changes["created.txt"]["status"], "added")
        self.assertNotIn("ignored.bin", changes)
        self.assertNotIn("external.txt", changes)
        self.assertEqual(result["potentially_wide_change_count"], 2)
        self.assertFalse(result["dependency_closure_proven"])

    def test_concurrent_visible_change_rejects_plan_and_reservation_blocks_outcome(self):
        from unittest.mock import patch
        from adapters.codex.task_execution import checkout_execution, set_pending
        from core.quality import verification_plan
        from core.quality.fingerprint import workspace_snapshot

        self.flow.initialize()
        self.flow.start_implementation()
        self.flow.drive("--complete", "IMPLEMENT", "--verify-local", *self.flow.budgets, code=0)
        current = workspace_snapshot(self.fixture.project)
        real = verification_plan.impact

        def changes_after_planning(*args):
            output = real(*args)
            self.fixture.source.write_text("changed during planning")
            return output

        with patch.object(verification_plan, "impact", side_effect=changes_after_planning):
            blocked = self.fixture.task("verification-plan", "--base", current.head, code=2)
        self.assertIn("Project state changed", blocked["reason"])
        self.fixture.source.write_text("Stable API")
        with checkout_execution(current) as (shared, _):
            set_pending(shared, {"task": "other", "store": [1, 2], "id": "test", "kind": "interactive"})
        report = self.fixture.task("verification-plan")
        self.assertEqual(report["coordination"], "reservation_present")
        self.assertEqual(report["gate_outcome"], "BLOCKED")

    def test_tampered_timeout_and_changed_argv_cannot_be_accepted(self):
        from pathlib import Path

        self.flow.initialize()
        self.flow.start_implementation()
        self.flow.drive("--complete", "IMPLEMENT", "--verify-local", *self.flow.budgets, code=0)
        state = self.fixture.task("status")
        recorded = Path(state["attempts"][0]["receipt"])
        original = recorded.read_bytes()
        changed = json.loads(original)
        changed["timeout_seconds"] = 1
        tampered = json.dumps(changed).encode()
        recorded.write_bytes(tampered)
        report = self.fixture.task("verification-plan")
        self.assertIn("alpha", report["remaining_mandatory"])
        self.assertEqual(report["checks"][0]["current"], "invalid_attempt_binding")
        self.assertEqual(recorded.read_bytes(), tampered)

        recorded.write_bytes(original)
        contract = json.loads(self.fixture.contract.read_bytes())
        contract["checks"]["alpha"] = [sys.executable, "-c", "raise SystemExit(1)"]
        self.fixture.contract.write_text(json.dumps(contract))
        blocked = self.fixture.task("verification-plan", code=2)
        self.assertIn("changed contract", blocked["reason"])

    def test_empty_advisory_map_does_not_infer_paths_or_enable_check_elision(self):
        from core.quality.fingerprint import workspace_snapshot

        project = self.fixture.project
        self.flow.initialize()
        base = workspace_snapshot(project).head
        (project / "generated").mkdir()
        (project / "generated" / "report.txt").write_text("observed output")
        result = self.fixture.task("verification-plan", "--base", base)
        self.assertEqual(result["impact"]["affected_components"], [])
        self.assertEqual(result["impact"]["unmapped_change_count"], 1)
        self.assertEqual(result["impact"]["potentially_wide_change_count"], 1)
        self.assertEqual(result["impact"]["diagnostic_suggestions"], [])
        self.assertEqual(result["remaining_mandatory"], ["alpha", "beta", "gamma"])

    @unittest.skipIf(WINDOWS, "Windows directory guards deny delete/rename sharing while open, preventing lock-directory displacement at the OS level")
    def test_displaced_checkout_lock_fails_closed_before_plan_output(self):
        from unittest.mock import patch
        from adapters.codex.task_execution import checkout_execution, set_pending
        from core.quality import verification_plan
        from core.quality.fingerprint import workspace_snapshot

        self.flow.initialize()
        self.flow.start_implementation()
        self.flow.drive("--complete", "IMPLEMENT", "--verify-local", *self.flow.budgets, code=0)
        current = workspace_snapshot(self.fixture.project)
        with checkout_execution(current) as (shared, _):
            directory = shared[0].path.parent
        real = verification_plan.impact

        def replace_coordinator(*args):
            result = real(*args)
            directory.rename(directory.with_name("displaced"))
            with checkout_execution(current) as (other, _):
                set_pending(other, {"task": "other", "store": [1, 2], "id": "test", "kind": "interactive"})
            return result

        with patch.object(verification_plan, "impact", side_effect=replace_coordinator):
            result = self.fixture.task("verification-plan", "--base", current.head, code=2)
        self.assertEqual(result["outcome"], "BLOCKED")
        self.assertIn("directory was replaced", result["reason"])

    def test_exact_commit_ignores_replace_refs_and_does_not_run_clean_filters(self):
        import subprocess
        from core.quality.fingerprint import workspace_snapshot

        project = self.fixture.project
        def git(*args):
            return subprocess.check_output(["git", "-C", str(project), *args], text=True).strip()

        base = workspace_snapshot(project).head
        (project / "extra.txt").write_text("only in the second commit")
        (project / ".gitattributes").write_text("*.txt filter=probe\n")
        git("add", ".")
        git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
            "-c", "commit.gpgsign=false", "commit", "-qm", "Second commit")
        git("replace", base, git("rev-parse", "HEAD"))
        marker = self.fixture.base / "filter-ran"
        import shlex
        git("config", "filter.probe.clean", f"touch {shlex.quote(str(marker))}; cat")
        self.flow.initialize()
        report = self.fixture.task("verification-plan", "--base", base)
        self.assertIn("extra.txt", {item["path"] for item in report["impact"]["changes"]})
        self.assertFalse(marker.exists())
        invalid = self.fixture.task("verification-plan", "--base", "", code=2)
        self.assertIn("full lowercase Git commit", invalid["reason"])
