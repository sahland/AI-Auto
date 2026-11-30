---
name: aiauto-verify
description: Verify completed engineering changes against task acceptance criteria using scoped deterministic checks, actual evidence and explicit outcome reporting.
---

# AI-Auto Verification Procedure

1. Read the task acceptance criteria and applicable invariants.
2. Inspect the actual change set and identify unrelated changes.
3. Select required checks proportional to task risk.
4. Run authorized project-native verification commands.
5. Record observed results and preserve relevant evidence.
6. Classify failures before retrying.
7. Require independent verification when the task is critical.

Do not treat successful compilation as proof of functional
correctness. Do not treat skipped tests as passed.

Keep raw evidence local and avoid exposing sensitive output.
Filtering must preserve meaningful failures.

Return:
- Changed paths.
- Acceptance criteria and observed results.
- Checks performed and checks omitted.
- Remaining defects, assumptions and blockers.
- ACCEPTED, PARTIAL, BLOCKED or FAILED.

ACCEPTED requires all mandatory acceptance gates to pass.
