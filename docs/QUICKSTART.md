# AI-Auto v0.1 - Quickstart

Experimental release candidate.

## Environment

Run commands from the AI-Auto repository.

    python3 -m aiauto doctor
    python3 -m aiauto validate

## Task routing

Mechanical and deterministic:

    python3 -m aiauto route --authorization verified --risk ordinary --complexity mechanical --deterministic

Bounded implementation:

    python3 -m aiauto route --authorization verified --risk ordinary --complexity bounded

Routing produces an execution plan, not authorization.

## Deterministic verification

Run trusted verification commands without model inference:

    python3 -m aiauto_check --project . --check-id unit-tests --log /tmp/aiauto-unit-tests.log -- python3 -m unittest discover -s tests -q

Choose a new external log path for each invocation.

Only state-preserving verification is supported by this command.
This is not a sandbox for arbitrary or untrusted programs.

## Evidence handoff and task acceptance

Keep approval, review, receipt, and log files in a developer-controlled
directory outside the project. The developer supplies a version 1 acceptance
contract before verification. This example illustrates an ordinary bounded task
and its exact approved argument vector.

```json
{
  "schema_version": 1,
  "project": "/absolute/canonical/project",
  "task_id": "project-unit-verification",
  "scope": "Verify the unit suite for the approved change",
  "authorization": "verified",
  "risk": "ordinary",
  "complexity": "bounded",
  "checks": {
    "unit-tests": ["/absolute/path/to/python3", "-m", "unittest", "discover", "-s", "tests", "-q"]
  },
  "phases": ["INSPECT", "IMPLEMENT", "VERIFY"],
  "independent_review": false
}
```

Use the actual project path and exact arguments from the approved contract.
`deterministic` defaults to false. Mandatory phases and the independent review
flag must agree with the existing routing policy. The digest is SHA-256 over
the normalized JSON, with sorted keys and compact separators. It binds the
approval data and does not establish who approved it.

```sh
project=$(pwd -P)
evidence_dir=$(mktemp -d)
evidence_dir=$(cd "$evidence_dir" && pwd -P)
contract=/path/to/developer-approved-contract.json
python3 -m aiauto_local --project "$project" --contract "$contract" \
  --check-id unit-tests --log "$evidence_dir/tests.log" \
  --receipt "$evidence_dir/tests.json" \
  -- /absolute/path/to/python3 -m unittest discover -s tests -q

python3 -m aiauto evidence --project "$project" --contract "$contract" \
  --receipt "$evidence_dir/tests.json"

python3 -m aiauto gate --project "$project" --contract "$contract" \
  --implementer-id worker --completed INSPECT --completed IMPLEMENT \
  --completed VERIFY --useful-work --receipt "$evidence_dir/tests.json"
```

For daily work, validate existing receipts with `aiauto evidence` against
the current project and approved contract before scheduling checks. Reuse
current passing receipts. Exclude stale or unrelated receipts and run only
the needed, authorized deterministic checks with the approved arguments.
Pass the actual completed phases to the gate. If useful work exists and
mandatory evidence is missing, report `PARTIAL`. Preserve `BLOCKED` for
unresolved blockers and `FAILED` when the gate reports failure. Obtain any
privileged authorization from the operator and obey runtime restrictions.

Both collection commands still support checks without a contract or receipt.
A schema 2 receipt collected without a contract is diagnostic only. Older
receipts must be recollected for fingerprint version 2. The gate requires an
approved contract. Risk, authorization, complexity, and required check
overrides on the gate command are rejected, as are duplicate singleton options.
Repeated `--receipt` and `--completed` supply evidence and phase progress.

A critical contract requires the `INSPECT`, `PLAN`, `IMPLEMENT`, `VERIFY`,
and `REVIEW` phases and independent review. Pass `--review /path/to/review.json`
with a developer-controlled review record. Version 1 review fields are
`schema_version`, `project`, `task_id`, `contract_digest`, `state_id`,
`reviewer_id`, `status`, and `reference`. Optional `unresolved_findings` is
an array of strings. Use the approved project and task IDs and the contract
digest recorded in the bound receipt. The review records the actual state
under review. The operator establishes the reviewer's actual independence.

