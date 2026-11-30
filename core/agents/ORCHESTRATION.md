# Adaptive Orchestration v0.2

Status: experimental, opt-in.
Authority: Constitution and project constraints prevail.

## Routing

Use the existing task router.
Do not start a separate planner merely to classify a task.
Unknown authorization blocks execution.
Unknown risk requires assessment.

DIRECT:
- Use deterministic execution when authorized and applicable.

STANDARD:
- One primary agent owns inspection and implementation.
- No delegation without a concrete reason.

COMPLEX:
- Identify dependencies and unresolved decisions.
- Delegate bounded research or isolated implementation.
- Keep shared architectural decisions with the primary agent.

CRITICAL:
- Establish invariants and verification requirements first.
- Require independent review before acceptance.
- Review high-risk design decisions before implementation.
- Missing mandatory evidence blocks acceptance.

## Delegation

Delegate only when isolation, parallelism, expertise,
or independent reasoning provides a concrete benefit.

Before spawning, specify:
- Objective and expected result.
- Relevant sources and allowed scope.
- Required invariants and permissions.
- Dependencies and completion criteria.

Default: at most two concurrent children.
No nested delegation by default.
No automatic retries or model escalation.
Do not duplicate active research.

## Roles

Primary: owns task decisions, integration and acceptance.
Explorer: bounded read-only investigation.
Worker: implementation within assigned scope.
Reviewer: independent read-only assessment.

Architectural reasoning is a responsibility,
not a mandatory additional agent.

Use existing model profiles as provisional candidates.
Do not assume cheaper models guarantee cheaper tasks.

## Context and handoff

Preserve mandatory instructions and security constraints.
Prefer isolated child context over full history inheritance
when supported by the native runtime.

Return established facts, source references, constraints,
unknowns and the next required action.

Use existing TASK and RESULT contracts.
Do not forward complete research transcripts by default.
Do not treat unverified summaries as authoritative facts.

## Parallelism

Parallelize only independent tasks.
Resolve shared contracts before parallel implementation.
Never assign overlapping write scopes concurrently.
Use read-only parallel research when practical.

## Verification

Run trusted deterministic checks without model inference.
Require fresh evidence for the resulting state.
For critical review, provide requirements, source and diff,
not the implementer's self-justification as evidence.

Verify actual native permissions independently.
Instructions alone do not enforce permissions.
If mandatory isolation or independent review is unavailable,
report BLOCKED or PARTIAL; do not silently downgrade.

## Optimization

Measure quality, total and uncached tokens, elapsed time,
agent launches, retries and verification overhead.

Optimize accepted outcomes, not command count.
Keep the simplest strategy that satisfies the task.
Do not claim savings without comparative evidence.
