import tempfile
import unittest

from pathlib import Path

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


if __name__ == "__main__":
    unittest.main()
