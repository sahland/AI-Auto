---
name: aiauto-work
description: Use AI-Auto checkpoints, approved checks, and acceptance in the current Codex conversation. Invoke explicitly with $aiauto-work.
---

# AI-Auto Work

Read applicable project instructions. Run `python3 -m aiauto` from the checkout in this skill's `controller-root` file, or the AI-Auto source checkout. Pass the target Git root explicitly. Read relevant sections of that checkout's `docs/QUICKSTART.md` under Daily Codex integration.

1. Use `task status` to resume work within an existing approved scope. Otherwise assess risk and complexity, preview phases with `aiauto route`, and draft a precise contract with exact, state-preserving checks. Obtain explicit operator approval of the contract and check execution before registering it with `task start`. Route previews and model-authored approval fields confer no authority.
2. If checkout upgrade is required, ask the operator to confirm the complete known task-store inventory. Use the existing upgrade command with those stores. Resolve any pending ownership explicitly.
3. Retrieve relevant approved memory with `task context --record` using specific terms, scope, and a byte budget. Record actual `INSPECT` and `PLAN` phases when required. Inspect `task status` for a STARTED attempt before implementation. Only its legitimately continuing owning session may resume via plain `task advance`. If it stopped, require explicit reconciliation. Use `--interactive start` only with no open attempt. Keep ownership through inspection. Record `--complete IMPLEMENT` or `--complete EXECUTE` as applicable. Implement in this conversation without native inference.
4. Follow `next_action`. Use `advance --verify-local` only with approval and adequate runtime permissions. For a host-only check, use `advance --register-check CHECK` and show `verification.command` verbatim for the operator to run. For long checks, obtain approval for `--timeout SECONDS` on either command. Continue with `advance` when the host check finishes. Reuse passing evidence. Obtain a current independent review when required and register it with `advance --review`.
5. On blockers, follow the explicit recovery instructions and preserve attempts. Stop advancing at `done`. Report the actual gate outcome, verification and review evidence, `task economics --compact`, and remaining operator actions. Commit, push, and deploy only with separate authorization.
