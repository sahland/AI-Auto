# AI-Auto A10 Release Candidate Notes

Branch: `feature/antigravity-native`
Baseline: `7b9ee6e0d5fb739d935fce6c147c38e465f03e3a` (A9.4)

## Antigravity Integration

- Added read-only Antigravity runtime adapter under `adapters/antigravity/` (`runtime.py`, `deployment.py`, `routing/model_candidates.toml`, `skills/aiauto-work/SKILL.md`) with zero Codex imports and no automatic inference.
- Added `--runtime {codex,antigravity}` (default `codex`) to `aiauto doctor`, `aiauto route`, `aiauto install-work`, and `aiauto measure`.
- `aiauto doctor --runtime antigravity` performs read-only `agy --version` and macOS bundle detection without inference or credential access, honestly reporting `compatibility: "DETECTED_UNQUALIFIED"` and `qualification: "not_qualified"`.
- Added atomic, symlink-safe, non-overwriting project-local skill installation to `.agents/skills/aiauto-work/` and concise daily workflow documentation in `docs/ANTIGRAVITY.md`.

## Operational Efficiency

- Reduced steady-state daily interactive lifecycle round-trips without weakening authorization, contract/attempt binding, ownership, or evidence guarantees:
  - `task advance --complete INSPECT|PLAN --interactive start [--scope ... --term ... --instruction ... --known-instruction ... --budget ...]` validates transitions and runs read-only memory retrieval before any state mutation.
  - `task advance --complete IMPLEMENT|EXECUTE --register-check CHECK` (and `--verify-local`) combines phase closure with check registration/verification.
  - Final `advance` folds compact `economics` into the response when `next_action == "done"`.
- Resolved A9.4 operational friction diagnostics:
  - Absent verification receipts return `missing_receipt` (distinct from `malformed_receipt`).
  - File/missing `--scope` paths return an actionable directory error.
  - Custom task stores missing a namespace during `upgrade` return explicit `task start --store` guidance.

## Context Efficiency

- Added read-only `aiauto inspect --project P --file F [--symbol S]` (`core/context/navigate.py`) for AST-based Python symbol outlines/extraction and CommonMark-aware Markdown section outlines/extraction.
- Fails closed on ambiguous symbols/headings with explicit `name@line` disambiguation; preserves decorated definitions, nested fenced code blocks, and trailing `#` titles (e.g., `## C#`); enforces `--budget` against exact serialized UTF-8 JSON bytes.
- Added opt-in `--known-instruction PATH=SHA256` deduplication for mandatory instructions, requiring exact SHA-256 possession and re-emitting full bodies on any 1-byte change while preserving complete `instruction_order`.

## Verified Memory Improvements

- Priority memory packing ranks category priority (`invariant > failure > verification > architecture > decision > implementation`) ahead of scope depth so narrow implementation records cannot suppress broader security invariants under tight budgets.
- Added opt-in `aiauto memory validate --details` to identify `changed_sources` on stale records for manual review without automatic rewriting or reapproval.

## Scoped Telemetry Attribution

- Added read-only local Antigravity transcript importer (`aiauto measure --runtime antigravity --file <transcript.jsonl> [--steps START:END]`) with `counter_semantics: "inferred"`.
- Added explicit attempt-level attribution via `task advance --usage <ATTEMPT_ID> <transcript.jsonl> --steps START:END`:
  - Requires explicit `START:END` boundaries; rejects unindexed or empty slices.
  - Separates whole-conversation usage from scoped task usage; keeps `interactive_usage: "unknown"` and `completeness.implementation_usage: "incomplete"`.
  - Anchors transcript identity on the earliest valid indexed record (stable across file copies and appended snapshots).
  - Enforces checkout-local overlap and conflict protection under `~/.local/state/aiauto/native-execution/` (prevents double counting across tasks/stores within the checkout, blocks cross-transcript re-attribution, rejects conflicting re-imports, and stays idempotent as the transcript grows past `END`).

## Backward Compatibility

- All CLI commands default `--runtime` to `codex`; existing Codex routing, deployment, task execution, native telemetry, and economics output shapes are preserved.
- Existing separate daily commands (`task context --record`, standalone `advance --complete`, `advance --interactive start`, `advance --register-check`, `task economics --compact`) remain supported.
- Existing task records and legacy/timeout/workspace verification receipts remain readable; absent receipts now report `missing_receipt` instead of `malformed_receipt`.

## Known Limitations

- Antigravity runtime detection is unqualified (`DETECTED_UNQUALIFIED`); live Antigravity Desktop approval-denial flows and Docker-dependent checks remain unqualified.
- Antigravity transcript counter semantics are empirically inferred (`input_tokens` = uncached, `cache_read_tokens` = cached); `cache_write_input_tokens`, `reasoning_output_tokens`, thinking-token inclusion in `output_tokens`, and subagent/background model completeness remain unknown (`null` / `incomplete`).
- Scoped telemetry attribution claims are checkout-local (per `root_identity`) and do not coordinate across separate repositories sharing one Antigravity conversation; reading `~/.gemini/antigravity/brain/...` directly may require host terminal permissions outside a restricted sandbox.
- `--timeout SECONDS` remains restricted to standalone `--verify-local` or `--register-check` calls.
- No token, billing, or quota savings are claimed.
