# Research 05 - Agent Execution Loop

Status: Historical observation completed
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-011 - Historical Execution Loop

### Record Types

| Type | Count |
| --- | ---: |
| response_item | 5312 |
| event_msg | 5256 |
| token_usage_record | 1635 |
| turn_context | 53 |
| other | 22 |
| compacted | 5 |
| session_meta | 1 |

### Response Items

| Type | Count |
| --- | ---: |
| reasoning | 1548 |
| custom_tool_call | 1276 |
| custom_tool_call_output | 1276 |
| message | 565 |
| function_call_output | 331 |
| function_call | 309 |
| additional_tools | 5 |
| configuration_update | 2 |

### Lifecycle Events

- item_completed: 3445
- token_count: 1657
- task_started: 49
- task_complete: 47
- turn_aborted: 2
- other: 56

### Tool Output Distribution

- Recorded outputs: 1607
- Total bytes: 5976038
- P50 bytes: 696
- P90 bytes: 12756
- P99 bytes: 38001
- Maximum bytes: 41668
- Largest 10 percent share: 60.90 percent

### Reasoning Concentration

- Measured reasoning tokens: 440426
- Tokens in increments above 1000: 285878
- Heavy increment share: 64.91 percent
- Reasoning counter resets: 0
- Malformed lines: 0

## Findings

- Tool output volume is concentrated in a minority
  of recorded outputs.
- Reasoning consumption is concentrated in a minority
  of recorded increments.
- Context compaction is present in historical records.
- Additional tool and configuration update records exist.
- Historical event counts do not prove task success.

## Candidate Policies

- EXEC-001: Reuse the native execution loop.
- EXEC-002: Avoid redundant repository exploration.
- EXEC-003: Filter repetitive tool output deterministically.
- EXEC-004: Preserve original verification evidence.
- EXEC-005: Target high-volume tool outputs first.
- EXEC-006: Classify blockers before retrying.
- EXEC-007: Bound retries and delegation.
- EXEC-008: Measure accepted task outcomes independently
  from runtime completion events.
- EXEC-009: Avoid custom orchestration until native
  capabilities prove insufficient.

## Limitations

- One historical rollout.
- Record counts are not unique operation counts.
- Output bytes are not actual model input tokens.
- First cumulative reasoning snapshot excluded.
- Unknown event types grouped as other.
- Tool-specific attribution not established.
- No causal optimization experiment performed.
- No new model inference.

## Next

Research 06 - Subagent Architecture
