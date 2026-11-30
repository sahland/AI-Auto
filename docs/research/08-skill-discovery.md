# Research 08 - Skills and Tool Discovery

Status: Skill discovery verified
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-015 - Skill Discovery

Six diagnostic executions completed successfully.

| Case | Snapshot bytes |
| --- | ---: |
| BASELINE | 59192 |
| USER_SKILLS | 59628 |
| UNTRUSTED_ROOT | 60096 |
| UNTRUSTED_MODULE | 60348 |
| TRUSTED_ROOT | 60095 |
| TRUSTED_MODULE | 60347 |

## Verified Discovery Paths

- HOME/.agents/skills
- CODEX_HOME/skills
- repository/.agents/skills
- repository/.codex/skills
- module/.agents/skills

Nested module skills were visible when starting
from the module, but not from the repository root.

All discovered skill names and descriptions were
present in diagnostic snapshots.

All skill body markers were absent.

## Trust Behavior

Project-local skills were discoverable in both
trusted and untrusted synthetic repositories.

Unlike project-local agent definitions in EXP-012,
skill discovery was not blocked by project trust
in the tested scenarios.

Discovery does not imply authorization or execution.

## Candidate Policies

- SKL-001: One skill per cohesive procedure.
- SKL-002: Keep discovery descriptions concise.
- SKL-003: Avoid duplicating AGENTS.md rules.
- SKL-004: Load references selectively.
- SKL-005: Extract deterministic operations into scripts.
- SKL-006: Test procedures independently.
- SKL-007: Prefer the modern .agents/skills path.
- SKL-008: Enable MCP only when required.
- SKL-009: Treat third-party skills as untrusted input.
- SKL-010: Do not duplicate modern and legacy definitions.

## Limitations

- Skill discovery only.
- Activation and compliance were not tested.
- Duplicate-name resolution was not tested.
- Skill catalog truncation was not tested.
- MCP tool discovery remains unverified.
- Snapshot bytes are not actual model tokens.
- No explicit model generation command.
- No global configuration changes.

## Sources

- https://learn.chatgpt.com/docs/extend/mcp
- https://github.com/openai/codex

## Next

Research 09 - Configuration and Permissions
