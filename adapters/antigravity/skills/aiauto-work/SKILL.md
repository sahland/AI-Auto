---
name: aiauto-work
description: Use AI-Auto approved task contracts, verified memory, deterministic local verification, quality gate acceptance, and compact economics in the active Antigravity conversation.
---

# AI-Auto Work (Antigravity)

Read applicable project instructions (`AGENTS.md`, `GEMINI.md`, `.agents/rules/*.md`). Run `python3 -m aiauto` from the controller checkout in this skill's `controller-root` file with `--project` set to the target Git root. Consult `docs/ANTIGRAVITY.md` there only when a step below is unclear. Never invoke Codex (`--allow-inference`, `--native-home`).

Shorthand: `task ...` = `python3 -m aiauto task --project P --id ID [--store S] ...`. Every `advance` output carries `next_action`, `outcome`, and `checks`; do not call `task status` or `task economics` to re-read them.

1. **Contract.** Resuming: run `task status` once. New task: assess risk/complexity, preview phases with `aiauto route --runtime antigravity`, draft a contract with exact state-preserving checks, and obtain explicit operator approval of the contract and check execution. Then `task start --contract C --implementer-id antigravity`. Previews and model-authored fields confer no authority.
2. **Upgrade (once per checkout).** If `advance` reports that an upgrade is required, ask the operator to confirm the complete task-store inventory and run `task upgrade --confirm-inventory [--include-store S ...]` (no `--id`). A custom store needs its `task start` first.
3. **Inspect, retrieve, reserve — one call.** For large `.py`/`.md` files, use `python3 -m aiauto inspect --project P --file F [--symbol S]` to locate/read exact symbols before reading full files. After inspecting the relevant code: `task advance --complete INSPECT --interactive start --scope DIR --term WORD [--instruction GEMINI.md] [--known-instruction PATH=SHA256] --budget 4096`. Use `--complete PLAN` instead when the route needs a plan and `INSPECT` is recorded. Scope is a directory (`.` for project-wide). The output includes `interactive_attempt` and approved memory under `context` (with `instruction_digests` for deduplicating unchanged instructions on repeat queries). If an attempt is already `STARTED`, only its owning conversation continues; otherwise reconcile explicitly with `task advance --reconcile ATTEMPT_ID` after confirming the work stopped.
4. **Implement** within scope in this conversation and inspect the diff.
5. **Close and verify — one call.** In-environment checks: `task advance --complete IMPLEMENT --verify-local` (use `EXECUTE` for a `DIRECT` route). Host-only checks or sandbox-blocked state: `task advance --complete IMPLEMENT --register-check CHECK`, run `verification.command` verbatim (one-time host approval if supported), then `task advance`. A long check needs an approved `--timeout SECONDS`, given on its own `--verify-local` or `--register-check` call. A denied approval stops the action: no automatic retry, no permission expansion.
6. **Finish.** When `next_action` is `done`, the same output contains compact `economics`; report the gate outcome, evidence, and that interactive token usage is unknown. Critical routes stop at `obtain_independent_review`: register a distinct reviewer's record with `task advance --review FILE`.

Recovery: after an ambiguous or interrupted command, run `task status`; recover an unused host command with `task status --show-handoff CHECK` only after confirming nothing is in flight. `missing_receipt` means the registered check has not published a receipt. Close a failed implementation with `task advance --interactive failed`. Commit, push, and deploy only with separate authorization.
