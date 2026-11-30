# Research 04 - Reasoning Economy

Status: Historical observation completed
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-010 - Historical Reasoning Profile

Recorded context records: 53

Model settings:
- gpt-6.1-sol / medium: 43
- gpt-6.2-sol / medium: 10

Counter integrity:
- Positive increments: 1629
- Repeated snapshots: 27
- Counter resets: 0
- Missing usage: 0
- Malformed lines: 0

## Increment Distribution

| Metric | P50 | P90 | P99 | Max |
| --- | ---: | ---: | ---: | ---: |
| Input | 229798 | 391023 | 442582 | 449743 |
| Cached input | 228480 | 390272 | 442368 | 449280 |
| Output | 182 | 1529 | 5379 | 9220 |
| Reasoning | 20 | 964 | 2816 | 6283 |
| Total | 230587 | 391734 | 444547 | 451271 |

Reasoning distribution:
- Zero: 626
- 1 to 1000: 848
- Above 1000: 155

## Findings

- Recorded effort is medium in all context records.
- Reasoning usage varies substantially within this history.
- Large input increments warrant context lifecycle research.
- Historical metadata cannot establish model efficiency.
- No cross-effort or cross-model causal comparison exists.

## Candidate Policies

- REA-001: Separate model capability from reasoning effort.
- REA-002: Prefer the minimum sufficient reasoning effort.
- REA-003: Use deterministic tools for deterministic work.
- REA-004: Escalate only after classifying the blocker.
- REA-005: Do not escalate environmental or permission
  failures by increasing model capability.
- REA-006: Exclude ultra from default profiles until
  automatic delegation behavior is understood.
- REA-007: Evaluate cost per accepted task, including retries.

## Limitations

- One historical rollout.
- First cumulative snapshot excluded.
- Increments are not necessarily individual model requests.
- Context records are not necessarily distinct user tasks.
- Model settings were not attributed to individual increments.
- No task quality or latency comparison.
- No new model inference.

## Deferred Benchmark

Compare supported model and effort combinations on
identical isolated repository snapshots.

Measure:
- Acceptance criteria and regression tests.
- Total, cached and reasoning tokens.
- Execution time.
- Tool operations.
- Retries and human interventions.

Do not introduce production routing rules before validation.

## Next

Research 05 - Agent Execution Loop
