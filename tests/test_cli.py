import json
import subprocess
import sys
import unittest

from pathlib import Path
from unittest.mock import patch

from aiauto import build_plan
from core.routing.router import TaskAssessment
from adapters.codex.runtime import (
    TESTED_VERSION,
    inspect_runtime,
)


ROOT = Path(__file__).resolve().parents[1]


class IntegrationTests(unittest.TestCase):

    def test_direct_plan(self):
        result = build_plan(TaskAssessment(
            "verified", "ordinary", "mechanical", True
        ))

        self.assertEqual(result["route"]["mode"], "DIRECT")
        self.assertFalse(result["execution_allowed"])
        self.assertFalse(
            result["candidate_profile"]["uses_model"]
        )
        self.assertEqual(
            result["required_phases"],
            ["EXECUTE", "VERIFY"],
        )

    def test_standard_plan(self):
        result = build_plan(TaskAssessment(
            "verified", "ordinary", "bounded"
        ))

        self.assertEqual(
            result["candidate_profile"]["name"],
            "balanced",
        )
        self.assertFalse(result["execution_allowed"])

    def test_critical_plan(self):
        result = build_plan(TaskAssessment(
            "verified", "critical", "mechanical"
        ))

        self.assertEqual(
            result["route"]["mode"], "CRITICAL"
        )
        self.assertIn("REVIEW", result["required_phases"])
        self.assertIsNotNone(
            result["independent_review_candidate"]
        )
        self.assertFalse(result["execution_allowed"])

    def test_blocked_plan(self):
        result = build_plan(TaskAssessment(
            "denied", "critical", "bounded"
        ))

        self.assertEqual(
            result["route"]["status"], "BLOCKED"
        )
        self.assertIsNone(result["candidate_profile"])
        self.assertEqual(result["required_phases"], [])
        self.assertFalse(result["execution_allowed"])

    def test_unknown_risk(self):
        result = build_plan(TaskAssessment(
            "verified", "unknown", "mechanical"
        ))

        self.assertEqual(
            result["route"]["status"],
            "ASSESSMENT_REQUIRED",
        )
        self.assertIsNone(result["candidate_profile"])

    def test_runtime_version(self):
        with (
            patch(
                "adapters.codex.runtime.resolve_binary",
                return_value=Path("/synthetic/codex"),
            ),
            patch(
                "adapters.codex.runtime.subprocess.run"
            ) as run,
        ):
            run.return_value.stdout = (
                f"codex-cli {TESTED_VERSION}\n"
            )

            result = inspect_runtime()

        self.assertEqual(
            result["compatibility"], "TESTED_VERSION"
        )

    def test_unknown_runtime_version(self):
        with (
            patch(
                "adapters.codex.runtime.resolve_binary",
                return_value=Path("/synthetic/codex"),
            ),
            patch(
                "adapters.codex.runtime.subprocess.run"
            ) as run,
        ):
            run.return_value.stdout = "codex-cli 999.0.0\n"

            result = inspect_runtime()

        self.assertEqual(
            result["compatibility"], "UNVERIFIED_VERSION"
        )

    def test_cli_route(self):
        result = subprocess.run(
            [
                sys.executable, "-m", "aiauto", "route",
                "--authorization", "verified",
                "--risk", "ordinary",
                "--complexity", "bounded",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )

        plan = json.loads(result.stdout)

        self.assertEqual(plan["route"]["mode"], "STANDARD")
        self.assertFalse(plan["execution_allowed"])

    def test_cli_blocked_exit(self):
        result = subprocess.run(
            [
                sys.executable, "-m", "aiauto", "route",
                "--authorization", "denied",
                "--risk", "ordinary",
                "--complexity", "bounded",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )

        self.assertEqual(result.returncode, 2)

        plan = json.loads(result.stdout)

        self.assertEqual(plan["route"]["status"], "BLOCKED")


if __name__ == "__main__":
    unittest.main()
