# Delegated Task Contract

ID: <parent-task/subtask>
Role: <explorer | worker | reviewer>
Objective: <bounded observable outcome>
Baseline: <commit and relevant working tree state>

## Scope
- Read: <relevant paths>
- Write: <explicit paths or none>
- Excluded: <protected areas>

## Constraints
- <required invariants>
- <applicable project instructions>

## Context
- <necessary reference>

## Acceptance
- <required result>
- <required verification>

## Limits
- No nested delegation by default.
- No implicit permission expansion.
- Stop at authorization or safety blockers.
- Return the delegated result contract.
