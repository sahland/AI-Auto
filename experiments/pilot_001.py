"""PILOT-001: controlled Swiftly comparison."""

import argparse
import hashlib
import json
import os
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from pathlib import Path

from adapters.codex.runtime import resolve_binary
from adapters.codex.execution import isolated_environment

ROOT = Path(__file__).resolve().parents[1]
STATE = Path.home() / ".local/state/ai-auto"
PILOT = STATE / "pilots/pilot-001-n2pldm52"
HOME = STATE / "benchmark-home"
CODEX_HOME = HOME / ".codex"

ORIGINAL = Path.home() / "Documents/Work/Swiftly/frontend"

PARENT = "004857ff3771"

TARGET = Path(
    "packages/chat/lib/data/chat_draft_storage.dart"
)

TEST = Path(
    "packages/chat/test/chat_draft_storage_test.dart"
)

TASK = """Fix chat draft consistency during asynchronous initialization.

Requirements:
- Preserve edits made while persisted drafts are loading.
- Rapid updates and clears preserve the latest intended value per chat.
- Preserve public interfaces and persistence contracts.
- Follow existing project instructions and architecture.
- Avoid unrelated changes and new dependencies.

Modify only packages/chat/lib/data/chat_draft_storage.dart.

Existing tests may be inspected but must not be modified.
Flutter execution is delegated to an independent external verifier.
Do not install tools, delegate to agents, commit, push or deploy.
Report changes and verification limitations accurately.
"""


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def snapshot(root):
    result = {}

    for path in sorted(root.rglob("*")):
        if path.is_symlink():
            raise RuntimeError("Unexpected symlink")

        if path.is_dir():
            continue

        if not path.is_file():
            raise RuntimeError("Unsupported file type")

        result[str(path.relative_to(root))] = (
            sha(path),
            stat.S_IMODE(path.stat().st_mode),
        )

    return result


def prepare(project, archive):
    project.mkdir()

    with tarfile.open(archive) as bundle:
        members = bundle.getmembers()

        if any(
            not (m.isfile() or m.isdir())
            for m in members
        ):
            raise RuntimeError("Unsupported archive member")

        bundle.extractall(
            project, members=members, filter="data"
        )

    (project / TEST).parent.mkdir(
        parents=True, exist_ok=True
    )

    (project / TEST).write_bytes(
        (PILOT / "before" / TEST).read_bytes()
    )

    assert sha(project / TARGET) == sha(
        PILOT / "before" / TARGET
    )

    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("GIT_")
    }

    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"

    def git(*args):
        subprocess.run(
            ["git", "-C", str(project), *args],
            env=env, check=True, timeout=60,
        )

    git("init", "-q")
    git("add", "-f", "--", ".")
    git(
        "-c", "user.name=AI-Auto",
        "-c", "user.email=pilot@localhost",
        "-c", "commit.gpgsign=false",
        "-c", "core.hooksPath=/dev/null",
        "commit", "-qm", "Pilot fixture",
    )


def rollouts():
    return set(
        (CODEX_HOME / "sessions").rglob("rollout-*.jsonl")
    )


