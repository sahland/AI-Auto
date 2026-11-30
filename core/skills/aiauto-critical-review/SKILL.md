---
name: aiauto-critical-review
description: Arrange and evaluate independent verification of security-sensitive or high-impact changes against explicit invariants, acceptance evidence and authorization boundaries.
---

# AI-Auto Critical Review Procedure

1. Identify the critical invariants and affected boundaries.
2. Define the exact review scope and acceptance criteria.
3. Require a reviewer independent of the implementation.
4. Verify that reviewer permissions satisfy the required boundary.
5. Provide relevant changes, contracts and verification evidence.
6. Request actionable findings with location and consequences.
7. Resolve material defects within authorized scope.
8. Revalidate affected behavior and obtain required follow-up review.

A role instruction is not an enforced security boundary.

When technical isolation is required, use a separately
restricted session if native delegation is insufficient.

The implementer must not substitute self-review for
required independent verification.

If independent verification cannot be obtained,
report PARTIAL or BLOCKED as appropriate.

Never report ACCEPTED while a mandatory review gate
remains incomplete.
