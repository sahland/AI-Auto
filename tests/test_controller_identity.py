import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import aiauto


class ControllerIdentityTests(unittest.TestCase):
    def test_isolated_runtime_and_expected_commit(self):
        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            dev, runtime = base / "development", base / "runtime"
            dev.mkdir()

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", str(dev), "-c", "core.hooksPath=/dev/null", *args],
                    stderr=subprocess.PIPE, text=True,
                ).strip()

            git("init", "-q")
            (dev / "controller.py").write_text("accepted\n")
            (dev / ".gitignore").write_text("platform.py\n")
            git("add", "controller.py", ".gitignore")
            git("-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
                "-c", "commit.gpgsign=false", "commit", "-qm", "Fixture")
            accepted = git("rev-parse", "HEAD")
            git("worktree", "add", "--detach", str(runtime), accepted)

            with patch.object(aiauto, "inspect_runtime", return_value={"compatibility": "TESTED_VERSION"}):
                def report(root, expect, code):
                    with patch.object(aiauto, "ROOT", root), redirect_stdout(StringIO()) as output:
                        self.assertEqual(aiauto.doctor(expect), code)
                    return json.loads(output.getvalue())["controller"]

                initial = report(runtime, accepted, 0)
                self.assertEqual(initial["root"], str(runtime))
                self.assertEqual(initial["commit"], accepted)
                self.assertTrue(initial["detached"])
                self.assertIsNone(initial["branch"])
                self.assertTrue(initial["git_clean"])
                self.assertEqual(initial["comparison"], "MATCH")

                git("switch", "-c", "fixture-change")
                (dev / "controller.py").write_text("development only\n")
                info = report(dev, accepted, 0)
                self.assertEqual(info["branch"], "fixture-change")
                self.assertFalse(info["git_clean"])
                self.assertEqual(report(runtime, accepted, 0), initial)
                self.assertEqual((runtime / "controller.py").read_text(), "accepted\n")
                (runtime / "platform.py").write_text("origin = 'ignored fixture module'\n")
                imported = subprocess.check_output(
                    [sys.executable, "-B", "-c", "import platform; print(platform.origin)"],
                    cwd=runtime, text=True,
                )
                self.assertEqual(imported.strip(), "ignored fixture module")
                observed = report(runtime, accepted, 0)
                self.assertTrue(observed["git_clean"])
                self.assertEqual(observed["runtime_observations"]["ignored_paths"], ["platform.py"])


                mismatch = report(runtime, "0" * 40, 2)
                self.assertEqual(mismatch["comparison"], "MISMATCH")
                self.assertEqual(mismatch["expected_commit"], "0" * 40)
                (runtime / "untracked.py").write_text("local\n")
                self.assertFalse(report(runtime, accepted, 0)["git_clean"])

    def test_managed_pointer_replacement_preserves_fixture_stores(self):
        from adapters.codex import deployment
        from core.quality.fingerprint import workspace_fingerprint
        from experiments.task_lifecycle_smoke import cli, smoke

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary).resolve()
            smoke(base)
            project = base / "project"
            memory = base / "memory"
            command = ("memory", "--project", project, "--store", memory)
            candidate = json.loads(cli("aiauto", *command, "candidate", "fixture",
                                       "--category", "invariant", "--scope", ".",
                                       "--statement", "Stable API", "--source", "api.txt").stdout)
            cli("aiauto", *command, "approve", "fixture", "--approved-by", "fixture",
                "--expect", candidate["candidate_sha256"])

            stores = (base / "task-store", memory)

            def stored_bytes():
                return {path: path.read_bytes() for store in stores
                        for path in store.rglob("*") if path.is_file()}

            original_store_bytes = stored_bytes()
            self.assertTrue(original_store_bytes)
            deployment.install_work(project)
            original = workspace_fingerprint(project)
            stable = base / "stable"
            skill = Path("core/skills/aiauto-work/SKILL.md")
            (stable / skill).parent.mkdir(parents=True)
            (stable / skill).write_bytes((aiauto.ROOT / skill).read_bytes())
            with patch.object(deployment, "ROOT", stable):
                with self.assertRaisesRegex(ValueError, "--replace"):
                    deployment.install_work(project)
                self.assertEqual(deployment.install_work(project, replace=True)["status"], "REPLACED")
                self.assertEqual(deployment.install_work(project)["status"], "ALREADY_INSTALLED")
            pointer = project / ".agents/skills/aiauto-work/controller-root"
            self.assertEqual(pointer.read_text(), str(stable) + "\n")
            self.assertNotEqual(workspace_fingerprint(project), original)
            self.assertEqual(stored_bytes(), original_store_bytes)
            self.assertEqual(deployment.install_work(project, replace=True)["status"], "REPLACED")
            self.assertEqual(workspace_fingerprint(project), original)
            self.assertEqual(stored_bytes(), original_store_bytes)
