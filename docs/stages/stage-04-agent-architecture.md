# Stage 04 - Agent Architecture

Status: Architecture baseline completed

## Deliverables

- Provider-independent agent policy.
- Delegated task and result contracts.
- Codex Explorer, Worker and Reviewer definitions.
- Native agent discovery smoke test.

## Verification

Runtime: Codex CLI 0.171.0-alpha.13.2

- TOML validation: 3/3 PASS.
- Native discovery: 3/3 PASS.
- Constitutional references: 8/8 PASS.
- Baseline snapshot: 59209 bytes.
- Agent snapshot: 62120 bytes.
- Observed difference: 2911 bytes.

## Token Estimates

Tokenizer: o200k_base.

| Role | Description | Instructions |
| --- | ---: | ---: |
| Explorer | 26 | 96 |
| Worker | 24 | 104 |
| Reviewer | 25 | 122 |

## Decisions

- Primary session owns task acceptance.
- Three initial custom roles.
- Conditional delegation.
- No default nested delegation.
- Explicit writable scope.
- Separate restricted review when required.
- Model selection remains independent of role definition.

## Limitations

- No agents spawned.
- Behavioral compliance remains unverified.
- Snapshot bytes are not actual input tokens.
- Role instructions are not technical security boundaries.
- No global installation performed.

## Next

Stage 05 - Task and Model Routing
