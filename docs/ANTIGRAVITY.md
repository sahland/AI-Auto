# AI-Auto — Antigravity Integration

Minimal provider-independent integration for using AI-Auto inside an active Antigravity conversation (Desktop App, IDE, or `agy` CLI).

No Codex dependency, daemon, database, MCP bridge, or extra inference layer is used.

## 1. Verify the Antigravity runtime

From the AI-Auto controller checkout:

```sh
python3 -m aiauto doctor --runtime antigravity
```

This checks Python >= 3.11, Git controller identity, and the local `agy` binary (`AI_AUTO_ANTIGRAVITY_BIN` overrides discovery) without performing inference or reading credentials.

## 2. Install the project-local skill

From inside a target Git repository (replace `/absolute/path/to/AI-Auto` with your controller checkout):

```sh
aiauto=/absolute/path/to/AI-Auto
python3 "$aiauto/aiauto.py" install-work --runtime antigravity --project "$(git rev-parse --show-toplevel)"
```

This installs `.agents/skills/aiauto-work/SKILL.md` and `.agents/skills/aiauto-work/controller-root` using atomic, symlink-safe, non-overwriting publication. Rerun to verify an identical install; review differences before passing `--replace`.

Antigravity automatically discovers workspace skills under `.agents/skills/<name>/SKILL.md` using progressive disclosure.

## 3. Daily interactive workflow in Antigravity

In the active Antigravity conversation, reference `aiauto-work` and describe the task.

All controller commands run from the controller checkout recorded in `controller-root` with `--project /absolute/canonical/project`:

1. **Preview & contract approval** (no authority conferred by preview):
   ```sh
   python3 -m aiauto route --runtime antigravity --authorization verified --risk ordinary --complexity bounded
   ```
   Keep the operator-approved contract JSON outside the target checkout, then start:
   ```sh
   python3 -m aiauto task --project "$project" --id "$task_id" start --contract "$contract" --implementer-id antigravity
   ```
2. **One-time checkout upgrade** (when required by the checkout):
   ```sh
   python3 -m aiauto task --project "$project" upgrade --confirm-inventory
   ```
   Pass `--include-store` for every custom task store used with that checkout. A custom store gets its task namespace from `task start --store`, so start the task first.
3. **Inspect, retrieve memory, and reserve the implementation attempt in one call**:
   ```sh
   python3 -m aiauto task --project "$project" --id "$task_id" advance --complete INSPECT \
     --interactive start --scope . --term <word> --budget 4096 [--instruction GEMINI.md]
   ```
   Retrieval is read-only and runs before any state change; a retrieval failure records nothing. The output adds `context` (approved memory plus `AGENTS.md`/`AGENTS.override.md`, and any `--instruction` files). Without `--term`/`--instruction`, no retrieval happens. For routes that need `PLAN`, record `--complete INSPECT` first, then combine `--complete PLAN --interactive start`.
4. **Implement** within approved scope in the active conversation, then inspect the changes.
5. **Close the attempt and verify in one call**:
   - In-environment checks:
     ```sh
     python3 -m aiauto task --project "$project" --id "$task_id" advance --complete IMPLEMENT --verify-local
     ```
   - Host-only checks (or when the Antigravity terminal sandbox blocks external state/tools):
     ```sh
     python3 -m aiauto task --project "$project" --id "$task_id" advance --complete IMPLEMENT --register-check <check_id>
     ```
     Run the emitted `verification.command` verbatim (via one-time host approval if permitted, or in a trusted host terminal), then ingest the receipt with:
     ```sh
     python3 -m aiauto task --project "$project" --id "$task_id" advance
     ```
   - `--timeout SECONDS` is accepted only on a standalone `--verify-local` or `--register-check` call.
   - Denied approval stops that action immediately; never retry automatically or expand permissions.
6. **Completion**: when `next_action` is `done`, the advance output already includes the compact `economics` report. Interactive Antigravity token usage remains unknown (`interactive_usage: "unknown"`). `task economics` remains available for the full attempt history.

The separate commands (`task context --record`, `advance --complete INSPECT`, `advance --interactive start`, `advance --complete IMPLEMENT`, `advance --verify-local`, `task economics --compact`) remain supported.

## 4. Interruption recovery

Combined `advance` operations are **preflight-validated, not crash-atomic**: invalid flag or phase combinations are rejected before any write, but valid combined calls still write durable checkpoints in sequence across the task store and checkout coordination store. If a combined call is interrupted mid-flight (or the workspace changes between checkpoints), inspect `task status` first and recover from the durable state reached:

