# Stage 03 - Context Architecture

Status: Architecture baseline completed

## Deliverables

- Compact global instruction template.
- Project instruction template.
- Module instruction template.
- Project map template.
- Task contract template.
- Checkpoint template.
- Context management policy.

## Baseline Measurement

Tokenizer: o200k_base

- Constitution v0.2.0: 1767 estimated tokens.
- Global instruction candidate: 308 estimated tokens.
- Relative document size reduction: 82.57 percent.

Document size reduction is not equivalent to
measured task cost savings or behavioral equivalence.

## Decisions

- Progressive context retrieval.
- Project-specific knowledge remains project-local.
- Separate instructions, procedures and execution state.
- Preserve native context lifecycle capabilities.
- Reuse existing authoritative project documentation.
- Keep context authoring targets advisory.
- Preserve verification evidence.

## Validation

- Required component presence.
- Non-empty component checks.
- Constitutional reference validation.
- Estimated token size measurement.

## Deferred Verification

- Runtime installation and instruction assembly.
- Behavioral compliance.
- Context recovery quality.
- Actual token usage and task efficiency.
- Project-specific integration.

## Next

Stage 04 - Agent Architecture
