# Execution Protocol

Version: 0.1.0
Status: Initial implementation
Normative source: ../CONSTITUTION.md

## Applicable Requirements

- C-ENG-001: Inspect existing implementation.
- C-ENG-002: Prefer smallest sufficient change.
- C-ENG-006: Use deterministic tools.
- C-ENG-007: Prefer native runtime capabilities.
- C-AGT-001: Primary owns the final outcome.
- C-QLT-001: Risk-proportional acceptance criteria.
- C-QLT-002: Deterministic verification.
- C-QLT-006: Independent critical verification.
- C-QLT-008: Completion is not acceptance.
- C-REC-001: Classify failures before retrying.
- C-REC-002: Bound retries and exploration.
- C-REC-003: Preserve recoverable task state.

## Preconditions

Establish authorized scope and task risk.
Classify the task using the routing policy.
Define observable acceptance criteria.

A READY route does not independently establish
authorization or effective runtime permissions.

## Mandatory Phases

DIRECT:
- EXECUTE
- VERIFY

STANDARD:
- INSPECT
- IMPLEMENT
- VERIFY

COMPLEX:
- INSPECT
- PLAN
- IMPLEMENT
- VERIFY

CRITICAL:
- INSPECT
- PLAN
- IMPLEMENT
- VERIFY
- REVIEW

## Phase Responsibilities

INSPECT:
- Identify applicable instructions and existing code.
- Retrieve relevant authoritative contracts.

PLAN:
- Define bounded implementation and verification.
- Identify dependencies and protected areas.
- Justify delegation when required.

EXECUTE / IMPLEMENT:
- Perform the authorized task.
- Preserve user work and project invariants.

VERIFY:
- Execute required deterministic checks.
- Preserve actual verification evidence.
- Use aiauto-verify when appropriate.

REVIEW:
- Obtain independent verification.
- Enforce required reviewer permissions.
- Use aiauto-critical-review.

## Delegation

Delegation is conditional, never implied by phase count.

The primary remains responsible for scope, integration
and final acceptance.

## Recovery

Classify blockers before retrying.
Do not automatically repeat unchanged failed operations.

Use aiauto-recover when task state becomes uncertain.

Invalidate affected verification and review evidence
after material changes.

Reassess the route when risk or scope changes.

Do not silently downgrade a critical task.

Stop at unresolved authorization or safety blockers.

## Acceptance

Completing all protocol phases makes the task eligible
for evaluation by the acceptance gate.

It does not mean the task is accepted.

Acceptance must depend on actual mandatory checks,
required independent review and unresolved blockers.

## Implementation Boundary

The deterministic protocol validates phase sequence only.

It does not verify evidence authenticity, perform actions,
enforce sandbox permissions or launch model sessions.

Native runtime execution remains the responsibility
of the runtime adapter.
