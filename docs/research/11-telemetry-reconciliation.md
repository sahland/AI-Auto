# EXP-019 - Telemetry Delta Reconciliation

Status: Completed

## Observations

- Response records: 1635.
- Nonzero cumulative deltas: 1630.
- Exact signature matches: 1630.
- Response-only records: 5.
- Delta-only records: 0.
- Compaction records: 5.

## Unmatched Response Usage

- Input: 2056223.
- Cached input: 2055168.
- Uncached input: 1055.
- Output: 17239.
- Reasoning: 0.
- Total: 2073462.

The unmatched records fully explain the arithmetic
difference observed during Stage 09.

## Interpretation

The number and size of unmatched records are consistent
with a compaction-related accounting difference.

Causal attribution has not been established.

## Decision

Use deduplicated response records as the primary
candidate for complete recorded model consumption.

Use cumulative counters as a reconciliation source.

Preserve discrepancies and report accounting limitations.

## Limitations

- Single historical rollout.
- Exact multiset matching, not causal attribution.
- Billing completeness remains unverified.
- No model inference performed.
