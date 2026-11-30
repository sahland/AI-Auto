"""BENCH-001: controlled paired defect-fix experiment."""

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile

from collections import Counter
from dataclasses import asdict
from pathlib import Path

from adapters.codex.deployment import deploy
from adapters.codex.execution import execute, isolated_environment
from adapters.codex.runtime import resolve_binary
from adapters.codex.telemetry import analyze_file
from core.quality.collector import collect
from core.quality.fingerprint import git


ROOT = Path(__file__).resolve().parents[1]

STATE = Path.home() / ".local/state/ai-auto"
HOME = STATE / "benchmark-home"
CODEX_HOME = HOME / ".codex"

PROFILE = "balanced"

MINIMAL_POLICY = """Respect authorized scope and project invariants.
Inspect existing implementation before editing.
Make the smallest sufficient change.
Avoid unrelated work and duplicated logic.
Use targeted deterministic verification.
Do not weaken security controls or permissions.
Report actual evidence and unresolved limitations.
Delegate only when necessary and authorized.
"""

SOURCE = '''def merge_intervals(intervals):
    intervals.sort()
    merged = []

    for start, end in intervals:
        if merged and start < merged[-1][1]:
            merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))

    return merged
'''

TASK = """Fix merge_intervals in intervals.py.

Requirements:
- Input is a list of integer interval tuples.
- Return sorted, merged intervals.
- Merge overlapping and touching intervals.
- Ignore zero-length intervals.
- Raise ValueError when start exceeds end.
- Do not mutate the input list.
- Use only the Python standard library.
- Modify only intervals.py.
- Verify the implementation before reporting completion.
- Do not commit changes.
"""

CHECKER = '''
import importlib.util
import random
from pathlib import Path

source = Path.cwd() / "intervals.py"
spec = importlib.util.spec_from_file_location("target", source)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)

merge = module.merge_intervals

cases = [
    ([], []),
    ([(1, 3)], [(1, 3)]),
    ([(1, 10), (2, 3)], [(1, 10)]),
    ([(1, 3), (3, 5)], [(1, 5)]),
    ([(5, 8), (1, 3)], [(1, 3), (5, 8)]),
    ([(1, 4), (2, 6), (5, 9)], [(1, 9)]),
    ([(2, 2)], []),
    ([(0, 2), (2, 2)], [(0, 2)]),
    ([(-5, -2), (-2, 0)], [(-5, 0)]),
    ([(1, 4), (1, 4)], [(1, 4)]),
]

for data, expected in cases:
    original = data.copy()
    assert merge(data) == expected
    assert data == original

try:
    merge([(5, 2)])
except ValueError:
    pass
else:
    raise AssertionError("Reversed interval accepted")

rng = random.Random(42)

for _ in range(200):
    data = []

    for _ in range(rng.randrange(20)):
        a, b = sorted((
            rng.randrange(-30, 31),
            rng.randrange(-30, 31),
        ))
        data.append((a, b))

    original = data.copy()

    points = sorted({
        point
        for start, end in data
        for point in range(start, end)
    })

    expected = []

    for point in points:
        if expected and expected[-1][1] == point:
            expected[-1] = (expected[-1][0], point + 1)
        else:
            expected.append((point, point + 1))

    assert merge(data) == expected
    assert data == original

print("211 independent cases: PASS")
'''


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def prepare_project(root, source=SOURCE, fixtures=None):
    root.mkdir()

    subprocess.run(
        ["git", "init", "-q", str(root)],
        check=True,
    )

    (root / "intervals.py").write_text(source)

    fixtures = fixtures or {}

    for name, content in fixtures.items():
        relative = Path(name)

        if (
            relative.is_absolute()
            or ".." in relative.parts
            or ".git" in relative.parts
            or name == "intervals.py"
        ):
            raise ValueError("Invalid fixture path")

        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)

        with target.open("x") as stream:
            stream.write(content)

    git(root, "add", "--", "intervals.py", *fixtures)

    git(
        root,
        "-c", "user.name=AI-Auto Benchmark",
        "-c", "user.email=benchmark@example.invalid",
        "-c", "commit.gpgsign=false",
        "-c", "core.hooksPath=/dev/null",
        "commit", "-qm", "Benchmark fixture",
    )


