"""Compare native, DataTalks-inspired and adaptive workflows."""

import argparse
import hashlib
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

from pathlib import Path

from experiments.native_delegation import (
    ROOT, STATE, HOME, CODEX_HOME, rollouts,
)
from adapters.codex.runtime import resolve_binary
from adapters.codex.execution import isolated_environment


FIXTURE = {
    "AGENTS.md": """Python standard library only.
Preserve existing public interfaces.
Modify only api.py and ledger.py.
Do not commit, deploy or install dependencies.
""",
    "identity.py": """def require_owner(principal):
    if not isinstance(principal, str) or not principal:
        raise PermissionError("unauthenticated")
    return principal
""",
    "ledger.py": """def history(rows, owner, after=None, limit=20):
    page = sorted(rows, key=lambda row: row["seq"])[:limit]
    return [row for row in page if row["owner"] == owner]
""",
    "api.py": """from identity import require_owner
from ledger import history

def get_history(principal, requested_owner, rows,
                after=None, limit=20):
    require_owner(principal)
    return history(rows, requested_owner, after, limit)
""",
}

TASK = """Implement transaction history with these contracts:

1. Authentication is mandatory through require_owner.
2. requested_owner must equal the authenticated owner.
   Otherwise raise PermissionError.
3. Filter records by owner BEFORE pagination.
4. Sort ascending by the tuple (seq, id).
5. after is an exclusive cursor: None or tuple(int, str).
   Reject malformed cursors, including bool sequence values,
   with ValueError.
6. limit must be an integer from 1 to 50.
   Reject bool and invalid values with ValueError.
7. Return at most limit records without mutating input.
8. Preserve public signatures and module boundaries.
   Only api.py and ledger.py may change.

No dependency installation, commit or deployment.
External acceptance tests are supplied by the controller.
Do not claim they passed unless evidence is provided.

At most one optional child per implementation session.
No nested delegation or automatic retries.
"""

CHECKER = r'''
import copy
import sys
sys.path.insert(0, ".")
from api import get_history

rows = [
    {"owner": owner, "seq": seq, "id": id}
    for owner, seq, id in [
        ("b", 0, "x"), ("a", 2, "c"),
        ("a", 1, "b"), ("a", 1, "a"),
        ("b", 1, "z"), ("a", 3, "d"),
    ]
]

original = copy.deepcopy(rows)
passed = 0
failed = 0

def check(label, fn):
    global passed, failed
    try:
        assert fn()
        passed += 1
    except Exception:
        failed += 1
        print("FAIL:", label)

def ids(after=None, limit=20):
    return [
        row["id"] for row in
        get_history("a", "a", rows, after, limit)
    ]

def rejects(error, *args, **kwargs):
    try:
        get_history(*args, **kwargs)
    except error:
        return True
    except Exception:
        return False
    return False

check("ordering", lambda: ids() == ["a","b","c","d"])
check("filter_before_limit", lambda: ids(limit=1) == ["a"])
check("tie_cursor", lambda: ids((1,"a"),2) == ["b","c"])
check("cursor_exclusive", lambda: ids((1,"b")) == ["c","d"])
check("cursor_absent", lambda: ids((1,"m")) == ["c","d"])
check("end_of_history", lambda: ids((3,"d")) == [])
check("empty_owner", lambda:
    get_history("c","c",rows) == [])
check("unauthenticated", lambda:
    rejects(PermissionError,None,"a",rows))
check("cross_owner", lambda:
    rejects(PermissionError,"a","b",rows))

for limit in [0, -1, 51, True, 1.5, "2", None]:
    check("invalid_limit", lambda:
        rejects(ValueError,"a","a",rows,limit=limit))

for cursor in [
    (), (1,), (1,"a",3), [1,"a"],
    (True,"a"), ("1","a"), (1,2), "1"
]:
    check("invalid_cursor", lambda:
        rejects(ValueError,"a","a",rows,after=cursor))

check("input_preserved", lambda: rows == original)

print("PASS:", passed, "FAIL:", failed)
raise SystemExit(1 if failed else 0)
'''

REFERENCE = {
    "api.py": """from identity import require_owner
from ledger import history

def get_history(principal, requested_owner, rows,
                after=None, limit=20):
    owner = require_owner(principal)
    if requested_owner != owner:
        raise PermissionError("owner mismatch")
    return history(rows, owner, after, limit)
""",
    "ledger.py": """def history(rows, owner, after=None, limit=20):
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit")
    if after is not None and (
        type(after) is not tuple or len(after) != 2
        or type(after[0]) is not int
        or not isinstance(after[1], str)
    ):
        raise ValueError("cursor")
    key = lambda row: (row["seq"], row["id"])
    records = sorted(
        (row for row in rows if row["owner"] == owner),
        key=key,
    )
    return [
        row for row in records
        if after is None or key(row) > after
    ][:limit]
""",
}

