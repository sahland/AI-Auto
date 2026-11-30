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

- Run relevant deterministic checks.
- Inspect the resulting diff and unintended changes.
- Preserve failures and distinguish unexecuted checks.
- Require fresh evidence for acceptance.
- For critical changes, require independent review.
- Review high-risk design decisions before implementation.
- Instructions do not enforce sandbox permissions.

Never claim independent review when only self-review occurred.

## Report

Return:
- Outcome: ACCEPTED, PARTIAL, BLOCKED or FAILED.
- Changes and relevant source references.
- Actual verification results.
- Remaining risks and required actions.

Missing mandatory evidence prevents acceptance.
Do not commit, push or deploy without authorization.
