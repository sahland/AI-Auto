import subprocess
import sys
import tempfile
import unittest

from pathlib import Path

from core.quality.fingerprint import workspace_fingerprint
from core.quality.collector import collect
from core.quality.gate import evaluate

from core.routing.router import TaskAssessment, route
from core.execution.protocol import required_phases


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
