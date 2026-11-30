# Research 07 - Context Compaction

Status: Historical observation completed
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-014 - Historical Compaction

- Compaction records: 5
- Valid usage snapshots: 1657
- Paired observations: 5
- Unpaired records: 0
- Malformed lines: 0

## Adjacent Input Usage

| Event | Before | After | Reduction |
| --- | ---: | ---: | ---: |
| 01 | 255329 | 25360 | 90.07% |
| 02 | 447624 | 34587 | 92.27% |
| 03 | 449743 | 35491 | 92.11% |
| 04 | 448621 | 38260 | 91.47% |
| 05 | 447405 | 40035 | 91.05% |

Mean observed reduction: approximately 91.39%.
Median observed reduction: 91.47%.

## Cache Behavior

| Event | Before hit ratio | After hit ratio |
| --- | ---: | ---: |
| 01 | 99.91% | 47.44% |
| 02 | 99.94% | 37.75% |
| 03 | 99.90% | 36.79% |
| 04 | 99.58% | 34.12% |
| 05 | 99.93% | 32.61% |

| Event | Uncached before | Uncached after |
| --- | ---: | ---: |
| 01 | 225 | 13328 |
| 02 | 264 | 21531 |
| 03 | 463 | 22435 |
| 04 | 1901 | 25204 |
| 05 | 301 | 26979 |

## Findings

- Adjacent input usage decreased substantially
  after all five compaction records.
- Uncached input increased in all five observations.
- Four records followed input usage near 94 percent
  of the reported effective context window.
- The first observation includes a context window
  change from 475000 to 258400.
- Post-compaction input increased across observations.

These observations do not establish the exact trigger
threshold, internal summary size or causal efficiency.

## Candidate Context Lifecycle

- Continue relevant sessions.
- Retrieve additional context selectively.
- Checkpoint verified milestones.
- Prefer native compaction.
- Start fresh sessions when justified by task boundaries.

## Candidate Policies

- CMP-001: Prefer native compaction.
- CMP-002: Persist critical engineering knowledge.
- CMP-003: Checkpoint significant verified milestones.
- CMP-004: Avoid unjustified forced compaction.
- CMP-005: Consider cache disruption.
- CMP-006: Revalidate critical constraints after recovery.
- CMP-007: Avoid transferring irrelevant history.
- CMP-008: Evaluate the complete task lifecycle cost.

## Limitations

- One historical rollout.
- Five paired observations.
- Adjacent usage is not exact compaction size.
- Intervening messages and tool outputs may exist.
- Separate compaction usage may not be represented.
- Model attribution was not established.
- No controlled quality or cost comparison.
- No new model inference.

## Next

Research 08 - Skills and Tool Discovery
