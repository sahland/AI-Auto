# Research 02 - Tokenization

Status: Synthetic experiments completed

## Objective

Identify efficient information representations without
confusing estimated text tokens with actual model usage.

## Environment

- Python 3.12.7
- tiktoken 0.14.0
- o200k_base
- cl100k_base

Dependencies are isolated in .venv.
Exact installed versions: experiments/requirements.lock.

## Results

| Experiment | Finding |
| --- | --- |
| EXP-002 | Plain text: 41; Markdown: 49; compact JSON: 46 tokens |
| EXP-003 | English: 41; Russian: 76 tokens |
| EXP-004 | Direct: 41; verbose: 100 tokens |
| EXP-005 | Single: 41; double: 82; triple: 123 tokens |
| EXP-006 | Key-value: 30; compact JSON: 32; pretty JSON: 48 |
| EXP-007 | Raw log: 5998; filtered log: 34 tokens |

Table uses o200k_base estimates.
Complete output: 02-tokenization-results.txt.

## Candidate Policies

- TOK-001: Prefer compact Markdown for agent instructions.
- TOK-002: Prefer English for internal agent contracts.
- TOK-003: Remove unnecessary verbosity, not requirements.
- TOK-004: Avoid redundant instructions unless necessary
  for reliable policy propagation.
- TOK-005: Prefer compact JSON for machine interfaces.
- TOK-006: Filter repetitive tool output deterministically.
- TOK-007: Preserve original verification evidence.
- TOK-008: Separate estimated and actual token usage.

## Limitations

- Synthetic fixtures only.
- No exact GPT-6 tokenizer mapping established.
- No model inference or compliance evaluation.
- No actual runtime usage or billing measurement.
- Log filtering intentionally removes successful details.
- Savings cannot be combined or generalized to all tasks.
- Candidate policies require runtime quality benchmarks.

## Reproduction

Install experiments/requirements.lock in an isolated venv.
Run experiments/tokenization.py.

## Sources

- https://github.com/openai/tiktoken

## Next

Research 03 - Prompt Caching
