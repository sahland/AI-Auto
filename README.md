# AI-Auto

Status: Experimental
Version: 0.1.0-alpha

## Mission

Build a model-agnostic engineering system that minimizes
the total cost of verified software delivery without
compromising correctness, security or maintainability.

## Objectives

- Reduce unnecessary context and token consumption.
- Maximize useful agent work per execution.
- Delegate tasks only when delegation provides measurable value.
- Prefer deterministic tools over model reasoning where possible.
- Preserve project knowledge across sessions.
- Enforce explicit permissions and engineering boundaries.
- Measure quality, cost, latency and regression rates.

## Principles

1. Evidence before assumptions.
2. Quality before superficial token savings.
3. Minimal sufficient context.
4. Minimal sufficient reasoning.
5. Minimal sufficient delegation.
6. Deterministic verification.
7. Explicit ownership and permissions.
8. Model and provider independence.
9. Incremental and reversible changes.
10. No complexity without measurable value.

## Initial Target Environment

- macOS / ARM64
- Codex Desktop
- Swiftly
- FullBuy

Other agent runtimes may be supported through adapters.

## Development Method

Research -> Decision -> Implementation -> Verification -> Evaluation

No production configuration is modified before its
behavior, risks and rollback strategy are understood.

## Non-goals

- Building another vibe-coding framework.
- Maximizing the number of agents.
- Replacing deterministic engineering tools with AI.
- Introducing infrastructure without demonstrated need.
- Trading software quality for lower token consumption.

## Current Stage

Stage 01 - Research Foundation
