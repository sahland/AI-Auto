# Research 03 - Prompt Caching

Status: Historical telemetry observed
Runtime: Codex CLI 0.171.0-alpha.13.2

## EXP-008 - Historical Token Usage

One rollout JSONL file discovered and inspected.

- Usable samples: 1
- Token count events: 1657
- Malformed lines: 0
- Input tokens: 376524492
- Cached input tokens: 372091008
- Uncached input tokens: 4433484
- Cache write input tokens: 0
- Output tokens: 900298
- Reasoning output tokens: 440426
- Total tokens: 377424790
- Cache hit ratio: 98.82%
- Reasoning share of output: approximately 48.92%
- Reported context window: 475000

Latest recorded increment:

- Input: 418095
- Cached input: 417280
- Uncached input: 815
- Output: 404
- Reasoning: 0
- Total: 418499

## Findings

- Native caching is heavily utilized in the observed history.
- Cumulative counters must not be summed across events.
- Cached input is not equivalent to free input.
- Cache hit ratio alone does not measure task efficiency.
- Reasoning consumption warrants further investigation.
- Native caching should be preferred over custom caching.

## EXP-009 - Bundled Model Catalog

Catalog entries: 14
GPT-6 family entries: 7

| Model | Context | Default effort |
| --- | --- | --- |
| gpt-6.2-sol | 500000 | low |
| gpt-6.2-astra | 272000 | low |
| gpt-6-astra | 272000 | low |
| gpt-6.1-sol | 500000 | low |
| gpt-6.1-terra | 500000 | low |
| gpt-6-sol | 272000 | medium |
| gpt-6-luna | 272000 | medium |

All listed models report:

- Maximum context window: 872000
- Effective context window percent: 95
- Visibility: list
- Supported in API: true

Reported reasoning levels:

- low
- medium
- high
- xhigh
- max
- ultra (except Luna)

Ultra is described as maximum reasoning with
automatic task delegation.

These are bundled catalog declarations, not
verified account entitlements or execution behavior.

## Candidate Policies

- CACHE-001: Prefer native caching.
- CACHE-002: Keep persistent instructions stable.
- CACHE-003: Avoid unnecessary context rewrites.
- CACHE-004: Avoid unjustified session restarts.
- CACHE-005: Do not retain irrelevant context for cache hits.
- CACHE-006: Track cached and uncached usage separately.
- CACHE-007: Avoid cumulative counter double-counting.
- CACHE-008: Do not equate cache ratio with efficiency.
- CACHE-009: No custom caching without demonstrated need.

## Limitations

- Only one historical rollout was inspected.
- Historical workloads were not controlled experiments.
- Exact model attribution was not established.
- Event count is not a count of model requests.
- Total usage is not necessarily account-wide usage.
- Zero recorded cache writes does not prove zero write costs.
- Subagent usage completeness is unknown.
- Actual subscription consumption was not measured.
- No new model inference performed.
- No causal cache optimization benchmark performed.

## Sources

- https://developers.openai.com/api/docs/guides/prompt-caching
- https://developers.openai.com/api/docs/guides/prompt-caching/diagnostics
- https://github.com/openai/codex
- https://datatalks.ru/opencode/index.html

## Next

Research 04 - Reasoning Economy
