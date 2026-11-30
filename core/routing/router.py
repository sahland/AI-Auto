"""Deterministic, provider-independent task routing."""

from dataclasses import dataclass
from typing import Literal

Authorization = Literal["verified", "unknown", "denied"]
Risk = Literal["ordinary", "critical", "unknown"]
Complexity = Literal["mechanical", "bounded", "complex", "unknown"]


@dataclass(frozen=True)
class TaskAssessment:
    authorization: Authorization
    risk: Risk
    complexity: Complexity
    deterministic: bool = False


@dataclass(frozen=True)
class Route:
    status: str
    mode: str | None
    profile: str | None
    delegation: str
    independent_review: bool
    reason: str


def route(task: TaskAssessment) -> Route:
    """Classify explicitly supplied task characteristics."""

    if task.authorization not in {
        "verified", "unknown", "denied"
    }:
        raise ValueError("Invalid authorization")

    if task.risk not in {
        "ordinary", "critical", "unknown"
    }:
        raise ValueError("Invalid risk")

    if task.complexity not in {
        "mechanical", "bounded", "complex", "unknown"
    }:
        raise ValueError("Invalid complexity")

    if type(task.deterministic) is not bool:
        raise ValueError("Invalid deterministic flag")

    if task.authorization != "verified":
        return Route(
            "BLOCKED", None, None, "none", False,
            "Authorization not established",
        )

    if task.risk == "unknown":
        return Route(
            "ASSESSMENT_REQUIRED", None, None,
            "none", False,
            "Risk must be assessed before implementation",
        )

    if task.risk == "critical":
        return Route(
            "READY", "CRITICAL", "critical",
            "conditional", True,
            "Risk overrides implementation complexity",
        )

    if task.complexity in {"complex", "unknown"}:
        return Route(
            "READY", "COMPLEX", "complex",
            "conditional", False,
            "Complexity or implementation uncertainty",
        )

    if task.complexity == "mechanical":
        profile = (
            "deterministic"
            if task.deterministic
            else "economy"
        )

        return Route(
            "READY", "DIRECT", profile,
            "none", False,
            "Bounded mechanical operation",
        )

    return Route(
        "READY", "STANDARD", "balanced",
        "conditional", False,
        "Ordinary bounded engineering task",
    )
