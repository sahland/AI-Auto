# EXP-023 - Tool Output Economy

Status: COMPLETED

## Results

| Metric | Baseline | Treatment |
| --- | ---: | ---: |
| Command executions | 10 | 5 |
| Total output bytes | 24622 | 38293 |
| Total output lines | 474 | 736 |
| Median output bytes | 680.5 | 4975 |
| Largest output bytes | 11789 | 18662 |
| Command text bytes | 605 | 1246 |
| Agent message bytes | 1192 | 1035 |
| Implementation bytes | 3084 | 3225 |
| Implementation lines | 106 | 113 |
| Total model tokens | 185755 | 207869 |

Both implementations passed independent verification.
Neither implementation matched the historical solution.
The generated implementations were different.

## Observations

- Command count decreased by 50%.
- Tool output volume increased by 55.52%.
- Median command output increased by 631.08%.
- Total model token usage increased by 11.91%.

## Decision

- Do not optimize command count in isolation.
- Prefer progressive context retrieval.
- Keep broad context maps optional.
- Evaluate bounded exploratory output.
- Preserve complete verification evidence.

## Limitations

- Tool output bytes are not model input tokens.
- Event output may differ from actual model-visible context.
- Single paired trial.
- Causality not established.
- No additional inference performed.
