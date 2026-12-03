# A9.4 local CLI qualification

The disposable task reached ACCEPTED in the actual local Codex CLI. Its durable record shows one inspected interactive implementation attempt and one current PASS verification receipt. The observed workflow used zero manual terminal commands after approval and zero controller-driven inference launches. Interactive token usage is unknown.

The qualification transcript reports eleven escalated tool calls and ten saved approval prefixes. The number of human confirmations is unknown. Desktop qualification remains blocked. Actual denial and recovery, one-time approval behavior, and Docker-dependent execution were outside the completed qualification.

## Operational observations

- The custom store required initialization before enrollment could complete.
- The memory namespace was absent. The task continued without recorded memory reuse.
- A filename was supplied as a memory scope. The controller rejected it because scope requires a directory.
- Before host verification, the unused registration appeared as `malformed_receipt`. It had no receipt yet. This was an intermediate nonpassing diagnostic, separate from the final verified result.

These observations concern setup and diagnostic clarity. The completed run did not show an acceptance or verification correctness failure.

## Saved approval scope

Ten user-level `allow` prefix rules persisted in the CLI rules file. Each prefix included the disposable project's path. Most also included the store and task, and the verification prefix included the exact fixture attempt, paths, budget, and argv. The rules are persistent across sessions loading that user configuration. They match literal argv prefixes and do not bind the working directory or interpreter/module contents.

No bare Python, shell, Docker, or Gradle rule was found in the inspected file. The saved prefix ending in `advance` is broader than permission for one ingestion call. The installed policy checker matched it with an appended local-verification flag. This was a policy query only. The rule check did not run verification. The existing controller still validates task, contract, and evidence independently.

The operator can review the entries in the user rules file, remove the fixture-specific entries they no longer want, then restart Codex and use the read-only policy checker to confirm the change. No rule was edited or removed during release. Keep FullBuy authorization separate and use one-time decisions where the client supports them. [Codex rules](https://learn.chatgpt.com/docs/agent-configuration/rules)
