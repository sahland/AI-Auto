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

- Mechanical: no model.
- Bounded implementation: Terra Low candidate.
- General implementation: Sol Low.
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

## Operating limitations

- No automatic production deployment.
- No automatic retries or escalation.
- No global configuration installation.
- No comprehensive worker isolation guarantee.
- No proven universal token savings.
- No fully integrated general-purpose execution controller.
- FullBuy pilot deferred.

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

## Durable task lifecycle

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

task resume
task resume --expect-revision 4 --complete VERIFY
task finalize --expect-revision 5
task status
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
references are operator-supplied history. They do not satisfy checks or show
that the history is complete. Run native execution and telemetry analysis
separately when authorized. Task commands never start model inference, run
verification commands, or expand permissions.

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

### Execute an approved task

Run this from the AI-Auto checkout. The task must already exist. Record
operator-owned phases such as `INSPECT` and `PLAN` before invoking the
implementation phase. Use the revision returned by the preceding command.

```sh
task() { python3 -m aiauto task --project "$project" --id task-42 "$@"; }

# Optional native implementation, when the next phase permits it.
task execute --allow-inference --native-home /path/to/dedicated-home \
  --scope . --term API --budget 4096

# Inspect the implementation and record its phase before continuing.
task resume --expect-revision N --complete IMPLEMENT

# Run newly required checks and record the Quality Gate decision.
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

At verification, the controller registers a fresh, uniquely bound attempt
before executing an unregistered check. It reuses current passing evidence
and stops on a failed, incomplete, interrupted, or stale latest attempt.
Resolve the problem and register a fresh attempt explicitly using the manual
workflow. Critical tasks stop with `obtain_independent_review` until a current
review is registered. The operator establishes reviewer independence.
The controller does not start a review model or accept implementation output
as review evidence.

Native execution attempts retain references to their artifact directories.
The controller parses available usage, recording `measured`, `incomplete`,
or `unavailable`. To link a separately collected rollout, including one from
a failed implementation or a registered review, use
`task execute --usage EXECUTION_ID_OR_REVIEW /path/to/rollout.jsonl`.
Use the literal `review` for the current registered review. The operator
establishes that a supplied rollout belongs to that session. These records
do not affect acceptance.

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