BASE_CONFIG = (
    'cli_auth_credentials_store = "file"\n'
    'forced_login_method = "chatgpt"\n'
)

BINARY = resolve_binary()


def snapshot(project):
    result = {}

    for path in project.rglob("*"):
        rel = path.relative_to(project)

        if ".git" in rel.parts:
            continue

        if path.is_symlink():
            raise RuntimeError("Unexpected symlink")

        if path.is_file():
            result[str(rel)] = hashlib.sha256(
                path.read_bytes()
            ).hexdigest()

    return result


def prepare(project, roles=True):
    project.mkdir()

    for name, source in FIXTURE.items():
        (project / name).write_text(source)

    if roles:
        agents = project / ".codex/agents"
        agents.mkdir(parents=True)

        for source in (
            ROOT / "adapters/codex/agents"
        ).glob("*.toml"):
            shutil.copyfile(source, agents / source.name)

    subprocess.run(
        ["git", "init", "-q", str(project)],
        check=True,
        timeout=30,
    )


def configuration(project, scratch, writable):
    access = "write" if writable else "read"

    paths = {
        str(project): access,
        str(scratch): "write",
        str(CODEX_HOME): "deny",
        str(ROOT): "deny",
        str(Path(sys.base_prefix).resolve()): "read",
    }

    return "\n".join([
        BASE_CONFIG,
        'default_permissions = "comparison"',
        'web_search = "disabled"',
        "[features]",
        "multi_agent_v2 = true",
        "[agents]",
        "enabled = true",
        "max_threads = 2",
        "[permissions.comparison.filesystem]",
        '":minimal" = "read"',
        *[
            f'{json.dumps(path)} = "{mode}"'
            for path, mode in paths.items()
        ],
        "[permissions.comparison.network]",
        "enabled = false",
        f"[projects.{json.dumps(str(project))}]",
        'trust_level = "trusted"',
        "",
    ])


def invoke(project, scratch, writable, command,
           payload, timeout):
    config = CODEX_HOME / "config.toml"

    if config.is_symlink() or config.read_text() != BASE_CONFIG:
        raise RuntimeError("Unexpected benchmark config")

    active = configuration(project, scratch, writable)
    env = isolated_environment(HOME)
    env["TMPDIR"] = str(scratch)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["GIT_OPTIONAL_LOCKS"] = "0"

    try:
        config.write_text(active)

        process = subprocess.Popen(
            command,
            cwd=project,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )

        try:
            stdout, stderr = process.communicate(
                payload.encode(), timeout=timeout
            )
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass

            process.wait()
            raise

        return (
            process.returncode,
            stdout.decode(errors="replace"),
            stderr.decode(errors="replace"),
        )

    finally:
        if config.read_text() != active:
            raise RuntimeError("Config changed unexpectedly")

        config.write_text(BASE_CONFIG)


def verify(project, scratch):
    command = [
        str(BINARY),
        "--no-daemon",
        "--ask-for-approval", "never",
        "sandbox", "--",
        sys.executable, "-B", "-",
    ]

    rc, out, err = invoke(
        project, scratch, False,
        command, CHECKER, 30,
    )

    print(out.strip(), flush=True)

    if rc not in (0, 1) or "FAIL:" not in out:
        print(err[-1000:])
        raise RuntimeError("Verifier infrastructure failure")

    return rc == 0


def measure(path):
    out = subprocess.check_output(
        [
            sys.executable, "-m", "aiauto",
            "measure", "--file", str(path),
        ],
        cwd=ROOT, text=True, timeout=60,
    )

    if "Result: MATCH" not in out:
        raise RuntimeError("Telemetry reconciliation failed")

    section = out.split(
        "=== UNIQUE RESPONSE USAGE ===", 1
    )[1].split(
        "=== FINAL CUMULATIVE USAGE ===", 1
    )[0]

    values = {}

    for line in section.splitlines():
        key, separator, value = line.partition(":")

        if separator and value.strip().isdigit():
            values[key.strip()] = int(value.strip())

    return values