- **Interrupted `--complete INSPECT|PLAN --interactive start`**:
  - If interrupted after recording `INSPECT`/`PLAN` and before reserving the interactive attempt: `INSPECT`/`PLAN` remains recorded; retrieve memory (if needed) and start the attempt with `task advance --interactive start`.
  - If interrupted after writing the checkout-level reservation (`execution.json`) and before the task record logs the attempt: `INSPECT`/`PLAN` remains recorded and `advance` blocks until the checkout reservation is cleared. Confirm no work is in flight, reconcile explicitly with `task advance --reconcile ATTEMPT_ID`, and then start a new attempt.
- **Interrupted `--complete IMPLEMENT|EXECUTE --register-check CHECK`**:
  - `IMPLEMENT`/`EXECUTE` may be recorded and the interactive attempt closed (`INSPECTED`) before check registration completes (or before the checkout reservation is cleared, in which case reconcile with `task advance --reconcile ATTEMPT_ID`). After confirming state in `task status`, run `task advance --register-check CHECK` if unregistered, or recover the unused handoff with `task status --show-handoff CHECK` if registration succeeded.
- **Interrupted `--complete IMPLEMENT|EXECUTE --verify-local`**:
  - `IMPLEMENT`/`EXECUTE` is recorded and the interactive attempt closed before local checks execute. If a check is interrupted or fails, `IMPLEMENT`/`EXECUTE` stays recorded and the attempt records its interrupted/failed status; inspect `task status` and re-run `task advance --verify-local` once ready.
- **Ambiguous/interrupted host check**: Inspect `task status`. Once confirmed no process is in flight, recover an unused managed host command with `task status --show-handoff CHECK`.
- **Interrupted interactive attempt**: Confirm the previous session stopped, then reconcile explicitly with `task advance --reconcile ATTEMPT_ID`.
- **Failed interactive attempt**: Close with `task advance --interactive failed` before deciding whether to authorize a new attempt.

## 5. Read-only local telemetry

Inspect an explicitly selected local Antigravity conversation transcript without inference or credential access:

```sh
python3 -m aiauto measure --runtime antigravity \
  --file ~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript.jsonl
```

Counter semantics (empirically inferred from local transcripts; Antigravity does not document this schema, and the report carries `counter_semantics: "inferred"`):
- Each `PLANNER_RESPONSE` (`source: "MODEL"`) record is a per-step, non-cumulative model call keyed by `step_index`. Only `DONE` steps are counted: `RUNNING` followed by `DONE` completes the step, while a step never reaching `DONE`, a non-`RUNNING` non-`DONE` status, or a contradictory non-`DONE` observation after `DONE` marks the report `INCOMPLETE`.
- Raw `cache_read_tokens` exceeds raw `input_tokens` in nearly every observed step, so `input_tokens` cannot include cached input. It is reported as `uncached_input_tokens`; `cache_read_tokens` as `cached_input_tokens`; `total_input_tokens` is their sum.
- `output_tokens` is reported per step; whether it includes thinking tokens is unknown. `cache_write_input_tokens` and `reasoning_output_tokens` are unreported and remain `null`.
- Whether a transcript covers every model call (subagents, background models) is unknown.
- No billing, pricing, quota, or savings estimates are computed.

From a sandboxed agent terminal, `~/.gemini/antigravity` may be unreadable (`BLOCKED`); run the command from a host terminal.

To preview a step slice or explicitly associate a scoped step range with an interactive task attempt (prevents double counting across tasks and attempts; requires explicit `START:END` boundaries):

```sh
python3 -m aiauto measure --runtime antigravity --file /path/to/transcript.jsonl --steps 10:25
python3 -m aiauto task --project "$project" --id "$task_id" advance \
  --usage "$attempt_id" /path/to/transcript.jsonl --steps 10:25
```

Whole-conversation usage is reported separately from scoped task usage, `counter_semantics` remains `inferred`, `interactive_usage` remains `unknown`, and `completeness.implementation_usage` remains `incomplete`.

Checkout-local attribution guarantees:
- Claims are stored per checkout (`root_identity`) under `~/.local/state/aiauto/native-execution/` and prevent overlapping step ranges across tasks and task stores within that checkout.
- Attribution claims are **checkout-local**: double-counting protection does not span separate checkouts or repositories sharing a single Antigravity conversation.
- Transcript identity is anchored on the earliest valid indexed record (preferring `step_index: 0`), remaining stable across file copies and appended snapshots.
- Re-importing the exact same `(task, attempt, start:end)` with identical scoped counters is idempotent (even as the conversation appends later steps); conflicting counters or re-attributing an attempt to a different transcript/range is rejected.
