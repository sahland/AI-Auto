# EXP-024 - Native Delegation

Status: COMPLETED

- Parent model recorded: gpt-6.2-sol.
- Child model recorded: gpt-6.1-terra.
- Requested role: aiauto-explorer.
- Requested fork_turns: none.
- Receipt matched.
- Workspace unchanged.
- Two rollout files.
- Both telemetry reconciliations: MATCH.

Parent tokens: 56370.
Child tokens: 51362.
Arithmetic total: 107732.
Uncached input total: 36470.
Elapsed seconds: 23.732.

Two error events were deprecation warnings.

## Decision

Native heterogeneous delegation is operational.
Do not delegate trivial deterministic tasks.
Replace deprecated multi_agent feature flag.

## Limitations

Context isolation and permission inheritance are not
independently attested.
The updated feature flag has not been rerun.
No billing or subscription quota inference.