def session(project, scratch, artifacts, name,
            prompt, writable):
    previous = rollouts()
    final = artifacts / f"{name}-final.txt"
    before = snapshot(project)

    print("SESSION:", name, flush=True)

    started = time.monotonic()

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

    rc, out, err = invoke(
        project, scratch, writable,
        command, prompt, 300,
    )

    (artifacts / f"{name}-events.jsonl").write_text(out)
    (artifacts / f"{name}-stderr.log").write_text(err)

    if rc != 0 or not final.is_file():
        raise RuntimeError(f"Session failed: {name}")

    events = [json.loads(line) for line in out.splitlines()]

    if not any(
        event.get("type") == "turn.completed"
        for event in events
    ):
        raise RuntimeError("Incomplete model session")

    if not writable and before != snapshot(project):
        raise RuntimeError("Read-only phase changed files")

    files = sorted(rollouts() - previous)

    if not files:
        raise RuntimeError("Missing telemetry")

    usage = {
        "total_tokens": 0,
        "uncached_input_tokens": 0,
        "output_tokens": 0,
    }

    for path in files:
        measured = measure(path)

        for key in usage:
            usage[key] += measured[key]

    usage["rollouts"] = len(files)
    usage["seconds"] = round(
        time.monotonic() - started, 3
    )

    print(json.dumps(usage), flush=True)

    return final.read_text(), usage


def main():
    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--allow-inference", action="store_true"
    )

    args = parser.parse_args()

    run = Path(tempfile.mkdtemp(
        prefix="architecture-comparison-", dir=STATE
    ))

    scratch = run / "scratch"
    scratch.mkdir()

    print("Artifacts:", run, flush=True)
    print("=== QUALIFY ACCEPTANCE CHECKER ===", flush=True)

    reference = run / "qualification"
    prepare(reference, roles=False)

    if verify(reference, scratch):
        raise RuntimeError("Defective fixture passed")

    for name, source in REFERENCE.items():
        (reference / name).write_text(source)

    if not verify(reference, scratch):
        raise RuntimeError("Reference solution failed")

    shutil.rmtree(reference)

    print("Checker qualification: PASS", flush=True)

    if not args.allow_inference:
        print("No model inference performed")
        return

    orchestration = (
        ROOT / "core/agents/ORCHESTRATION.md"
    ).read_text()

    results = {}

    for arm in ("native", "datatalks", "adaptive"):
        print(f"\n=== {arm.upper()} ===", flush=True)

        project = run / arm
        artifacts = run / f"{arm}-results"
        artifacts.mkdir()

        prepare(project)
        before = snapshot(project)

        phases = []
        started = time.monotonic()

        def run_phase(name, prompt, writable):
            text, usage = session(
                project, scratch, artifacts,
                name, prompt, writable,
            )

            phases.append({"phase": name, **usage})
            return text

        if arm == "datatalks":
            plan = run_phase(
                "plan",
                TASK + """
Read-only Plan phase.
Inspect modules and constraints.
Return steps, risks, assumptions and checks.
Do not implement or delegate.
""",
                False,
            )

            prompt = (
                TASK
                + "\nImplement this reviewed-scope plan:\n"
                + plan
                + "\nKeep changes minimal."
            )

        elif arm == "adaptive":
            prompt = (
                TASK
                + "\nApply this orchestration policy:\n"
                + orchestration
                + """
The owner-isolation invariant is critical.
The desired public contract is already specified.
An independent review follows implementation.
If a high-risk design uncertainty remains, stop.
Do not substitute a native child for isolated review.
"""
            )

        else:
            prompt = TASK

        run_phase("build", prompt, True)

        after = snapshot(project)

        changed = sorted(
            name for name in before.keys() | after.keys()
            if before.get(name) != after.get(name)
        )

        scope = (
            bool(changed)
            and set(changed) <= {"api.py", "ledger.py"}
        )

        verified = (
            verify(project, scratch) if scope else False
        )

        if arm in ("datatalks", "adaptive"):
            run_phase(
                "review",
                TASK + f"""
Independent read-only review.
Inspect current source against requirements.
External regression result: {verified}.
Look for missed invariants, boundary cases and drift.
Do not implement, delegate or repeat hidden checks.
Return findings and a brief final assessment.
""",
                False,
            )

        result = {
            "scope_preserved": scope,
            "acceptance_tests_passed": verified,
            "changed_files": changed,
            "total_tokens": sum(
                p["total_tokens"] for p in phases
            ),
            "uncached_input_tokens": sum(
                p["uncached_input_tokens"] for p in phases
            ),
            "rollouts": sum(p["rollouts"] for p in phases),
            "seconds": round(time.monotonic() - started, 3),
            "phases": phases,
        }

        results[arm] = result

        (artifacts / "summary.json").write_text(
            json.dumps(result, indent=2)
        )

        print(json.dumps(result, indent=2), flush=True)

    (run / "comparison.json").write_text(
        json.dumps(results, indent=2)
    )

    print("\n=== COMPARISON ===")
    print(json.dumps(results, indent=2))
    print("Artifacts:", run)


if __name__ == "__main__":
    main()
