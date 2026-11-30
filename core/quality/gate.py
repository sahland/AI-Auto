"""Deterministic evaluation of declared acceptance evidence."""

import re
from dataclasses import dataclass

from core.routing.router import Route
from core.execution.protocol import progress


STATUSES = {"PASS", "FAIL", "SKIPPED"}


@dataclass(frozen=True)
class Evidence:
    check_id: str
    status: str
    state_id: str
    reference: str


@dataclass(frozen=True)
class Review:
    reviewer_id: str
    status: str
    state_id: str
    reference: str
    unresolved_findings: tuple[str, ...] = ()


@dataclass(frozen=True)
class Decision:
    outcome: str
    reasons: tuple[str, ...]


def nonempty(value):
    return isinstance(value, str) and bool(value.strip())


def valid_state(value):
    return (
        isinstance(value, str)
        and re.fullmatch(r"[0-9a-f]{64}", value) is not None
    )


def validate_strings(values):
    return (
        isinstance(values, tuple)
        and all(nonempty(value) for value in values)
    )


def evaluate(
    route: Route,
    completed: tuple[str, ...],
    required_checks: tuple[str, ...],
    evidence: tuple[Evidence, ...],
    state_id: str,
    implementer_id: str,
    review: Review | None = None,
    blockers: tuple[str, ...] = (),
    useful_work: bool = False,
    recovery_exhausted: bool = False,
) -> Decision:

    if not valid_state(state_id):
        raise ValueError("Invalid state identifier")

    if not nonempty(implementer_id):
        raise ValueError("Missing implementer identifier")

    if type(useful_work) is not bool:
        raise ValueError("Invalid useful_work flag")

    if type(recovery_exhausted) is not bool:
        raise ValueError("Invalid recovery flag")

    if not validate_strings(blockers):
        raise ValueError("Invalid blockers")

    if (
        not validate_strings(required_checks)
        or not required_checks
        or len(set(required_checks)) != len(required_checks)
    ):
        raise ValueError("Invalid mandatory check inventory")

    if not isinstance(evidence, tuple):
        raise ValueError("Invalid evidence collection")

    recorded = {}

    for item in evidence:
        if not isinstance(item, Evidence):
            raise ValueError("Invalid evidence item")

        if item.check_id not in required_checks:
            raise ValueError("Unexpected check identifier")

        if item.check_id in recorded:
            raise ValueError("Duplicate evidence")

        if (
            item.status not in STATUSES
            or not valid_state(item.state_id)
            or not nonempty(item.reference)
        ):
            raise ValueError("Invalid evidence fields")

        recorded[item.check_id] = item

    if review is not None:
        if not isinstance(review, Review):
            raise ValueError("Invalid review")

        if (
            review.status not in STATUSES
            or not valid_state(review.state_id)
            or not nonempty(review.reviewer_id)
            or not nonempty(review.reference)
            or not validate_strings(review.unresolved_findings)
        ):
            raise ValueError("Invalid review fields")

    if route.status != "READY":
        return Decision("BLOCKED", ("Route is not ready",))

    phase_state = progress(route, completed)

    if blockers:
        return Decision("BLOCKED", blockers)

    missing = []
    failures = []

    if not phase_state.gate_ready:
        missing.append(
            f"Incomplete phase: {phase_state.next_phase}"
        )

    for check_id in required_checks:
        item = recorded.get(check_id)

        if item is None:
            missing.append(f"Missing evidence: {check_id}")
        elif item.state_id != state_id:
            missing.append(f"Stale evidence: {check_id}")
        elif item.status == "SKIPPED":
            missing.append(f"Skipped check: {check_id}")
        elif item.status == "FAIL":
            failures.append(f"Failed check: {check_id}")

    if route.independent_review or review is not None:
        if review is None:
            missing.append("Independent review missing")

        elif review.state_id != state_id:
            missing.append("Stale review evidence")

        else:
            if review.reviewer_id == implementer_id:
                missing.append("Review independence missing")

            if review.status == "SKIPPED":
                missing.append("Review skipped")

            if review.status == "FAIL":
                failures.append("Independent review failed")

            if review.unresolved_findings:
                failures.extend(
                    f"Unresolved finding: {finding}"
                    for finding in review.unresolved_findings
                )

    reasons = tuple(failures + missing)

    if failures and recovery_exhausted:
        return Decision("FAILED", reasons)

    if reasons:
        return Decision(
            "PARTIAL" if useful_work else "BLOCKED",
            reasons,
        )

    return Decision("ACCEPTED", ())
