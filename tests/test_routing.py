import re
import tomllib
import unittest
from pathlib import Path
from itertools import product

from core.routing.router import TaskAssessment, route

ROOT = Path(__file__).resolve().parents[1]


class RoutingTests(unittest.TestCase):

    def test_deterministic_direct(self):
        result = route(TaskAssessment(
            "verified", "ordinary", "mechanical", True
        ))

        self.assertEqual(result.mode, "DIRECT")
        self.assertEqual(result.profile, "deterministic")
        self.assertEqual(result.delegation, "none")

    def test_model_assisted_direct(self):
        result = route(TaskAssessment(
            "verified", "ordinary", "mechanical"
        ))

        self.assertEqual(result.mode, "DIRECT")
        self.assertEqual(result.profile, "economy")

    def test_standard(self):
        result = route(TaskAssessment(
            "verified", "ordinary", "bounded"
        ))

        self.assertEqual(result.mode, "STANDARD")
        self.assertEqual(result.profile, "balanced")

    def test_complex(self):
        result = route(TaskAssessment(
            "verified", "ordinary", "complex"
        ))

        self.assertEqual(result.mode, "COMPLEX")

    def test_unknown_complexity(self):
        result = route(TaskAssessment(
            "verified", "ordinary", "unknown"
        ))

        self.assertEqual(result.mode, "COMPLEX")

    def test_critical_overrides_complexity(self):
        for complexity in (
            "mechanical", "bounded", "complex", "unknown"
        ):
            with self.subTest(complexity=complexity):
                result = route(TaskAssessment(
                    "verified", "critical", complexity, True
                ))

                self.assertEqual(result.mode, "CRITICAL")
                self.assertEqual(result.profile, "critical")
                self.assertTrue(result.independent_review)

    def test_unknown_risk(self):
        result = route(TaskAssessment(
            "verified", "unknown", "mechanical"
        ))

        self.assertEqual(
            result.status, "ASSESSMENT_REQUIRED"
        )
        self.assertIsNone(result.profile)

    def test_authorization_precedes_risk(self):
        for authority in ("unknown", "denied"):
            for risk in ("ordinary", "critical", "unknown"):
                with self.subTest(authority=authority, risk=risk):
                    result = route(TaskAssessment(
                        authority, risk, "bounded"
                    ))

                    self.assertEqual(result.status, "BLOCKED")
                    self.assertIsNone(result.profile)

    def test_invalid_input(self):
        invalid = [
            TaskAssessment("invalid", "ordinary", "bounded"),
            TaskAssessment("verified", "invalid", "bounded"),
            TaskAssessment("verified", "ordinary", "invalid"),
            TaskAssessment("verified", "ordinary", "bounded", 1),
        ]

        for task in invalid:
            with self.subTest(task=task):
                with self.assertRaises(ValueError):
                    route(task)

    def test_model_registry_coverage(self):
        path = (
            ROOT / "adapters/codex/routing/model_candidates.toml"
        )

        registry = tomllib.loads(
            path.read_text(encoding="utf-8")
        )

        self.assertEqual(registry["status"], "unverified")

        profiles = registry["profiles"]

        for risk, complexity, deterministic in product(
            ("ordinary", "critical", "unknown"),
            ("mechanical", "bounded", "complex", "unknown"),
            (False, True),
        ):
            result = route(TaskAssessment(
                "verified", risk, complexity, deterministic
            ))

            if result.status == "READY":
                self.assertIn(result.profile, profiles)
            else:
                self.assertIsNone(result.profile)

        self.assertFalse(
            profiles["deterministic"]["uses_model"]
        )

        for name, profile in profiles.items():
            if profile["uses_model"]:
                self.assertTrue(profile["model"])
                self.assertIn(
                    profile["reasoning_effort"],
                    {"low", "medium", "high"},
                )

        self.assertIn("independent_review", profiles)
        self.assertIn("escalation", profiles)

    def test_constitution_references(self):
        constitution = (
            ROOT / "core/CONSTITUTION.md"
        ).read_text(encoding="utf-8")

        policy = (
            ROOT / "core/routing/POLICY.md"
        ).read_text(encoding="utf-8")

        normative = set(re.findall(
            r"^(C-MOD-\d{3}):",
            constitution,
            re.MULTILINE,
        ))

        references = set(re.findall(
            r"\bC-MOD-\d{3}\b",
            policy,
        ))

        self.assertTrue(normative)
        self.assertEqual(normative, references)


if __name__ == "__main__":
    unittest.main()
