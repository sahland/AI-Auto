# Research 06 - Subagent Architecture

Status: Diagnostic research completed
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-012 - Subagent Discovery

Revision 4: 11/11 diagnostic executions completed.

| Case | Bytes | Global | Project |
| --- | ---: | --- | --- |
| BASELINE | 59195 | No | No |
| BASELINE_V2 | 59194 | No | No |
| GLOBAL | 61658 | Yes | No |
| PROJECT | 61657 | Yes | No |
| PROJECT_V2 | 61658 | Yes | No |
| DISABLED | 49195 | No | No |
| DISABLED_V2 | 61656 | Yes | No |
| TRUSTED_PROJECT | 61784 | Yes | Yes |
| TRUSTED_PROJECT_V2 | 61785 | Yes | Yes |
| TRUSTED_DISABLED | 49195 | No | No |
| TRUSTED_DISABLED_V2 | 61785 | Yes | Yes |

All developer instruction markers absent.

## Verified Findings

- Global agent names and descriptions are discoverable.
- Project agent discovery depends on project trust
  in the tested configuration.
- Full custom agent instructions were absent from
  all initial prompt-input snapshots.
- Explicit V2 activation preserves role markers
  despite agents.enabled=false.
- Prompt visibility does not prove spawn capability.
- Snapshot bytes are not actual model token usage.

## Feature Inventory

- multi_agent: deprecated, enabled
- multi_agent_v2: stable, disabled by default
- multi_agent_v2_dynamic_tools: under development
- subagent_default_context_limits: under development
- subagent_thread_environments: under development
- runtime_agent_instances: under development
- agent_message_board: under development

Observed in isolated configuration.

## EXP-013 - Model Delegation Metadata

All seven inspected GPT-6 models declare:

- multi_agent_version: v2

Models declaring multi_agent_reasoning_effort=xhigh:

- gpt-6.2-sol
- gpt-6.2-astra
- gpt-6-astra
- gpt-6.1-sol
- gpt-6.1-terra

The field is absent for gpt-6-sol and gpt-6-luna.

Runtime semantics remain unverified.

## Candidate Architecture

- Universal global roles.
- Specialized project-local roles.
- Conditional native delegation.
- Separate restricted sessions for security boundaries.
- Compact task and result contracts.
- No default nested delegation.
- Explicit ownership of writable files.
- Aggregate parent and child usage accounting.

## Candidate Policies

- AGT-001: Primary agent owns the final outcome.
- AGT-002: Avoid delegation for simple tasks.
- AGT-003: Delegate bounded independent tasks.
- AGT-004: Disallow nested delegation by default.
- AGT-005: Provide explicit task contracts.
- AGT-006: Return concise results with evidence.
- AGT-007: Avoid overlapping writes.
- AGT-008: Instructions are not security boundaries.
- AGT-009: Enforce permissions for critical reviews.
- AGT-010: Account for all child execution costs.
- AGT-011: Inspect model delegation metadata.
- AGT-012: Verify effective reasoning settings.
- AGT-013: Verify effective configuration.
- AGT-014: Validate generated TOML before installation.
- AGT-015: Feature flags are not security boundaries.
- AGT-016: Respect project trust requirements.
- AGT-017: Validate runtime compatibility by version.

## Experiment Revisions

- R1: blocked by unsupported strict-config flag.
- R2: seven diagnostic cases completed.
- R3: trust configuration blocked by escaped newlines.
- R4: TOML validated; all eleven cases completed.

## Deferred Verification

- Actual child context inheritance.
- Effective child model and reasoning settings.
- Actual spawn behavior when agents.enabled=false.
- Permission enforcement and isolation.
- Delegation limits and recursive spawning.
- Child token accounting.
- Quality and cost per accepted task.

No agents spawned.
No explicit model inference command.
No global configuration changes.

## Sources

- https://github.com/openai/codex
- https://learn.chatgpt.com/docs/agent-configuration/subagents
- https://learn.chatgpt.com/docs/config-file/config-reference

## Next

Research 07 - Context Compaction
