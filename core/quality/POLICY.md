# Quality and Security Policy

Status: Initial implementation
Normative source: ../CONSTITUTION.md

## Quality Requirements

- C-QLT-001: Risk-proportional acceptance criteria.
- C-QLT-002: Deterministic verification.
- C-QLT-003: Preserve verification evidence.
- C-QLT-004: Never fabricate test results.
- C-QLT-005: Distinguish facts from assumptions.
- C-QLT-006: Independent critical verification.
- C-QLT-007: Report unresolved limitations.
- C-QLT-008: Completion is not acceptance.

## Security Requirements

- C-SEC-001: Apply least privilege.
- C-SEC-002: Do not weaken sandbox restrictions.
- C-SEC-003: Use enforced isolation where required.
- C-SEC-004: Validate generated configuration.
- C-SEC-005: Verify effective security settings.
- C-SEC-006: Never commit credentials.
- C-SEC-007: Enable necessary integrations only.
- C-SEC-008: Preserve authorization boundaries.
- C-SEC-009: Establish the authority of procedures.
- C-SEC-010: Make configuration changes reversible.

## Acceptance Contract

ACCEPTED requires:
- Ready route.
- All mandatory phases completed.
- No unresolved blockers.
- Non-empty mandatory check inventory.
- Current passing evidence for every mandatory check.
- Current independent review when required.
- No unresolved material review findings.

Duplicate and unexpected evidence is rejected.

The mandatory check inventory must be established
before acceptance and must not be weakened merely
to obtain a successful result.

## Evidence Freshness

Bind verification and review evidence to the
relevant implementation state.

A state identifier uses a SHA-256 representation.

Runtime adapters must establish the actual state
identity, including relevant uncommitted changes.

The gate validates identifier equality only.

Material changes invalidate affected evidence.

## Independent Review

The reviewer must be independent of the implementer.

Different declared identifiers alone do not establish
actual independence.

Required permissions must be technically enforced
and verified by the runtime integration.

## Outcome Resolution

Unresolved prerequisite or authorization blockers
produce BLOCKED.

Failed current evidence with exhausted recovery
produces FAILED.

Incomplete acceptance produces PARTIAL when useful
work exists, otherwise BLOCKED.

ACCEPTED is possible only when no mandatory
conditions remain unsatisfied.

## Enforcement Boundary

This module evaluates declared evidence.

It does not authenticate evidence, execute checks,
verify actual identities, establish authorization,
compute implementation fingerprints or enforce sandbox
permissions.

Production acceptance requires trusted evidence
collection and validated runtime integration.

Do not present this policy evaluator as a complete
security boundary.
