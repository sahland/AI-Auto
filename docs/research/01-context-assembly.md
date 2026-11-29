# Research 01 - Context Assembly

Status: Initial research verified
Runtime: Codex CLI 0.171.0-alpha.13.2

## Objective

Understand instruction discovery and context assembly
before implementing AI-Auto context policies.

## EXP-001 - Instruction Chain Discovery

Status: PASS

### Method

- Isolated temporary HOME and CODEX_HOME.
- Synthetic Git repository.
- Unique instruction markers.
- Native debug prompt-input diagnostic.
- Shared daemon disabled.
- Read-only sandbox.
- No explicit model generation command.

### Results

| Marker | Root | Module |
| --- | --- | --- |
| GLOBAL | Present | Present |
| ROOT | Present | Present |
| MODULE | Absent | Absent |
| OVERRIDE | Absent | Present |
| UNRELATED | Absent | Absent |

Cases passed: 2/2
Marker assertions passed: 10/10

Diagnostic snapshot sizes:

- Root: 59515 bytes.
- Module: 59564 bytes.

Temporary environment cleaned.

### Verified Findings

- CTX-001: Global instructions appear in both cases.
- CTX-002: Root instructions appear in both cases.
- CTX-003: Module override replaces module instructions.
- CTX-004: Unrelated instructions are not auto-loaded.
- CTX-005: Nested instructions are not auto-loaded
  when starting from the repository root.
- CTX-006: Native prompt-input diagnostics are available
  and functional in the installed runtime.

### Limitations

- Diagnostic JSON size is not token usage.
- Full provider request was not captured.
- Tool definitions may be represented separately.
- Marker presence does not prove instruction obedience.
- Dynamic instruction discovery was not tested.
- Instruction truncation was not tested.
- Subagent inheritance was not tested.
- No billing or inference telemetry was collected.
- Results apply to the tested runtime and scenarios.

## Candidate Context Policies

- CP-001: Keep global instructions universal.
- CP-002: Keep project instructions project-wide.
- CP-003: Store specialized rules near their modules.
- CP-004: Discover applicable rules before module changes.
- CP-005: Avoid unnecessary instruction duplication.
- CP-006: Use override files only intentionally.
- CP-007: Distinguish bytes from actual token usage.

## Sources

- https://developers.openai.com/codex/guides/agents-md
- https://github.com/openai/codex/blob/main/codex-rs/core/src/prompt_debug.rs
- https://datatalks.ru/opencode/index.html

## Deferred Research

- Tokenization and instruction density.
- Prompt caching.
- Tool schema overhead.
- Context compaction.
- Subagent context inheritance.
- Effective runtime token accounting.

## Next

Research 02 - Tokenization