`evidence` emits one JSON line and exits 0 for a current passing receipt,
1 for rejected evidence, or 2 for invalid arguments, invalid contract, or
unavailable or changed project state during the operation. `gate` emits one
JSON line and exits 0 for `ACCEPTED`, 1 for `FAILED`, or 2 for `PARTIAL` or
`BLOCKED`. Use `--blocker` to report unresolved blockers and
`--recovery-exhausted` only when applicable. The CLI reads Git state without
running the recorded check or interpreting log text.

### Evidence boundaries

- Fingerprint version 2 covers HEAD, supported stage-0 index entries (mode,
  object ID, and path), and tracked plus Git-visible non-ignored untracked
  paths. Each visible file contributes its path, permissions, size, and bytes,
  or a missing marker for a missing tracked file. Index entries with nonzero
  reported flags, including skip-worktree, assume-unchanged, and intent-to-add,
  and unsupported Git index output are rejected. Conflicted entries, symlinks,
  gitlinks, and non-regular workspace files are unsupported. Git history beyond
  HEAD, ignored untracked files, timestamps as state, ownership, extended
  attributes, environment, external dependencies, and transient edits are
  outside the fingerprint.
- Evidence and gate commands take a second snapshot before publishing. These
  sequential snapshots are not atomic. Keep the workspace, Git metadata,
  approval and review inputs, and artifact directories quiescent during
  verification and handoff.
- Artifact paths use verified POSIX directory and file descriptors and check
  workspace containment by filesystem identity. Use physical paths, regular
  singly linked files, and pre-existing external directories. Darwin's
  system-managed `/tmp` and `/var` aliases are supported. The log is bound by
  local filesystem identity and SHA-256. Copying or replacing it invalidates
  the receipt. This model assumes trusted local operators and does not protect
  against an unrestricted administrator or a user with equivalent access to
  the workspace and artifacts.
- The collector manages one POSIX process group and owns the log writer.
  Timeout or cancellation kills the managed group and reaps the direct child.
  A lingering group or an output pipe that still has a writer prevents
  passing evidence. The bridge shares collector lifetime and handles
  SIGINT, SIGTERM, and SIGHUP. The first event recorded by the collector
  wins. If a signal handler records cancellation before the publication
  commit point, the CLI exits with 128 plus that signal number and publishes
  no receipt. The commit point is the collector's decision to publish, after
  evidence preparation and immediately before receipt creation. It also applies
  when no receipt was requested. Once committed, those signals do not change
  the receipt or the CLI outcome. Publication can still fail on an artifact
  or I/O error. The durable log is the captured record if the live console
  falls behind. A process that leaves the group, an uncatchable termination
  of the collector, and services such as Docker remain outside managed
  cleanup. Run only trusted commands. Scope is an approved declaration, and
  the contract does not provide a sandbox or authenticate approvals, receipts,
  or review identities.

## Recommended model policy

- Deterministic work uses no model.
- Model-backed mechanical work uses Terra Low.
- Bounded implementation uses Sol Low.
- Complex implementation: Sol Medium.
- Critical changes: Sol High plus independent review.
- Escalation: explicit authorization.

These are provisional profiles, not universal guarantees.

## Context policy

- Preserve mandatory project instructions.
- Additional context maps are opt-in.
- Additional output economy policy is opt-in.
- Avoid automatic delegation.
- Expand context when required for correctness.

## Measurement

    python3 -m aiauto measure --file /path/to/rollout.jsonl

Use telemetry as evidence, not a billing estimate.

## Operational evidence

Three FullBuy pilots completed with one native implementation session each
and zero implementation rework. Pilot 01 was accepted through verification
recovery. Pilots 02 and 03 were accepted in their original workflows. Pilot 03
retrieved approved project memory. These pilots establish feasibility.
Worker isolation beyond the configured runtime and comparisons of token
savings remain outside the pilot evidence.

## Verified project memory

Use this optional context after identifying applicable instructions and the
task contract. Memory stays under `~/.local/state/aiauto/memory` by default.
Use `--store` before the action to choose another directory outside the target
project. The project must be an explicit Git root. Its canonical path and
directory identity bind its records to this local checkout.

Example for a target whose `src/API.md` supports the statement:

```sh
project=/absolute/path/to/project
python3 -m aiauto memory --project "$project" candidate stable-api \
  --category invariant --statement 'The API uses stable identifiers.' \
  --scope src --tag api --source src/API.md

# The developer reviews the full candidate and its sources, then supplies the shown digest.
python3 -m aiauto memory --project "$project" approve stable-api \
  --approved-by developer --expect "$reviewed_candidate_sha256"

python3 -m aiauto memory --project "$project" validate
python3 -m aiauto memory --project "$project" retrieve \
  --scope src --term identifiers --tag api --budget 4096
```

Candidate output contains the complete record and `candidate_sha256`. Use a new
ID to replace a stale record after reviewing the updated sources. Supply
`--source` once for each supporting file. Approval records the declared
developer identity, UTC timestamp, and exact candidate digest. The developer
may attach an existing accepted evidence reference with `--evidence-ref`.
That reference is historical provenance. Use the evidence and gate commands
for current verification or acceptance.

Keep the store under developer control. The operator establishes who may run
approval and who may write to the store. Any process with that write access
can alter local records or declare an approver ID. Review source support and
the statement's semantics before approval. Source SHA-256 checks validate
bytes and paths. Whole supporting files are hashed, so an edit anywhere in a
cited file invalidates the record when observed. An observed stale status
persists even if the original bytes reappear. Approval and retrieval re-read
the relevant sources before publication. Sequential source checks are not an
atomic filesystem snapshot. Use quiescent sources, instructions, and store
paths. Edits between reads and arbitrary concurrent writers are outside the
freshness guarantee. Moving or recreating a checkout can
change its memory namespace.

Scopes are existing project-relative directories, with `.` for project-wide
applicability. Use exact directory-entry spelling. Case aliases are rejected,
and distinct names on case-sensitive filesystems stay distinct. Retrieval matches all requested case-folded words against the
statement, category, and tags, and all requested tags against the record tags.
A matching record must apply to the requested scope or an ancestor. Results
use stable ID order. The budget covers the full UTF-8 JSON line and its
newline. The response includes whole instruction texts from
`AGENTS.md` and `AGENTS.override.md` at the root and along the requested
scope. Supply every other applicable instruction path with `--instruction`.
When both instruction filenames exist in a directory, provide the complete
applicable inventory in the order established by your runtime or operator.
The response carries that order in `instruction_order`. Automatic discovery
order serves presentation only. These files take priority over memory records
in the budget. Initially absent automatic files are optional. A file that
disappears or changes during reading causes rejection.
`omitted_records` counts matching records left out. Retrieval fails with
no context output if the instruction texts cannot fit or if explicitly
supplied instructions cannot be read.

`validate` reports record statuses and exits 1 if any record is stale.
All memory commands exit 2 for rejected input or unavailable required data.

Record publication commits at the descriptor-relative rename. A store rotation
detected before commit aborts the write and may leave a temporary file in the
retired directory. A rotation after commit does not invalidate that completed
rename. The final identity check and rename are separate filesystem operations.
The file is synced before rename, and the directory entry has no crash-durability
guarantee. Memory is contextual data subordinate to runtime permissions,
developer authorization, applicable instructions, and approved task requirements.

## Controller identity and runtime observations

Run `python3 -m aiauto doctor --expect-commit FULL_SHA` from the controller
checkout. The expected commit comparison exits nonzero on mismatch.
`git_clean` covers tracked changes and ordinary untracked files.
`runtime_observations.ignored_paths` lists Git-ignored untracked paths
separately, including potentially importable or executable files. A null
list means the observation was unavailable. The diagnostic reads Git
metadata and does not determine whether a file was loaded, what external
modules or executables were used, or whether the checkout is immutable.

## Daily Codex integration

Install or update the skill in the target checkout. Set `aiauto` to the
absolute path of the AI-Auto checkout containing this version. Run this from
inside the target Git checkout:

```sh
aiauto=/absolute/path/to/AI-Auto
python3 "$aiauto/aiauto.py" install-work --project "$(git rev-parse --show-toplevel)"
```

Repeat the command to verify an identical installation. If an existing copy
differs, review both skill files and rerun with `--replace` only if you
authorize replacing them. The installer targets the project-local
`.agents/skills/aiauto-work` directory. The auxiliary deployment bundle
is separate.

If installation stops partway through, rerun the same command. It fills in a
missing file when all present managed files match. A differing file still
requires explicit replacement. New files use exclusive rename on macOS and
Linux. The installer stops if the platform or filesystem lacks that operation.

If an earlier installer left a hard link, both modes reject the affected
managed file. From the project root, inspect inode numbers and link counts:

```sh
skill="$(git rev-parse --show-toplevel)/.agents/skills/aiauto-work"
ls -lai "$skill"
```

A managed file with a link count above one has another name for the same
inode. Matching inode numbers in that directory identify aliases. A temporary
filename alone establishes no provenance. If you confirm the interrupted
installation and want to recover it, move the affected managed file to a
private backup directory, leaving all aliases intact. For an affected
`SKILL.md`, run:

```sh
backup="$(mktemp -d)"
mv -i "$skill/SKILL.md" "$backup/"
python3 "$aiauto/aiauto.py" install-work --project "$(git rev-parse --show-toplevel)"
```

Use `controller-root` in the move if that is the affected file. Review any
remaining differing managed file before authorizing replacement. Staging
files left by interruption before rename are ignored by the installer.

In Codex, invoke the skill and state the actual engineering task:

```text
$aiauto-work
Add validation for empty product names and cover it with the unit tests.
```

Supply the task ID when continuing work. The task record retains the approved
contract path. For a new task, review the proposed scope, route, and exact check arguments before
authorizing the contract and check execution. A route preview is planning
output. Authorization comes from the operator. Store each approved contract
outside the target checkout and retain the approved bytes for future resumes
and recovery. The [acceptance contract example](#evidence-handoff-and-task-acceptance)
shows the required fields.

On a checkout that requires initialization, use the
[one-time checkout upgrade](#one-time-checkout-upgrade) after the owner
confirms the default and every known custom task store. Use the same task
store on resume. Approved memory is retrieved from the persistent project
memory namespace, using the default store or an explicit `--memory-store`.
Existing approved memory can be reused across tasks for that checkout.

Keep lifecycle operations in the active conversation. When a controller
operation falls outside its sandbox, use the client's one-time approval
request for that exact approved command and working directory if the client
and active policy support it. Approval of the task and check comes before
the separate execution permission. Keep the workspace sandbox for routine
work. These steps require no prefix allow rules or persistent services.
[Codex sandbox and approval settings](https://learn.chatgpt.com/docs/sandboxing)

For host-only checks, register the check with its approved timeout and pass
`verification.command` verbatim to the client execution tool. Use one-time
host approval only where needed. When that mechanism is unavailable, retain
the authorized host-terminal handoff. A denied approval is an execution
blocker and must remain visible. Stop that action without registering a
replacement or treating the denial as a product test result.

If a lifecycle or registration response is lost, read `task status` before
repeating anything. Once the operator or tool confirms the command is no
longer in flight, `task status --show-handoff CHECK` can recover the exact
latest managed host command if it has no log, receipt, or recorded result.
Recovery preserves the attempt and its budget. If a valid receipt already
exists, use `advance` to ingest it. A log without a receipt can indicate
interrupted execution. Preserve it and follow the existing recovery
procedure after checking for live processes. Continue to require explicit
reconciliation for abandoned implementation ownership.

New managed host attempts bind `registration_state` in the task record
and use a `workspace.` attempt ID. The bridge checks the latest
registration and holds the task-store and checkout coordination locks,
in that order, through verification. Recovery and execution reject
a different workspace fingerprint or a pending checkout reservation.
The receipt carries the fingerprint in its existing `before_state`.
The collector checks the workspace again just before launching and after
verification. These checks do not freeze files or detect all transient
changes by processes outside the controller's locks.

An unused A9.3 managed registration has no historical registration
fingerprint. Before reissuing it, show the current `assessment.state_id`
from `task status` and obtain explicit operator confirmation to run that
existing attempt against that state. Then run:

```sh
task status --show-handoff CHECK --confirm-legacy-state FULL_FINGERPRINT
```

Execute the recovered command verbatim. It carries the confirmed state
without changing the original attempt record. Use the same compatible
controller for execution and ingestion. A9.3 can read its legacy records
and receipts. It cannot consume records containing newly workspace-bound
attempts or enforce the candidate's host guards on old commands.


Before starting implementation, inspect `task status` for a STARTED
interactive attempt. Its continuing owning session should use plain
`task advance` to obtain the checkpoint. If that session stopped, explicitly
reconcile the existing attempt before opening another with
`task advance --interactive start`. Keep ownership with the original attempt
until confirmed reconciliation or completion.

### Verification runtime budget

For a long-running check, agree on an explicit runtime budget before
running `advance --verify-local --timeout SECONDS` or
`advance --register-check CHECK --timeout SECONDS`. The local budget is per
check, and the host handoff carries the selected budget. Each new attempt
binds its budget, including the default of 120 seconds. Use the same
compatible controller to run the handoff and validate its receipt against
the approved contract. Every receipt carrying an attempt ID requires its
contract, including legacy attempts without timeout binding. The standalone
`evidence` command validates the binding against the supplied contract. Use
`task status` to check evidence against the actual task registration. An
older controller such as `cef7b77` rejects newly bound task attempts and
receipts. Keep those attempts on a compatible controller
after any rollback. Preserve original records and receipts.

### Daily recovery

| Situation | Operator action |
| --- | --- |
| Verification infrastructure failure | Resolve the environment problem. Ask Codex to register a fresh attempt for the failed check and run its new host command. |
| Implementation failure | When implementation work has stopped, record `advance --interactive failed`. Decide whether to authorize a fresh interactive attempt. |
| Interrupted execution | Confirm the owning implementation and any remaining processes have stopped. Run `advance --reconcile ATTEMPT_ID` from the owning task and store. |
| Stale evidence | Inspect the current changes. Register a fresh attempt for each stale check and obtain a current review when required. |
| Changed acceptance contract | Preserve the original approved contract. Approve a new file with a distinct ID and register it using `task start --recovery-of ORIGINAL_TASK_ID` in the same project and store. For an already linked recovery, use its original task ID. |

At completion, `task economics --compact` reports current and recorded
outcomes, attempt counts by status, checkpoints, and measurement completeness.
Interactive usage is unknown. Native usage retains its measurement
classification and missing counters remain `null`. Use the full
`task economics` report for attempt-level history.

Run the disposable daily integration smoke test from the AI-Auto checkout:

```sh
python3 -m unittest discover -s tests -p test_task.py -k test_daily_integration_smoke -v
```

## Daily workflow for an approved task

Run AI-Auto from its checkout. Keep the approved contract outside the target
project and use the exact task ID from the contract. The task and verified
memory stores default to `~/.local/state/aiauto/tasks` and
`~/.local/state/aiauto/memory`, namespaced by project checkout identity. For
an existing task, skip `start` and run `advance` to see the next action.

```sh
cd /absolute/path/to/AI-Auto
project=/absolute/canonical/project
contract=/absolute/path/to/approved-contract.json
task_id=project-unit-verification
task() { python3 -m aiauto task --project "$project" --id "$task_id" "$@"; }

task start --contract "$contract" --implementer-id worker
```

Record only phases required by the approved route, in order. Ordinary bounded
tasks use `IMPLEMENT`. Direct tasks use `EXECUTE` and have no `INSPECT`
checkpoint. Each `advance` locks the existing task record and increments its
revision when a change is saved. The output shows `next_action`, current
check status, and the gate outcome. Exit 2 can mean an operator checkpoint is
pending or progress is blocked. Stop advancing when `next_action` is `done`.
Use `task status` for current evidence or `task economics` for measurement.
Daily `--complete` records applicable operator phases. Validated receipts
and the gate advance `VERIFY` and `REVIEW`.

### One-time checkout upgrade

Before the first `advance` or legacy `execute` with this version, confirm
the complete known inventory of task stores for the checkout. The default
store is always included. Repeat `--include-store` for every custom store
used with this checkout. Omit those flags when only the default store is in
use.

```sh
python3 -m aiauto task --project "$project" upgrade --confirm-inventory \
  --include-store /absolute/path/to/custom-task-store
```

The command first publishes the confirmed inventory as pending, replacing
any previous ready authorization. It then checks each listed store for
unresolved interactive attempts. Inventory store 1 is the default, followed
by custom stores in argument order. While the upgrade is pending, ordinary
`advance` and legacy `execute` are blocked across the checkout, including
stores that were previously ready.

If the upgrade reports an attempt, confirm that the interactive session and
any implementation processes have stopped. Then reconcile the reported
attempt from its owning task and store. Explicit reconciliation is available
while the upgrade is pending. Omit `--store` for the default store.

```sh
python3 -m aiauto task --project "$project" --store /absolute/path/to/owning-store \
  --id TASK_ID advance --reconcile ATTEMPT_ID
```

Once the pending inventory is published, a failed scan or an interruption
before ready publication leaves it pending. After resolving the blocker,
retry with every store in the pending inventory. A reduced inventory is
rejected. Only successful validation of the complete inventory publishes a
new ready record and re-enables ordinary execution. Enrolled stores reuse
that record until the next upgrade. To add a custom store, ensure it has a
task record and confirm the full inventory again.
The scan covers only the default and supplied stores. Operators are
responsible for identifying older custom stores. Older binaries, external
agents, and standalone verification commands are outside this coordination
boundary.

After upgrading, record the operator phases required by the approved route:

```sh
# After inspecting the project and requirements
task advance --complete INSPECT
# For COMPLEX or CRITICAL routes, record the plan after preparing it.
# task advance --complete PLAN
```

### Native implementation

```sh
task advance --allow-inference --native-home /absolute/path/to/dedicated-home \
  --scope . --term API --budget 4096
# Inspect the actual implementation in the target checkout.
task advance --complete IMPLEMENT
# Run from a host terminal with the tools and permissions required by the contract.
task advance --verify-local
```

Use a dedicated home with its own configured and authorized `.codex`. Native
consent applies to that invocation. The controller retrieves bounded project
memory and instructions, records one native attempt, and stops for inspection.
If it reports `reconcile_implementation`, inspect the checkout and ensure the
process has stopped before running `task advance --reconcile EXECUTION_ID`.
The original uncertain status is retained. A fresh native run requires a
separate approved task record.

### Implementation in an existing Codex session

```sh
task context --record --scope . --term API --budget 4096
task advance --interactive start
# Implement within the approved scope in the current session, then inspect the changes.
task advance --complete IMPLEMENT
# Run this line from the local host terminal.
task advance --verify-local
```

Wait for `inspect_implementation` and the opaque `interactive_attempt` ID
before starting work in the existing session. The reservation spans CLI
invocations and blocks other participating executions in that checkout,
including executions using another task store. After interactive work stops,
the owner records inspection with `--complete IMPLEMENT` (or `EXECUTE` for
a direct route), or closes a failed attempt with `--interactive failed`.

If publication was interrupted, first confirm that the interactive session
and any implementation processes have stopped. Then run
`task advance --reconcile ATTEMPT_ID` from the owning task and store. Use the
attempt ID from the blocker or the task record. The checkout upgrade checks the confirmed inventory for open records created
before reservations were introduced.

A critical task stops at `obtain_independent_review`. Bring the bound review
from a distinct reviewer and run `task advance --review /absolute/path/to/review.json`.

Daily `advance` runs approved checks only with explicit `--verify-local`
authorization. Run that command from a trusted host terminal with the tools
and permissions required by the contract. A sandboxed session can stop at
`verify_locally` and leave execution to the host. If the sandbox cannot access
the task store, run the task commands from the host too. For a registered handoff through the streaming bridge:

```sh
task advance --register-check unit-tests
```

Run the emitted `verification.command` verbatim from an authorized host shell.
The command includes the registered attempt, artifact paths, and exact
approved argument vector. After it finishes, continue with `task advance`.

Use the contract's exact check ID and argument vector. Current passing receipts
are reused. A failed, incomplete, or stale attempt blocks advancement. After
resolving the cause, explicitly register a fresh attempt and use the bridge.
Before replacement, the controller archives any available bound result on the
previous attempt. Acceptance still uses the latest attempt's current receipt.
For a separately approved recovery contract with a distinct ID, link it to the
original when starting it. Use the same project and task store.

```sh
original_task_id=$task_id
task_id=project-unit-verification-recovery
task start --contract /absolute/path/to/approved-recovery-contract.json \
  --implementer-id worker --recovery-of "$original_task_id"
task economics
```

### Measurement and limits

`task economics` reports the live gate outcome, recorded decision, route,
implementation and verification attempts, timings, requested and observed
model metadata, token and cache counters, memory retrieval counts, and
operator checkpoints. Recovery contracts share a logical task ID with the
original task. Each contract reports its own attempts, identified by their
durable IDs. Recovery contracts keep their own gate decisions and receipt
bindings. Keep the original task record and its approved contract available
in the same store for lineage validation. A recovery contract that inspects existing work leaves the
implementation attempt with the original contract. For new interactive work
under a recovery contract, record `--interactive start` explicitly. Moving
or recreating a checkout can change its task identity.

Native telemetry discovers the rollout in the dedicated home's `sessions`
directory by streamed thread ID, then checks the exact session metadata and
checkout. Ambiguous matches are excluded. The existing reconciler deduplicates
response records and repeated cumulative observations. Measured native usage
requires reconciled counters, a successful recorded process exit, and a
streamed turn-completion event. Interrupted or partial observations remain
provisional and can be refreshed by `advance` without inference. One checkout
can attribute a rollout to only one execution attempt across its task stores.
CLI output uses stable opaque references for all task history entries,
including operator-supplied paths with arbitrary filenames. Session IDs,
thread IDs, rollout paths, and raw history paths stay in private task state.
Existing evidence files retain their contents and locations. Missing counters
appear as `null`. Automatic discovery
covers the supported exec JSONL and standard rollout layout.
Interactive model usage and duration are unknown, and earlier unrecorded
operator actions are outside the recorded history. Billing, quota, savings,
and effects of memory on token usage are outside measurement scope.
[Codex exec events](https://github.com/openai/codex/blob/main/codex-rs/exec/src/exec_events.rs),
[Codex rollout metadata](https://github.com/openai/codex/blob/main/codex-rs/rollout/src/recorder.rs).

Checkpoints and evidence use the existing trusted local store and receipt
guarantees below. Run host checks in a quiescent checkout, including when
using the standalone bridge. Retries, escalation, delegation, commits,
pushes, and deployment require separate operator action.

Run the self-contained smoke test with a disposable project and local fixture
check:

```sh
python3 -m unittest discover -s tests -p test_task.py -k test_daily_workflow_smoke -v
```

## Low-level task lifecycle

Use a developer-approved acceptance contract whose `task_id` matches `--id`.
Task records default to `~/.local/state/aiauto/tasks`. A custom `--store` must
be outside the project. Use the latest returned revision for each update.
The following example assumes an ordinary bounded contract with an approved
`unit-tests` check and the exact executable and arguments shown.

```sh
project=$(pwd -P)
contract=/path/to/developer-approved-contract.json
approved_python=/absolute/path/to/python3
artifacts=$(mktemp -d)
task() { python3 -m aiauto task --project "$project" --id task-42 "$@"; }

task start --contract "$contract" --implementer-id worker
task context --scope . --term API --budget 4096
task resume --expect-revision 1 --complete INSPECT
task resume --expect-revision 2 --complete IMPLEMENT
registration=$(task resume --expect-revision 3 --attempt unit-tests "$artifacts/tests.json")
attempt_id=$(printf '%s\n' "$registration" | python3 -c   'import json, sys; print(json.load(sys.stdin)["attempts"][-1]["attempt_id"])')

python3 -m aiauto_check --project "$project" --contract "$contract" \
  --check-id unit-tests --attempt-id "$attempt_id" \
  --log "$artifacts/tests.log" --receipt "$artifacts/tests.json" \
  -- "$approved_python" -m unittest discover -s tests -q

task resume --expect-revision 4 --complete VERIFY
task finalize --expect-revision 5
```

Record phases only after the work is done. Phase completion is a declaration.
`resume` without an update only reports the next action. Register each check
attempt with a fresh external receipt path before running it. The latest
registered attempt controls each check, including when its receipt is missing,
invalid, failed, interrupted, or stale. Pass the registered `attempt_id` to the
collector. The identity binds the project, task, contract and check. A receipt
from another attempt cannot satisfy the latest one, regardless of execution
order or where it is copied. Standalone receipts remain usable for standalone
verification. Task state from the earlier draft must be recreated. Recover
explicitly with a new registered attempt and fresh artifacts. Unregistered
execution is unknown. The binding assumes trusted operators and provides no
authentication.

Run the disposable CLI smoke test from the checkout:

```sh
./experiments/task_lifecycle_smoke.py
```

For critical work, obtain a bound independent review and register it with
`resume --review FILE --expect-revision N`. The gate still requires the
critical phase sequence. Use `resume --history FILE --expect-revision N` to
link external execution records such as native events or telemetry. These
references are operator-supplied history. Public task output returns opaque
references while the private task record retains the original path. The gate uses current bound
receipts and review evidence. The low-level record commands `start`,
`context`, `resume`, `status`, and `finalize` perform lifecycle and record
operations. Use the separate collector to run approved checks in this
workflow. The `execute` and `advance` commands have their own execution
behavior described here.

`finalize` evaluates the existing gate and records its decision for the current
state. The `assessment` is the live gate result. `last_decision` is historical
when `finalized` is false. `status` and `resume` revalidate against current
project state. A changed contract blocks use of its task record. Supply any
unresolved blockers on each finalization with `--blocker`.

The task store uses locked revision updates and descriptor-relative atomic
record replacement. An interruption before replacement preserves the earlier
revision. Use a quiescent workspace and developer-controlled artifact paths.
Snapshot checks are sequential, and record replacement does not guarantee
directory-entry crash durability. Context uses Verified Project Memory with
an explicit byte budget and applies its instruction inventory rules. Memory
remains subordinate to authority and the approved contract.

### Legacy execution

Run this from the AI-Auto checkout after confirming the checkout upgrade.
The task must already exist. Record
operator-owned phases such as `INSPECT` and `PLAN` before invoking the
implementation phase. Use the revision returned by the preceding command.

```sh
task() { python3 -m aiauto task --project "$project" --id task-42 "$@"; }

# Optional native implementation, when the next phase permits it.
task execute --allow-inference --native-home /path/to/dedicated-home \
  --scope . --term API --budget 4096

# Inspect the implementation and record its phase before continuing.
task resume --expect-revision N --complete IMPLEMENT

# From the trusted host, run the approved checks and record the Quality Gate decision.
task execute
```

The native adapter uses its existing workspace-write sandbox and isolated
home. Use a dedicated home with a configured, authorized Codex runtime.
The controller passes bounded project memory and applicable instructions as
context. Read the returned `next_action` before continuing. A native exit
code is execution evidence. The operator inspects the actual changes and
declares completion. The controller does not retry a native launch or
unconditionally advance an operator-owned phase. After an interruption or
uncertain launch, inspect whether work and processes remain, then acknowledge
that uncertainty explicitly with `task execute --reconcile EXECUTION_ID`.
Reconciliation does not launch another process.

At verification, invoking legacy `execute` from the host authorizes the
approved checks directly. Daily `advance` requires `--verify-local`. Legacy
`execute` registers a fresh, uniquely bound attempt
before executing an unregistered check. It reuses current passing evidence
and stops on a failed, incomplete, interrupted, or stale latest attempt.
Resolve the problem and register a fresh attempt explicitly using the manual
workflow. Critical tasks stop with `obtain_independent_review` until a current
review is registered. The operator establishes reviewer independence.
The controller does not start a review model or accept implementation output
as review evidence.

Native execution attempts retain references to their artifact directories.
Automatic discovery records usage as `measured`, `incomplete`, or
`unavailable`. Use `task execute --usage EXECUTION_ID /path/to/rollout.jsonl`
for a separately collected rollout. Current native records require a match to
the recorded exec identity. A repeated matching observation is idempotent.
For older records without native identity metadata, and for imports using
the literal `review`, the import is an unverified observation excluded from
measured usage. Telemetry is informational for the acceptance gate.

The smoke test uses a disposable project and a fake native adapter:

```sh
./experiments/unified_execution_smoke.py
```

Unified execution coordinates by the validated checkout directory's filesystem
identity. Its shared records live under the local account's home at
`.local/state/aiauto/native-execution`. Selecting a custom task store or
using another path to the same checkout does not select another lock. The
controller acquires the task store lock first, then the nonblocking checkout
lock, then a nonblocking memory lock if context is needed. A busy checkout
returns a blocker. Separate checkout identities can execute concurrently.

The controller records checkout ownership before launch and holds it through
managed cleanup and durable task outcome recording. An interrupted or uncertain
execution leaves a shared marker. Inspect the checkout and any remaining
processes, then reconcile the execution ID from its owning task store. This
also applies when the controller stopped before writing the task's launch
record. A known outcome clears the marker only after recording the result.
The operator must keep these state directories intact and under local control.

During native process creation and cleanup, SIGINT, SIGTERM, and SIGHUP record
cancellation without unwinding ownership. The adapter polls the same child,
terminates its process group, and reaps the direct child before restoring
handlers. This coordinates participating AI-Auto invocations for the same
local account. External agents, SIGKILL, host failure, and independently
detached processes remain outside the guarantee.