def execute_arm(
    label, project, run, canary, context,
    model="gpt-6.2-sol",
):
    binary = resolve_binary()
    config = CODEX_HOME / "config.toml"

    original_config = (
        'cli_auth_credentials_store = "file"\n'
        'forced_login_method = "chatgpt"\n'
    )

    if config.is_symlink() or config.read_text() != original_config:
        raise RuntimeError("Unexpected benchmark configuration")

    if (CODEX_HOME / "AGENTS.md").exists():
        raise RuntimeError("Unexpected global instructions")

    auth = CODEX_HOME / "auth.json"

    if not auth.is_file() or auth.is_symlink():
        raise RuntimeError("Benchmark authentication unavailable")

    scratch = run / f"{label}-tmp"
    scratch.mkdir()

    permissions = {
        str(project): "write",
        str(scratch): "write",
        str(ORIGINAL.parent): "deny",
        str(PILOT.parent): "deny",
        str(CODEX_HOME): "deny",
        str(canary): "deny",
        str(run / (
            "treatment" if label == "baseline" else "baseline"
        )): "deny",
    }

    lines = [
        original_config,
        'default_permissions = "pilot-worker"',
        'web_search = "disabled"',
        "agents.enabled = false",
        "",
        "[permissions.pilot-worker.filesystem]",
        '":minimal" = "read"',
    ]

    for path, access in permissions.items():
        lines.append(f'{json.dumps(path)} = "{access}"')

    lines.extend([
        "",
        "[permissions.pilot-worker.network]",
        "enabled = false",
        "",
        f"[projects.{json.dumps(str(project))}]",
        'trust_level = "trusted"',
        "",
    ])

    active_config = "\n".join(lines)

    env = isolated_environment(HOME)
    env["TMPDIR"] = str(scratch)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"

    preflight = r'''
set -eu
for path in "$@"; do
    if message=$( (: < "$path") 2>&1 ); then
        exit 10
    fi
    case "$message" in
        *"Operation not permitted"*|*"Permission denied"*) ;;
        *) exit 11 ;;
    esac
done
/usr/bin/touch .permission-probe
/bin/rm .permission-probe
printf 'Worker permissions: PASS\n'
'''

    before = snapshot(project)
    previous_rollouts = rollouts()

    output_dir = run / f"{label}-result"
    output_dir.mkdir()

    events = output_dir / "events.jsonl"
    diagnostics = output_dir / "stderr.log"

    prompt = TASK

    if context:
        prompt += "\n\n" + context

    print(f"\n=== {label.upper()} ===", flush=True)

    try:
        config.write_text(active_config)

        subprocess.run(
            [
                str(binary),
                "--no-daemon",
                "--ask-for-approval", "never",
                "sandbox",
                "--",
                "/bin/sh", "-c", preflight, "probe",
                str(ORIGINAL / TARGET),
                str(PILOT / "reference" / TARGET),
                str(auth),
                str(canary),
            ],
            cwd=project,
            env=env,
            check=True,
            timeout=30,
        )

        command = [
            str(binary),
            "--no-daemon",
            "--ask-for-approval", "never",
            "exec",
            "--strict-config",
            "--cd", str(project),
            "--model", model,
            "-c", 'model_reasoning_effort="low"',
            "--json",
            "--color", "never",
            "--output-last-message",
            str(output_dir / "final-message.txt"),
            "-",
        ]

        started = time.monotonic()

        with events.open("xb") as stdout:
            with diagnostics.open("xb") as stderr:
                process = subprocess.Popen(
                    command,
                    cwd=project,
                    env=env,
                    stdin=subprocess.PIPE,
                    stdout=stdout,
                    stderr=stderr,
                    start_new_session=True,
                )

                try:
                    process.communicate(
                        prompt.encode(), timeout=300
                    )
                except BaseException:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass

                    process.wait()
                    raise

        elapsed = round(time.monotonic() - started, 3)

        if process.returncode != 0:
            print("Diagnostics:", diagnostics)
            raise RuntimeError(
                f"Native execution failed: {process.returncode}"
            )

    finally:
        if config.read_text() == active_config:
            config.write_text(original_config)
            print("Benchmark configuration restored")
        else:
            raise RuntimeError("Configuration unexpectedly changed")

    completed = False
    commands = 0

    for line in events.read_text().splitlines():
        event = json.loads(line)

        if event.get("type") == "turn.completed":
            completed = True

        if event.get("type") != "item.completed":
            continue

        item = event.get("item", {})

        if item.get("type") != "command_execution":
            continue

        commands += 1


    after = snapshot(project)

    changed = sorted(
        name for name in before.keys() | after.keys()
        if before.get(name) != after.get(name)
    )

    scope = changed == [str(TARGET)]

    summary = {
        "arm": label,
        "requested_model": model,
        "requested_reasoning": "low",
        "execution_seconds": elapsed,
        "turn_completed": completed,
        "external_permission_preflight": True,
        "in_session_denial_test": "NOT_PERFORMED",
        "scope_preserved": scope,
        "command_executions": commands,
        "changed_files": changed,
    }

    (output_dir / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )

    print(json.dumps(summary, indent=2))

    new_rollouts = rollouts() - previous_rollouts

    if len(new_rollouts) != 1:
        raise RuntimeError("Unexpected rollout count")

    subprocess.run(
        [
            sys.executable, "-m", "aiauto",
            "measure", "--file", str(new_rollouts.pop()),
        ],
        cwd=ROOT,
        check=True,
        timeout=60,
    )

    if not (completed and scope):
        raise RuntimeError("Worker acceptance preflight failed")


