# Research 10 - Telemetry and Measurement

Status: Historical schema inspected
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-018 - Telemetry Schema

Records:
- event_msg/token_count: 1657
- token_usage_record: 1635
- Malformed lines: 0

Both record types expose:
- input_tokens
- cached_input_tokens
- cache_write_input_tokens
- output_tokens
- reasoning_output_tokens
- total_tokens
- timestamp

token_count additionally exposes:
- last_token_usage
- total_token_usage
- model_context_window

token_usage_record additionally exposes:
- response_id
- session_id
- thread_id
- turn_id

All listed fields were present in every corresponding
record of the inspected rollout.

## Candidate Measurement Architecture

- Response-level usage from token_usage_record.
- Cumulative reconciliation from token_count.
- Context lifecycle observations from token_count.
- Independent task acceptance and regression evidence.
- Aggregate parent and child execution costs.

## Candidate Policies

- MET-001: Measure accepted engineering outcomes.
- MET-002: Separate cached and uncached input.
- MET-003: Avoid cumulative counter double counting.
- MET-004: Reconcile overlapping telemetry sources.
- MET-005: Account for retries and delegation.
- MET-006: Track elapsed execution time.
- MET-007: Track human interventions.
- MET-008: Keep raw session content local.
- MET-009: Distinguish measured values from estimates.
- MET-010: Preserve runtime and experiment provenance.

## Limitations

- One historical rollout.
- Field presence does not establish semantics.
- Identifier uniqueness not verified.
- Parent-child relationships not verified.
- Cross-source reconciliation not performed.
- No usage records summed.
- No model inference.
