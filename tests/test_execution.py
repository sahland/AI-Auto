import re
import unittest
from dataclasses import replace
from pathlib import Path

from core.routing.router import TaskAssessment, route
from core.execution.protocol import (
    required_phases,
    progress,
)

ROOT = Path(__file__).resolve().parents[1]


def make_route(complexity, risk="ordinary"):
    return route(TaskAssessment(
        "verified", risk, complexity
    ))


class ExecutionProtocolTests(unittest.TestCase):

    def test_direct(self):
        self.assertEqual(
            required_phases(make_route("mechanical")),
            ("EXECUTE", "VERIFY"),
        )

    def test_standard(self):
        self.assertEqual(
            required_phases(make_route("bounded")),
            ("INSPECT", "IMPLEMENT", "VERIFY"),
        )

    def test_complex(self):
        self.assertEqual(
            required_phases(make_route("complex")),
            ("INSPECT", "PLAN", "IMPLEMENT", "VERIFY"),
        )

    def test_critical_requires_review(self):
        result = make_route("mechanical", "critical")

        self.assertEqual(
            required_phases(result),
            (
                "INSPECT",
                "PLAN",
                "IMPLEMENT",
                "VERIFY",
                "REVIEW",
            ),
        )

        state = progress(
            result,
            ("INSPECT", "PLAN", "IMPLEMENT", "VERIFY"),
        )

        self.assertFalse(state.gate_ready)
        self.assertEqual(state.next_phase, "REVIEW")

    def test_all_valid_progress_prefixes(self):
        routes = (
            make_route("mechanical"),
            make_route("bounded"),
            make_route("complex"),
            make_route("mechanical", "critical"),
        )

        for result in routes:
            phases = required_phases(result)

            for count in range(len(phases) + 1):
                with self.subTest(
                    mode=result.mode,
                    completed=count,
                ):
                    state = progress(
                        result, phases[:count]
                    )

                    self.assertEqual(
                        state.gate_ready,
                        count == len(phases),
                    )

                    expected = (
                        None if count == len(phases)
                        else phases[count]
                    )

                    self.assertEqual(
                        state.next_phase, expected
                    )

    def test_invalid_phase_sequences(self):
        result = make_route("bounded")

        invalid = (
            ("IMPLEMENT",),
            ("INSPECT", "VERIFY"),
            ("INSPECT", "INSPECT"),
            ("INSPECT", "IMPLEMENT", "VERIFY", "REVIEW"),
            ("UNKNOWN",),
            ["INSPECT"],
        )

        for completed in invalid:
            with self.subTest(completed=completed):
                with self.assertRaises(ValueError):
                    progress(result, completed)

    def test_non_ready_routes(self):
        blocked = route(TaskAssessment(
            "unknown", "ordinary", "bounded"
        ))

        assessment = route(TaskAssessment(
            "verified", "unknown", "bounded"
        ))

        for result in (blocked, assessment):
            with self.assertRaises(ValueError):
                required_phases(result)

    def test_inconsistent_routes(self):
        critical = make_route("bounded", "critical")
        standard = make_route("bounded")

        invalid = (
            replace(critical, independent_review=False),
            replace(standard, independent_review=True),
            replace(standard, mode="UNKNOWN"),
        )

        for result in invalid:
            with self.assertRaises(ValueError):
                required_phases(result)

    def test_constitution_references(self):
        constitution = (
            ROOT / "core/CONSTITUTION.md"
        ).read_text(encoding="utf-8")

        policy = (
            ROOT / "core/execution/POLICY.md"
        ).read_text(encoding="utf-8")

        normative = set(re.findall(
            r"^(C-[A-Z]{3}-\d{3}):",
            constitution,
            re.MULTILINE,
        ))

        references = set(re.findall(
            r"\bC-[A-Z]{3}-\d{3}\b",
            policy,
        ))

        self.assertTrue(references)
        self.assertTrue(references <= normative)


if __name__ == "__main__":
    unittest.main()
