#!/usr/bin/env python3
"""Exercise the task CLI in a disposable repository and store."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def cli(module, *args, code=0):
    result = subprocess.run(
        [sys.executable, "-B", "-m", module, *map(str, args)],
        cwd=ROOT, capture_output=True, text=True,
    )
    if result.returncode != code:
        raise RuntimeError(f"Expected exit {code}, got {result.returncode}:\n"
                           f"{result.stdout}{result.stderr}")
    return result


def expect(actual, expected):
    if actual != expected:
        raise RuntimeError(f"Expected {expected!r}, got {actual!r}")


def smoke(base):
    project = base / "project"
    store = base / "task-store"
    project.mkdir()
    source = project / "api.txt"
    source.write_text("stable API\n")
    for args in (("init", "-q"), ("add", "api.txt"), (
        "-c", "user.name=Smoke Fixture", "-c", "user.email=smoke@example.invalid",
        "-c", "commit.gpgsign=false", "commit", "-qm", "Synthetic fixture",
    )):
        subprocess.run(["git", "-C", str(project), *args], check=True)
    argv = [sys.executable, "-c", "from pathlib import Path; "
            "assert Path('api.txt').read_text() == 'stable API\\n'"]
    contract = base / "ordinary.json"
    data = {
        "schema_version": 1, "project": str(project), "task_id": "smoke",
        "scope": "Synthetic fixture", "authorization": "verified", "risk": "ordinary",
        "complexity": "bounded", "checks": {"api": argv},
        "phases": ["INSPECT", "IMPLEMENT", "VERIFY"], "independent_review": False,
    }
    contract.write_text(json.dumps(data))
    critical = base / "critical.json"
    critical.write_text(json.dumps(data | {
        "risk": "critical", "independent_review": True,
        "phases": ["INSPECT", "PLAN", "IMPLEMENT", "VERIFY", "REVIEW"],
    }))
    prefix = ("task", "--project", project, "--store", store, "--id", "smoke")

    def task(*args, code=0):
        return json.loads(cli("aiauto", *prefix, *args, code=code).stdout)

    def collect(receipt, attempt_id):
        cli("aiauto_check", "--project", project, "--contract", contract,
            "--check-id", "api", "--attempt-id", attempt_id, "--log",
            receipt.with_suffix(".log"), "--receipt", receipt, "--", *argv)

    duplicate = cli("aiauto", *prefix, "start", "--implementer-id", "worker",
                    "--contract", critical, "--contract", contract, code=2)
    expect("--contract may only be supplied once" in duplicate.stderr, True)
    expect(task("start", "--contract", contract, "--implementer-id", "worker")["revision"], 1)
    task("resume", "--expect-revision", 1, "--complete", "INSPECT")
    task("resume", "--expect-revision", 2, "--complete", "IMPLEMENT")
    old, latest = base / "old.json", base / "latest.json"
    old_id = task("resume", "--expect-revision", 3, "--attempt", "api", old)["attempts"][-1]["attempt_id"]
    latest_id = task("resume", "--expect-revision", 4, "--attempt", "api", latest)["attempts"][-1]["attempt_id"]
    expect(task("resume")["next_action"], "resolve_verification")
    collect(old, old_id)
    latest.write_bytes(old.read_bytes())
    expect(task("status")["checks"]["api"], "wrong_attempt")
    latest.unlink()
    collect(latest, latest_id)
    task("resume", "--expect-revision", 5, "--complete", "VERIFY")
    expect(task("finalize", "--expect-revision", 6)["last_decision"]["outcome"], "ACCEPTED")
    source.write_text("changed API\n")
    stale = task("finalize", "--expect-revision", 7, code=2)
    expect(stale["checks"]["api"], "stale_state")
    expect(stale["last_decision"]["outcome"], "BLOCKED")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="aiauto-task-smoke-") as temp:
        smoke(Path(temp).resolve())
    print("PASS: duplicate contracts rejected, wrong attempt rejected, latest accepted, stale blocked")
