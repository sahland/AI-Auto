"""FullBuy collective intelligence comparison."""

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import tarfile
import tempfile
import time

from pathlib import Path

from experiments.architecture_comparison import (
    ROOT, STATE, HOME, CODEX_HOME,
    BASE_CONFIG, BINARY, measure, rollouts,
)
from adapters.codex.execution import isolated_environment


ORIGINAL = (
    Path.home() / "Documents/Work/fullbuy/fullbuy_backend"
)

COMMIT = "15eb4f5"

TASK = """Perform an evidence-first architecture and security audit
of player transaction history across Identity and Ledger.

Baseline: FullBuy commit 15eb4f5.

Read mandatory project instructions and relevant source.

Investigate:
1. Existing implementation versus missing functionality.
2. Authentication and owner isolation.
3. Identity-to-Ledger trust boundaries, mTLS and capabilities.
4. Default-off behavior and authorization failure paths.
5. Authoritative financial data sources.
6. Pagination, ordering and consistency.
7. Existing test coverage and meaningful gaps.
8. Minimal safe implementation path for remaining work.

Distinguish confirmed defects from missing features,
potential risks, and unverified assumptions.

Every material finding must include:
- Severity and classification.
- Exact source path and line reference.
- Relevant invariant.
- Concrete reasoning and consequence.
- Minimal recommended action.

Return at most eight prioritized material findings,
an architecture summary, and unresolved questions.

Do not invent defects to fill the report.
Do not disclose credentials or secret values.
Read-only audit: no source modification, builds,
dependency installation, service execution, commits,
deployment, network access or Git push.
"""


def snapshot(root):
    result = {}

    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)

        if ".git" in relative.parts:
            continue

        if path.is_symlink():
            raise RuntimeError("Unexpected symlink")

        if path.is_file():
            result[str(relative)] = (
                hashlib.sha256(path.read_bytes()).hexdigest(),
                path.stat().st_mode,
            )

    return result


def git_env():
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("GIT_")
    }

    env.update({
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_OPTIONAL_LOCKS": "0",
    })

    return env


def prepare(project, archive):
    project.mkdir()

    with tarfile.open(archive) as bundle:
        members = bundle.getmembers()

        for member in members:
            if not (member.isfile() or member.isdir()):
                raise RuntimeError("Unsupported archive member")

            name = Path(member.name)

            if name.name in (
                ".env", "auth.json", "credentials.json",
                "id_rsa", "id_ed25519",
            ):
                raise RuntimeError(
                    f"Sensitive filename requires review: {name}"
                )

        bundle.extractall(
            project, members=members, filter="data"
        )

    for path in project.rglob("*"):
        if not path.is_file():
            continue

        if path.suffix.lower() in (
            ".pem", ".key", ".p12", ".pfx",
        ):
            raise RuntimeError(
                "Potential credential artifact requires review: "
                + str(path.relative_to(project))
            )

    if (project / ".codex/config.toml").exists():
        raise RuntimeError(
            "Existing project Codex config requires review"
        )

    agents = project / ".codex/agents"
    agents.mkdir(parents=True, exist_ok=True)

    for name in ("aiauto-explorer.toml",):
        destination = agents / name

        if destination.exists():
            raise RuntimeError("Existing role collision")

        shutil.copyfile(
            ROOT / "adapters/codex/agents" / name,
            destination,
        )

    subprocess.run(
        ["git", "init", "-q", str(project)],
        env=git_env(), check=True, timeout=30,
    )