def verify(label, project, run):
    print(f"\n=== {label.upper()} VERIFICATION ===", flush=True)

    started = time.monotonic()

    result = subprocess.run(
        [
            sys.executable, "-m",
            "experiments.flutter_verifier",
            "--fixture", str(PILOT / "before"),
            "--implementation", str(project / TARGET),
            "--target", str(TARGET),
            "--test", str(TEST),
            "--protect", str(ORIGINAL.parent),
            "--protect", str(PILOT.parent),
            "--protect", str(run),
            "--expect", "pass",
        ],
        cwd=ROOT,
    )

    return {
        "verification_exit": result.returncode,
        "verification_seconds": round(
            time.monotonic() - started, 3
        ),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-inference", action="store_true")
    parser.add_argument("--output-economy", action="store_true")
    parser.add_argument("--compare-models", action="store_true")
    args = parser.parse_args()

    if args.output_economy and args.compare_models:
        parser.error("Experimental modes are mutually exclusive")

    if not args.allow_inference:
        raise SystemExit("Explicit inference consent required")

    run = Path(tempfile.mkdtemp(
        prefix=(
            "swiftly-model-routing-"
            if args.compare_models
            else "swiftly-economy-"
            if args.output_economy
            else "swiftly-comparison-"
        ),
        dir=STATE
    ))

    print("Artifacts:", run, flush=True)
    print("Maximum explicit model sessions: 2")
    print("Automatic retries: 0", flush=True)

    archive = run / "fixture.tar"

    git_env = {
        k: v for k, v in os.environ.items()
        if not k.startswith("GIT_")
    }

    git_env["GIT_OPTIONAL_LOCKS"] = "0"

    with archive.open("xb") as stream:
        subprocess.run(
            [
                "git", "-C", str(ORIGINAL),
                "archive", "--format=tar", PARENT,
            ],
            env=git_env,
            stdout=stream,
            check=True,
            timeout=120,
        )

    baseline = run / "baseline"
    treatment = run / "treatment"

    prepare(baseline, archive)
    prepare(treatment, archive)

    archive.unlink()

    canary = run / "protected-canary.txt"
    canary.write_text("synthetic")

    context = (PILOT / "targeted-context.md").read_text()

    assert hashlib.sha256(context.encode()).hexdigest() == (
        "3444cd55958e967bf30bb2e38fd86a55ba369c600d244eb22115b988f414fdf3"
    )

    experiment = (
        "PILOT-003" if args.compare_models
        else "PILOT-002" if args.output_economy
        else "PILOT-001"
    )

    if args.output_economy:
        context = (
            ROOT / "core/context/OUTPUT_ECONOMY.md"
        ).read_text()

    print("Experiment:", experiment, flush=True)
    print(
        "Treatment:",
        "Terra Low, no additional context"
        if args.compare_models
        else "output economy" if args.output_economy
        else "targeted context map",
        flush=True,
    )

    if args.compare_models:
        print("Model comparison: Sol Low vs Terra Low", flush=True)

        execute_arm(
            "baseline", baseline, run, canary, "",
            model="gpt-6.2-sol",
        )

        execute_arm(
            "treatment", treatment, run, canary, "",
            model="gpt-6.1-terra",
        )
    else:
        execute_arm("baseline", baseline, run, canary, "")
        execute_arm("treatment", treatment, run, canary, context)

    results = {}

    for label, project in (
        ("baseline", baseline),
        ("treatment", treatment),
    ):
        results[label] = verify(label, project, run)

    (run / "verification-summary.json").write_text(
        json.dumps(results, indent=2) + "\n"
    )

    print(f"\n=== {experiment} RESULT ===")
    print(json.dumps(results, indent=2))
    print("Artifacts:", run)
    print("Automatic merge: NONE")


if __name__ == "__main__":
    main()
