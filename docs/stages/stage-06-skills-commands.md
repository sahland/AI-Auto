# Stage 06 - Skills and Commands

Status: Architecture baseline completed

## Deliverables

- Portable skill design policy.
- aiauto-verify.
- aiauto-recover.
- aiauto-critical-review.
- Native skill discovery smoke test.

## Verification

- Static validation: 3/3 PASS.
- Native discovery: 3/3 PASS.
- Constitutional references: 9.
- Regression tests: 11/11 PASS.
- Baseline snapshot: 59199 bytes.
- Skill snapshot: 59955 bytes.
- Observed difference: 756 bytes.

## Token Estimates

Tokenizer: o200k_base.

| Skill | Description | Full skill | Body |
| --- | ---: | ---: | ---: |
| Critical review | 23 | 200 | 167 |
| Recover | 18 | 177 | 149 |
| Verify | 20 | 199 | 169 |

## Decisions

- Prefer reusable procedures over unnecessary agents.
- Keep skill discovery descriptions concise.
- Load procedures on demand.
- Keep technology-specific skills project-local.
- Defer CLI commands until their functionality exists.

## Limitations

- Skill activation and compliance remain unverified.
- Snapshot bytes are not actual model token usage.
- No global installation performed.
- No explicit model generation command.

## Next

Stage 07 - Execution Protocol