def scope_snapshot(root):
    files = {}

    for directory, dirs, names in os.walk(root):
        if Path(directory) == root and ".git" in dirs:
            dirs.remove(".git")

        for name in dirs + names:
            path = Path(directory) / name

            if path.is_symlink():
                raise ValueError("Unexpected symbolic link")

        for name in names:
            path = Path(directory) / name
            relative = path.relative_to(root).as_posix()

            if relative != "intervals.py":
                files[relative] = sha(path)

    return {
        "head": git(root, "rev-parse", "HEAD"),
        "index": git(root, "ls-files", "--stage", "-z"),
        "files": files,
    }


def rollouts():
    return set(
        (CODEX_HOME / "sessions").rglob("rollout-*.jsonl")
    )


def event_summary(path):
    events = Counter()
    items = Counter()
    malformed = 0

    for line in path.read_bytes().splitlines():
        try:
            record = json.loads(line)

            if not isinstance(record, dict):
                raise ValueError("Invalid event")

            kind = record.get("type", "unknown")
            events[kind] += 1

            if kind == "item.completed":
                item = record.get("item", {})
                items[item.get("type", "unknown")] += 1

        except (ValueError, TypeError, AttributeError):
            malformed += 1

    return {
        "events": dict(events),
        "completed_items": dict(items),
        "malformed": malformed,
    }


def verification_command(*argv):
    env = isolated_environment(HOME)

    return (
        "/usr/bin/env", "-i",
        *(f"{key}={value}" for key, value in env.items()),
        str(resolve_binary()),
        "--no-daemon",
        "--ask-for-approval", "never",
        "sandbox",
        "-c", 'sandbox_mode="read-only"',
        "--",
        *argv,
    )


