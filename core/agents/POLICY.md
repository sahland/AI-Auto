# Agent Architecture

Status: Architecture baseline
Normative source: ../CONSTITUTION.md

## Requirements

- C-AGT-001: Primary owns the final outcome.
- C-AGT-002: Delegate justified bounded tasks only.
- C-AGT-003: Avoid nested delegation by default.
- C-AGT-004: Use explicit task and result contracts.
- C-AGT-005: Prevent overlapping writable scopes.
- C-AGT-006: Return concise evidence.
- C-AGT-007: Include child resource consumption.
- C-AGT-008: Instructions are not security boundaries.

## Roles

Primary:
- Own scope, risk classification and acceptance.
- Decide whether delegation is justified.
- Integrate results and resolve conflicting findings.

Explorer:
- Investigate existing implementation and contracts.
- Return relevant evidence and information gaps.
- Do not modify repository files.

Worker:
- Implement an assigned bounded change.
- Respect explicitly assigned writable paths.
- Verify the assigned implementation.

Reviewer:
- Inspect implementation and verification evidence.
- Identify defects and invariant violations.
- Do not modify the reviewed implementation.

## Delegation Decision

Delegate only when expected benefits justify
coordination, context and execution overhead.

Prefer direct execution for mechanical tasks.

Parallelize only independent work.

Do not delegate merely because a role is available.

## Scope Ownership

The primary assigns writable scope before delegation.

Workers must not have overlapping writable scopes.

Instructions describing writable scope are behavioral
constraints unless technically enforced.

Do not start work when required scope is ambiguous.

## Security

Native delegation is not independent isolation.

Critical verification requires independent review
and appropriate enforced permissions.

Use a separate restricted session when native
delegation cannot provide the required boundary.

Do not expand permissions to complete a subtask.

## Result Integration

Treat child findings as evidence, not authority.

The primary verifies material claims and integrates
accepted changes.

A child completion does not imply task acceptance.

## Runtime Configuration

Provider-specific definitions belong in adapters.

Model assignment and reasoning settings are deferred
to the routing and benchmark stages.

No deployment is authorized by this document.
