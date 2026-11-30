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
