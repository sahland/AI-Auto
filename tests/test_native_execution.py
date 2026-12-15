import os
import signal
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

from core.platform_support import WINDOWS
from adapters.codex.execution import (
    build_command,
    execute,
    isolated_environment,
)


class NativeExecutionTests(unittest.TestCase):

    def command(self, profile):
        return build_command(
            Path("/synthetic/codex"),
            Path("/synthetic/project"),
            profile,
            Path("/synthetic/result.txt"),
        )

    def test_standard_profile(self):
        command = self.command("balanced")

        self.assertIn("gpt-6.2-sol", command)
        self.assertIn(
            'model_reasoning_effort="low"',
            command,
        )
        self.assertIn("workspace-write", command)

    def test_critical_profile(self):
        command = self.command("critical")

        self.assertIn(
            'model_reasoning_effort="high"',
            command,
        )

    def test_review_read_only(self):
        command = self.command("independent_review")

        self.assertIn("read-only", command)
        self.assertNotIn("workspace-write", command)

    def test_safe_arguments(self):
        command = self.command("balanced")

        for required in (
            "--no-daemon",
            "--strict-config",
            "--ask-for-approval",
            "never",
            "--json",
        ):
            self.assertIn(required, command)

        for forbidden in (
            "--trust",
            "--ignore-rules",
            "danger-full-access",
            "--dangerously-bypass-approvals-and-sandbox",
        ):
            self.assertNotIn(forbidden, command)

        self.assertEqual(command[-1], "-")

    def test_deterministic_profile_rejected(self):
        with self.assertRaises(ValueError):
            self.command("deterministic")

    def test_unknown_profile_rejected(self):
        with self.assertRaises(ValueError):
            self.command("unknown")

    def test_inference_requires_consent(self):
        with self.assertRaises(PermissionError):
            execute(None, None, None, None, None)

    def test_real_home_rejected(self):
        with self.assertRaises(ValueError):
            isolated_environment(Path.home())

    def test_dedicated_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            (home / ".codex").mkdir()

            env = isolated_environment(home)

            self.assertEqual(env["HOME"], str(home))
            self.assertEqual(
                env["CODEX_HOME"],
                str(home / ".codex"),
            )

            self.assertNotIn("OPENAI_API_KEY", env)

    @unittest.skipIf(WINDOWS, "POSIX SIGHUP process-group signaling; Windows cancellation is verified in qualify-windows.ps1")
    def test_signal_after_real_process_creation_reaps_child_and_restores_handlers(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                home = root / "dedicated"
                (home / ".codex").mkdir(parents=True)
                project = root / "project"
                project.mkdir()
                subprocess.run(["git", "init", "-q", str(project)], check=True)
                children = []
                popen = subprocess.Popen
                killpg = os.killpg
                previous = {item: signal.getsignal(item)
                            for item in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}

                def spawn(*args, **kwargs):
                    child = popen(*args, **kwargs)
                    if kwargs.get("start_new_session"):
                        children.append(child)
                        # Deliver the signal after the OS child exists and before
                        # its handle is assigned in the real native adapter.
                        signal.raise_signal(sig)
                    return child

                def cleanup(pid, signum):
                    if children and pid == children[0].pid:
                        signal.raise_signal(signal.SIGTERM)
                    return killpg(pid, signum)

                with (patch("adapters.codex.execution.resolve_binary", return_value=sys.executable),
                      patch("adapters.codex.execution.build_command",
                            return_value=[sys.executable, "-c", "import time; time.sleep(60)"]),
                      patch("adapters.codex.execution.subprocess.Popen", side_effect=spawn),
                      patch("adapters.codex.execution.os.killpg", side_effect=cleanup)):
                    with self.assertRaises(KeyboardInterrupt):
                        execute(project, "balanced", "Synthetic", home, root / "run",
                                allow_inference=True)
                self.assertEqual(len(children), 1)
                self.assertEqual(children[0].returncode, -signal.SIGKILL)
                for item, handler in previous.items():
                    self.assertEqual(signal.getsignal(item), handler)

    @unittest.skipIf(WINDOWS, "POSIX SIGKILL process-group reaping; Windows Job Object timeout is verified in qualify-windows.ps1")
    def test_native_timeout_terminates_and_reaps_local_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            home = root / "dedicated"
            (home / ".codex").mkdir(parents=True)
            project = root / "project"
            project.mkdir()
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            with (patch("adapters.codex.execution.resolve_binary", return_value=sys.executable),
                  patch("adapters.codex.execution.build_command",
                        return_value=[sys.executable, "-c", "import time; time.sleep(60)"])):
                result = execute(project, "balanced", "Synthetic", home, root / "run",
                                 allow_inference=True, timeout=1)
            self.assertEqual(result.status, "TIMEOUT")
            self.assertEqual(result.exit_code, -signal.SIGKILL)


if __name__ == "__main__":
    unittest.main()