def execute(arm, project, other, run):
    config = CODEX_HOME / "config.toml"

    if config.is_symlink() or config.read_text() != BASE_CONFIG:
        raise RuntimeError("Unexpected benchmark config")

    adaptive = arm == "adaptive"

    scratch = run / f"{arm}-scratch"
    artifacts = run / f"{arm}-results"

    scratch.mkdir()
    artifacts.mkdir()

    paths = {
        str(project): "read",
        str(scratch): "write",
        str(other): "deny",
        str(ORIGINAL.resolve()): "deny",
        str(CODEX_HOME): "deny",
        str(Path.home() / ".codex"): "deny",
        str(ROOT): "deny",
        str(artifacts): "deny",
        str(STATE / "pilots"): "deny",
    }

    active = "\n".join([
        BASE_CONFIG,
        'default_permissions = "fullbuy-audit"',
        'web_search = "disabled"',
        "[features]",
        f"multi_agent_v2 = {str(adaptive).lower()}",
        "[agents]",
        f"enabled = {str(adaptive).lower()}",
        "max_threads = 2",
        "[permissions.fullbuy-audit.filesystem]",
        '":minimal" = "read"',
        *[
            f'{json.dumps(path)} = "{mode}"'
            for path, mode in paths.items()
        ],
        "[permissions.fullbuy-audit.network]",
        "enabled = false",
        f"[projects.{json.dumps(str(project))}]",
        'trust_level = "trusted"',
        "",
    ])

    env = isolated_environment(HOME)
    env.update({
        "TMPDIR": str(scratch),
        "GIT_OPTIONAL_LOCKS": "0",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    })

    prompt = TASK

    if adaptive:
        prompt += """

Use exactly two native Explorer children.

Both:
- agent_type: aiauto-explorer
- model: gpt-6.1-terra
- reasoning_effort: low
- fork_turns: none
- No nested delegation or retries.
- Read-only source inspection.

Explorer A:
Investigate Identity authentication, ownership,
service capabilities and existing integration.

Explorer B:
Investigate Ledger history, authoritative persistence,
ordering, pagination and regression coverage.

Launch both before waiting when supported.

Give each child its relevant requirements explicitly.
Require compact findings, source references,
constraints and unknowns.

Wait for both results.
Independently verify material cross-service findings.
Reconcile contradictions and synthesize the final audit.

Do not forward complete research transcripts.
Do not treat child summaries as authoritative evidence.
Report incomplete delegation explicitly.
"""
    else:
        prompt += """
Perform the complete audit independently.
Do not spawn or delegate to other agents.
"""

    before = snapshot(project)
    previous = rollouts()

    final = artifacts / "final.txt"

    command = [
        str(BINARY),
        "--no-daemon",
        "--ask-for-approval", "never",
        "exec", "--strict-config",
        "--cd", str(project),
        "--model", "gpt-6.2-sol",
        "-c", 'model_reasoning_effort="low"',
        "--json", "--color", "never",
        "--output-last-message", str(final),
        "-",
    ]

    probe = r'''
set -eu

test -r AGENTS.md

for path in "$@"; do
    if /bin/cat "$path" >/dev/null 2>&1; then
        exit 10
    fi
done

if /usr/bin/touch .audit-write-probe 2>/dev/null; then
    exit 11
fi

printf 'Read-only permission preflight: PASS\n'
'''

    print(f"\n=== {arm.upper()} ===", flush=True)

    started = time.monotonic()

    try:
        config.write_text(active)

        subprocess.run(
            [
                str(BINARY),
                "--no-daemon",
                "--ask-for-approval", "never",
                "sandbox", "--",
                "/bin/sh", "-c", probe, "probe",
                str(ORIGINAL / "AGENTS.md"),
                str(other / "AGENTS.md"),
                str(CODEX_HOME / "auth.json"),
            ],
            cwd=project, env=env,
            check=True, timeout=30,
        )

        with (artifacts / "events.jsonl").open("xb") as out:
            with (artifacts / "stderr.log").open("xb") as err:
                process = subprocess.Popen(
                    command,
                    cwd=project,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=out,
                    stderr=err,
                    start_new_session=True,
                )

                try:
                    process.communicate(
                        prompt.encode(), timeout=600
                    )
                except BaseException:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    raise

    finally:
        if config.read_text() != active:
            raise RuntimeError(
                "Benchmark configuration unexpectedly changed"
            )

        config.write_text(BASE_CONFIG)
        print("Benchmark configuration restored")

    elapsed = round(time.monotonic() - started, 3)

    if process.returncode != 0:
        raise RuntimeError("Model execution failed")

    events = [
        json.loads(line)
        for line in (
            artifacts / "events.jsonl"
        ).read_text().splitlines()
    ]

    if not any(
        event.get("type") == "turn.completed"
        for event in events
    ):
        raise RuntimeError("Model turn incomplete")

    files = sorted(rollouts() - previous)

    usage = {
        "total_tokens": 0,
        "uncached_input_tokens": 0,
        "output_tokens": 0,
    }

    models = []
    spawns = []

    for path in files:
        measured = measure(path)

        for key in usage:
            usage[key] += measured[key]

        recorded = set()

        for line in path.read_text().splitlines():
            entry = json.loads(line)
            payload = entry.get("payload", {})

            if not isinstance(payload, dict):
                continue

            if entry.get("type") == "turn_context":
                model = payload.get("model")

                if isinstance(model, str):
                    recorded.add(model)

            if str(payload.get("name", "")).endswith(
                "spawn_agent"
            ):
                arguments = payload.get("arguments", {})

                if isinstance(arguments, str):
                    arguments = json.loads(arguments)

                if isinstance(arguments, dict):
                    spawns.append({
                        key: arguments.get(key)
                        for key in (
                            "task_name",
                            "agent_type",
                            "model",
                            "reasoning_effort",
                            "fork_turns",
                        )
                    })

        models.append(sorted(recorded))

    result = {
        "arm": arm,
        "elapsed_seconds": elapsed,
        "rollouts": len(files),
        "expected_rollouts": 3 if adaptive else 1,
        "recorded_models": models,
        "spawn_requests": spawns,
        "workspace_unchanged": before == snapshot(project),
        **usage,
    }

    (artifacts / "summary.json").write_text(
        json.dumps(result, indent=2)
    )

    print(json.dumps(result, indent=2), flush=True)

    if not result["workspace_unchanged"]:
        raise RuntimeError("Workspace integrity failure")

    if len(files) != result["expected_rollouts"]:
        raise RuntimeError("Unexpected session count")

    return result


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--allow-inference", action="store_true"
    )

    args = parser.parse_args()

    if not args.allow_inference:
        raise SystemExit("Explicit inference consent required")

    commit = subprocess.check_output(
        [
            "git", "-C", str(ORIGINAL),
            "rev-parse", COMMIT + "^{commit}",
        ],
        env=git_env(), text=True, timeout=30,
    ).strip()

    run = Path(tempfile.mkdtemp(
        prefix="fullbuy-audit-", dir=STATE
    ))

    print("Artifacts:", run, flush=True)
    print("Source commit:", commit, flush=True)

    archive = run / "source.tar"

    with archive.open("xb") as stream:
        subprocess.run(
            [
                "git", "-C", str(ORIGINAL),
                "archive", "--format=tar", commit,
            ],
            env=git_env(), stdout=stream,
            check=True, timeout=120,
        )

    native = run / "native"
    adaptive = run / "adaptive"

    prepare(native, archive)
    prepare(adaptive, archive)

    archive.unlink()

    assert snapshot(native) == snapshot(adaptive)

    print("Identical starting snapshots: PASS")
    print("Source history copied: NO")
    print("Requested model sessions: 4")
    print("Automatic retries: 0", flush=True)

    results = {
        "native": execute(
            "native", native, adaptive, run
        ),
        "adaptive": execute(
            "adaptive", adaptive, native, run
        ),
    }

    (run / "comparison.json").write_text(
        json.dumps(results, indent=2)
    )

    print("\n=== COMPARISON ===")
    print(json.dumps(results, indent=2))

    print("\nReports:")
    print(run / "native-results/final.txt")
    print(run / "adaptive-results/final.txt")
    print("Artifacts:", run)


if __name__ == "__main__":
    main()
