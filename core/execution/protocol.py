"""Provider-independent execution protocol."""

from dataclasses import dataclass

from core.routing.router import Route


PROTOCOLS = {
    "DIRECT": (
        "EXECUTE",
        "VERIFY",
    ),
    "STANDARD": (
        "INSPECT",
        "IMPLEMENT",
        "VERIFY",
    ),
    "COMPLEX": (
        "INSPECT",
        "PLAN",
        "IMPLEMENT",
        "VERIFY",
    ),
    "CRITICAL": (
        "INSPECT",
        "PLAN",
        "IMPLEMENT",
        "VERIFY",
        "REVIEW",
    ),
}


@dataclass(frozen=True)
class Progress:
    required: tuple[str, ...]
    completed: tuple[str, ...]
    next_phase: str | None
    gate_ready: bool


def required_phases(route: Route) -> tuple[str, ...]:
    """Return the mandatory phases of a valid route."""

    if route.status != "READY":
        raise ValueError("Route is not ready")

    if route.mode not in PROTOCOLS:
        raise ValueError("Unknown execution mode")

    expected_review = route.mode == "CRITICAL"

    if route.independent_review != expected_review:
        raise ValueError("Inconsistent review requirement")

    return PROTOCOLS[route.mode]


def progress(
    route: Route,
    completed: tuple[str, ...] = (),
) -> Progress:
    """Validate a declared phase-completion prefix."""

    required = required_phases(route)

    if not isinstance(completed, tuple):
        raise ValueError("Completed phases must be a tuple")

    if len(completed) > len(required):
        raise ValueError("Too many completed phases")

    if completed != required[:len(completed)]:
        raise ValueError("Invalid phase sequence")

    gate_ready = len(completed) == len(required)

    next_phase = (
        None if gate_ready else required[len(completed)]
    )

    return Progress(
        required=required,
        completed=completed,
        next_phase=next_phase,
        gate_ready=gate_ready,
    )
