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
   Pass `--include-store` for every custom task store used with that checkout.
3. **Context & verified memory retrieval**:
   ```sh
   python3 -m aiauto task --project "$project" --id "$task_id" context --record --scope . --term <word> --budget 4096
   ```
   `AGENTS.md` and `AGENTS.override.md` are discovered automatically. Pass `--instruction` for applicable `GEMINI.md` or `.agents/rules/*.md` files when present.
4. **Interactive implementation lifecycle**:
   ```sh
   python3 -m aiauto task --project "$project" --id "$task_id" advance --complete INSPECT
   python3 -m aiauto task --project "$project" --id "$task_id" advance --interactive start
   # Implement within approved scope in the active Antigravity conversation, then inspect changes.
   python3 -m aiauto task --project "$project" --id "$task_id" advance --complete IMPLEMENT
   ```
5. **Deterministic verification & Quality Gate**:
   - In-environment checks:
     ```sh
     python3 -m aiauto task --project "$project" --id "$task_id" advance --verify-local
     ```
   - Host-only checks (or when the Antigravity terminal sandbox blocks external state/tools):
     ```sh
     python3 -m aiauto task --project "$project" --id "$task_id" advance --register-check <check_id>
     ```
     Run the emitted `verification.command` verbatim (via one-time host approval if permitted, or in a trusted host terminal), then ingest the receipt with:
     ```sh
     python3 -m aiauto task --project "$project" --id "$task_id" advance
     ```
   - Denied approval stops that action immediately; never retry automatically or expand permissions.
6. **Compact economics**:
   ```sh
   python3 -m aiauto task --project "$project" --id "$task_id" economics --compact
   ```
   Interactive Antigravity token usage remains unknown (`usage_status: "unavailable"`).

## 4. Interruption recovery

- **Ambiguous/interrupted host check**: Inspect `task status`. Once confirmed no process is in flight, recover an unused managed host command with `task status --show-handoff CHECK`.
- **Interrupted interactive attempt**: Confirm the previous session stopped, then reconcile explicitly with `task advance --reconcile ATTEMPT_ID`.
- **Failed interactive attempt**: Close with `task advance --interactive failed` before deciding whether to authorize a new attempt.

## 5. Read-only local telemetry

Inspect an explicitly selected local Antigravity conversation transcript without inference or credential access:

```sh
python3 -m aiauto measure --runtime antigravity \
  --file ~/.gemini/antigravity/brain/<conversation-id>/.system_generated/logs/transcript.jsonl
```

Verified counter semantics:
- Each `PLANNER_RESPONSE` (`source: "MODEL"`, `status: "DONE"`) record is a per-step non-cumulative call keyed by `step_index`.
- Raw `input_tokens` is **uncached input** (`uncached_input_tokens`), raw `cache_read_tokens` is **cached input** (`cached_input_tokens`), and `total_input_tokens` is their sum.
- `output_tokens` is reported per step; `cache_write_input_tokens` and `reasoning_output_tokens` are unreported and remain `null`.
- No billing, pricing, quota, or savings estimates are computed.
