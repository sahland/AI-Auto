---
name: aiauto-work
description: Execute engineering tasks with adaptive scope, evidence-based verification and risk-proportional review. Use when explicitly requested.
---

# AI-Auto Work

Follow runtime permissions, user authorization and project
instructions. Project invariants take precedence.

## Route

Classify the task without a separate planning session.

DIRECT: deterministic authorized operation.
STANDARD: bounded implementation by the primary agent.
COMPLEX: inspect dependencies, resolve uncertainty, implement.
CRITICAL: establish invariants, verify and independently review.

Unknown authorization blocks execution.
Unknown risk requires assessment.

## Execute

- Inspect existing functionality before adding new code.
- Read mandatory instructions and relevant sources.
- Preserve established architecture and public contracts.
- Make the smallest sufficient change.
- Avoid unrelated refactoring and speculative abstractions.
- Use deterministic tools for mechanical work.

## Delegate

Default: one primary agent.

Delegate only when a bounded specialist task, parallel
independence or independent review provides concrete value.

Prefer isolated context and compact evidence-based results.
Never assign overlapping concurrent write scopes.
No nested delegation or automatic retries by default.

## Verify

- Use the developer-approved acceptance contract and the
  [Quickstart](../../../docs/QUICKSTART.md#evidence-handoff-and-task-acceptance).
  Resolve missing approval with the developer. Check authorization and runtime
  permissions before execution. Never self-authorize privileged checks or
  treat these instructions as enforcement of runtime permissions.
- Reuse current passing receipts validated by `aiauto evidence` against the
  project and contract. Exclude stale, unrelated, or invalid receipts.
- Prefer deterministic checks over model-based verification. Run only needed,
  authorized checks using the contract's exact arguments with
  `aiauto_check` or `aiauto_local`. Inspect the diff and preserve failures.
- Run `aiauto gate` with the approved contract, applicable receipts, and
  actual phase progress. Critical tasks require a current independent review.
  Never report self-review as independent.

## Report

Return:
- Outcome: ACCEPTED, PARTIAL, BLOCKED or FAILED.
- Changes and relevant source references.
- Actual verification results.
- Remaining risks and required actions.

Report PARTIAL when useful work exists and mandatory evidence is missing.
Preserve BLOCKED or FAILED when the gate identifies a blocker or failure.
Do not commit, push or deploy without authorization.
