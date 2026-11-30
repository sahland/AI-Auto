import re
import unittest

from dataclasses import replace
from pathlib import Path

from core.routing.router import TaskAssessment, route
from core.execution.protocol import required_phases
from core.quality.gate import Evidence, Review, evaluate


ROOT = Path(__file__).resolve().parents[1]

STATE = "a" * 64
STALE = "b" * 64


class QualityGateTests(unittest.TestCase):

    def setUp(self):
        self.standard = route(TaskAssessment(
            "verified", "ordinary", "bounded"
        ))

        self.critical = route(TaskAssessment(
            "verified", "critical", "bounded"
        ))

        self.evidence = Evidence(
            "tests", "PASS", STATE, "test-report"
        )

        self.review = Review(
            "reviewer", "PASS", STATE, "review-report"
        )

    def decide(self, selected=None, **overrides):
        selected = selected or self.standard

        parameters = {
            "route": selected,
            "completed": required_phases(selected),
            "required_checks": ("tests",),
            "evidence": (self.evidence,),
            "state_id": STATE,
            "implementer_id": "worker",
            "useful_work": True,
        }

        parameters.update(overrides)

        return evaluate(**parameters)

    def test_accepted(self):
        result = self.decide()

        self.assertEqual(result.outcome, "ACCEPTED")
        self.assertEqual(result.reasons, ())

    def test_missing_evidence(self):
        result = self.decide(evidence=())

        self.assertEqual(result.outcome, "PARTIAL")

    def test_skipped_check(self):
        item = replace(self.evidence, status="SKIPPED")

        self.assertNotEqual(
            self.decide(evidence=(item,)).outcome,
            "ACCEPTED",
        )

    def test_failure_and_recovery(self):
        item = replace(self.evidence, status="FAIL")

        self.assertEqual(
            self.decide(evidence=(item,)).outcome,
            "PARTIAL",
        )

        self.assertEqual(
            self.decide(
                evidence=(item,),
                recovery_exhausted=True,
            ).outcome,
            "FAILED",
        )

    def test_stale_evidence(self):
        item = replace(self.evidence, state_id=STALE)

        result = self.decide(evidence=(item,))

        self.assertEqual(result.outcome, "PARTIAL")
        self.assertIn("Stale evidence: tests", result.reasons)

    def test_incomplete_phases(self):
        result = self.decide(completed=("INSPECT",))

        self.assertEqual(result.outcome, "PARTIAL")

    def test_blockers(self):
        result = self.decide(blockers=("Authorization conflict",))

        self.assertEqual(result.outcome, "BLOCKED")

    def test_no_useful_work(self):
        result = self.decide(
            evidence=(),
            useful_work=False,
        )

        self.assertEqual(result.outcome, "BLOCKED")

    def test_critical_requires_review(self):
        result = self.decide(self.critical)

        self.assertNotEqual(result.outcome, "ACCEPTED")

    def test_critical_acceptance(self):
        result = self.decide(
            self.critical,
            review=self.review,
        )

        self.assertEqual(result.outcome, "ACCEPTED")

    def test_invalid_review(self):
        cases = (
            replace(self.review, reviewer_id="worker"),
            replace(self.review, state_id=STALE),
            replace(self.review, status="FAIL"),
            replace(self.review, status="SKIPPED"),
            replace(
                self.review,
                unresolved_findings=("Authorization bypass",),
            ),
        )

        for review in cases:
            with self.subTest(review=review):
                result = self.decide(
                    self.critical,
                    review=review,
                )

                self.assertNotEqual(
                    result.outcome, "ACCEPTED"
                )

    def test_invalid_contract(self):
        cases = (
            {"required_checks": ()},
            {"required_checks": ("tests", "tests")},
            {"evidence": (self.evidence, self.evidence)},
            {"state_id": "invalid"},
            {"implementer_id": ""},
            {"useful_work": 1},
            {"recovery_exhausted": 1},
            {"blockers": ["invalid collection"]},
            {"evidence": (
                replace(self.evidence, check_id="unknown"),
            )},
            {"evidence": (
                replace(self.evidence, status="UNKNOWN"),
            )},
            {"evidence": (
                replace(self.evidence, reference=""),
            )},
        )

        for overrides in cases:
            with self.subTest(overrides=overrides):
                with self.assertRaises(ValueError):
                    self.decide(**overrides)

    def test_non_ready_route(self):
        blocked = route(TaskAssessment(
            "unknown", "ordinary", "bounded"
        ))

        result = self.decide(
            route=blocked,
            completed=(),
        )

        self.assertEqual(result.outcome, "BLOCKED")

    def test_constitution_references(self):
        constitution = (
            ROOT / "core/CONSTITUTION.md"
        ).read_text(encoding="utf-8")

        policy = (
            ROOT / "core/quality/POLICY.md"
        ).read_text(encoding="utf-8")

        normative = set(re.findall(
            r"^(C-(?:QLT|SEC)-\d{3}):",
            constitution,
            re.MULTILINE,
        ))

        references = set(re.findall(
            r"\bC-(?:QLT|SEC)-\d{3}\b",
            policy,
        ))

        self.assertEqual(len(normative), 18)
        self.assertEqual(normative, references)


if __name__ == "__main__":
    unittest.main()
