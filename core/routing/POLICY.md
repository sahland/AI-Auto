# Task and Model Routing

Status: Initial implementation

Normative source: ../CONSTITUTION.md

## Requirements

- C-MOD-001: Separate capability and reasoning.
- C-MOD-002: Prefer minimum sufficient capability.
- C-MOD-003: Classify blockers before escalating.
- C-MOD-004: Do not escalate environmental failures.
- C-MOD-005: Verify runtime-supported settings.
- C-MOD-006: Base production routing on measured outcomes.
- C-MOD-007: Avoid unverified performance claims.

## Classification

Inputs:
- Authorization status.
- Task risk.
- Implementation complexity.
- Deterministic execution feasibility.

Authorization must be established before execution.

Unknown risk requires assessment.
Critical risk overrides implementation complexity.
Unknown complexity requires a complex execution strategy.

The router does not grant permissions.
READY is a routing decision, not execution authorization.

## Execution Modes

DIRECT:
- Mechanical bounded work.
- No delegation.
- Prefer deterministic tools.

STANDARD:
- Ordinary bounded engineering work.
- Targeted inspection and verification.
- Conditional delegation.

COMPLEX:
- Significant dependencies or uncertainty.
- Explicit planning and bounded execution.
- Conditional delegation.

CRITICAL:
- Security-sensitive or high-impact work.
- Explicit invariants and acceptance criteria.
- Independent verification.
- Enforced permissions where required.

## Escalation

Classify the blocker before increasing model capability.

- Missing information: retrieve relevant context.
- Environment failure: resolve the prerequisite.
- Permission failure: stop or obtain authorization.
- Requirement conflict: resolve the conflict.
- Capability failure: consider stronger reasoning or model.

Escalation must not expand authorized scope.

## Runtime Integration

Abstract profiles are provider-independent.

Concrete model assignments belong in runtime adapters.

All initial assignments are benchmark candidates.

Do not automatically execute unverified profiles.

No model inference or runtime installation is authorized
by this policy alone.
