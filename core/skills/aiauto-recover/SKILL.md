---
name: aiauto-recover
description: Resume interrupted or compacted engineering work from verified repository state and checkpoints without repeating unnecessary exploration.
---

# AI-Auto Recovery Procedure

1. Locate the active task contract and latest available checkpoint.
2. Inspect current repository state and relevant working tree changes.
3. Revalidate task scope, authorization and critical invariants.
4. Compare actual implementation with recorded completed work.
5. Identify stale evidence, unresolved changes and blockers.
6. Retrieve only the missing information needed to continue.
7. Resume from the first necessary incomplete operation.

Treat checkpoints as claims requiring verification.

Do not overwrite user changes or reset repository state.
Do not assume historical tests remain valid after changes.
Do not reconstruct unrelated conversation history.

If recovery is ambiguous, preserve existing work and
report the information needed to proceed.

Return verified state, remaining work and the next action.