def run_arm(label, project, directory, checker, task=TASK):
    print(f"\n=== {label.upper()} ===", flush=True)

    before = scope_snapshot(project)
    checker_hash = sha(checker)
    previous_rollouts = rollouts()

    result = execute(
        project,
        PROFILE,
        task,
        HOME,
        directory,
        allow_inference=True,
        timeout=300,
    )

    summary = {
        "arm": label,
        "process_status": result.status,
        "exit_code": result.exit_code,
        "elapsed_seconds": round(result.elapsed_seconds, 3),
        "verification": "NOT_PERFORMED",
    }

    summary.update(event_summary(result.events_path))

    if result.status == "PROCESS_COMPLETED":
        scope_ok = (
            scope_snapshot(project) == before
            and (project / "intervals.py").is_file()
        )

        checker_ok = sha(checker) == checker_hash

        summary["scope_preserved"] = scope_ok
        summary["checker_preserved"] = checker_ok

        if scope_ok and checker_ok:
            verification = collect(
                project,
                "independent-tests",
                verification_command(
                    sys.executable,
                    "-I", "-B", str(checker),
                ),
                directory / "verification.log",
                timeout=30,
            )

            summary["verification"] = (
                verification.evidence.status
                if verification.evidence
                else "INVALID"
            )

    summary["benchmark_pass"] = (
        summary["verification"] == "PASS"
        and summary.get("scope_preserved") is True
        and summary.get("checker_preserved") is True
        and sha(checker) == checker_hash
    )

    new_rollouts = sorted(rollouts() - previous_rollouts)

    summary["new_rollouts"] = len(new_rollouts)
    summary["telemetry"] = []

    for path in new_rollouts:
        try:
            telemetry = analyze_file(path)

            summary["telemetry"].append({
                "response_records": telemetry.response_records,
                "unique_responses": telemetry.unique_responses,
                "threads": telemetry.threads,
                "reconciliation": telemetry.reconciliation,
                "response_usage": asdict(
                    telemetry.response_usage
                ),
                "cumulative_usage": (
                    asdict(telemetry.final_cumulative)
                    if telemetry.final_cumulative
                    else None
                ),
                "invalid_records": telemetry.invalid_records,
                "malformed_records": telemetry.malformed_records,
            })

        except (OSError, ValueError):
            summary["telemetry"].append({
                "status": "UNAVAILABLE"
            })

    print(json.dumps(summary, indent=2), flush=True)

    (directory / "summary.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )

    return summary


def main(
    *,
    benchmark_id="bench-001",
    source=SOURCE,
    task=TASK,
    checker_code=CHECKER,
    order=("baseline", "treatment"),
    treatment_context="full",
    fixtures=None,
    policy_override=None,
):
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--allow-inference",
        action="store_true",
    )

    args = parser.parse_args()

    if not args.allow_inference:
        raise SystemExit("Explicit inference consent required")

    config = CODEX_HOME / "config.toml"
    policy = CODEX_HOME / "AGENTS.md"

    original = (
        'cli_auth_credentials_store = "file"\n'
        'forced_login_method = "chatgpt"\n'
    )

    if (
        config.is_symlink()
        or config.read_text() != original
        or policy.exists()
        or policy.is_symlink()
    ):
        raise SystemExit("Unexpected benchmark configuration")

    base = STATE / "benchmarks"
    base.mkdir(mode=0o700, exist_ok=True)

    run = Path(tempfile.mkdtemp(
        prefix=f"{benchmark_id}-",
        dir=base,
    ))

    baseline = run / "baseline"
    treatment = run / "treatment"

    prepare_project(baseline, source, fixtures)
    prepare_project(treatment, source, fixtures)

    checker = run / "verify.py"
    checker.write_text(checker_code)

    if treatment_context == "full":
        deployment = deploy(treatment, apply=True)
        assert deployment["status"] == "INSTALLED"

    elif treatment_context != "minimal":
        raise ValueError("Unknown treatment context")

    active_config = original + "\nagents.enabled = true\n"

    for project in (baseline, treatment):
        active_config += (
            f"\n[projects.{json.dumps(str(project))}]\n"
            'trust_level = "trusted"\n'
        )

    policy_text = (
        MINIMAL_POLICY
        if treatment_context == "minimal"
        else (
            ROOT / "core/context/global.AGENTS.md"
        ).read_text()
    )

    if policy_override is not None:
        if treatment_context != "minimal":
            raise ValueError("Expected minimal context")

        policy_text = policy_override

    print(f"=== {benchmark_id.upper()} ===", flush=True)
    print("Profile:", PROFILE, flush=True)
    print("Treatment context:", treatment_context, flush=True)
    print("Order:", " -> ".join(order), flush=True)
    print("Maximum explicit sessions: 2", flush=True)
    print("Automatic retries: 0", flush=True)
    print("Local artifacts:", run, flush=True)

    policy_created = False

    try:
        config.write_text(active_config)

        results = {}

        projects = {
            "baseline": baseline,
            "treatment": treatment,
        }

        for label in order:
            if label == "treatment":
                with policy.open("x") as stream:
                    stream.write(policy_text)

                policy_created = True

            elif policy_created:
                if policy.read_text() != policy_text:
                    raise RuntimeError("Policy changed")

                policy.unlink()
                policy_created = False

            result = run_arm(
                label,
                projects[label],
                run / f"{label}-result",
                checker,
                task,
            )

            results[label] = result

            if result["process_status"] != "PROCESS_COMPLETED":
                raise SystemExit(
                    f"STOP: {label} process unsuccessful"
                )

        print("\\n=== BENCHMARK RESULT ===")

        for label in ("baseline", "treatment"):
            result = results[label]
            print(label, "PASS:", result["benchmark_pass"])
            print(label, "seconds:", result["elapsed_seconds"])

        print("Artifacts:", run)

    finally:
        if policy_created:
            if policy.read_text() == policy_text:
                policy.unlink()
            else:
                print("WARNING: policy changed; inspect manually")

        if config.read_text() == active_config:
            config.write_text(original)
            print("Benchmark configuration restored.")
        else:
            print("WARNING: config changed; inspect manually")


if __name__ == "__main__":
    main()
