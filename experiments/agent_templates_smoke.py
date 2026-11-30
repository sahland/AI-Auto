"""Validate and discover AI-Auto agent templates without inference."""

import json
import os
import re
import shutil
import subprocess
import tempfile
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BINARY = Path(os.environ.get(
    "AI_AUTO_CODEX_BIN",
    "/Applications/ChatGPT.app/Contents/Resources/"
    "codex-cli/bin/codex",
)).expanduser().resolve()

AGENTS = ROOT / "adapters/codex/agents"

ROLES = ("explorer", "worker", "reviewer")


def require(condition, message):
    if not condition:
        raise SystemExit(f"FAIL: {message}")


print("=== AI-AUTO AGENT TEMPLATE VALIDATION ===")

require(BINARY.is_file(), "Codex binary not found")

definitions = {}

for role in ROLES:
    name = f"aiauto-{role}"
    path = AGENTS / f"{name}.toml"

    require(path.is_file(), f"missing {name}")

    data = tomllib.loads(path.read_text(encoding="utf-8"))

    require(
        set(data) == {
            "name", "description", "developer_instructions"
        },
        f"unexpected fields in {name}",
    )

    require(data["name"] == name, f"invalid name: {name}")

    for key in ("description", "developer_instructions"):
        require(
            isinstance(data[key], str) and data[key].strip(),
            f"empty {key}: {name}",
        )

    definitions[name] = data

    print(f"{name}: TOML PASS")

constitution = (
    ROOT / "core/CONSTITUTION.md"
).read_text(encoding="utf-8")

policy = (
    ROOT / "core/agents/POLICY.md"
).read_text(encoding="utf-8")

normative = set(re.findall(
    r"^(C-AGT-\d{3}):",
    constitution,
    re.MULTILINE,
))

references = set(re.findall(
    r"\bC-AGT-\d{3}\b",
    policy,
))

require(bool(normative), "missing constitutional agent IDs")
require(normative == references, "agent reference mismatch")

print("Constitutional references: PASS")
print("Referenced requirements:", len(references))

with tempfile.TemporaryDirectory(
    prefix="ai-auto-agent-smoke-"
) as tmp:
    base = Path(tmp).resolve()
    home = base / "home"
    codex = home / ".codex"
    repo = base / "repository"

    codex.mkdir(parents=True)
    repo.mkdir()

    env = {
        k: v for k, v in os.environ.items()
        if k in (
            "PATH", "LANG", "LC_ALL", "TERM", "TMPDIR"
        )
    }

    env.update({
        "HOME": str(home),
        "CODEX_HOME": str(codex),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "GIT_CONFIG_NOSYSTEM": "1",
    })

    subprocess.run(
        ["git", "init", "-q", "-b", "main", str(repo)],
        env=env,
        check=True,
        timeout=15,
    )

    def snapshot():
        result = subprocess.run(
            [
                str(BINARY),
                "--no-daemon",
                "--sandbox", "read-only",
                "--ask-for-approval", "never",
                "--cd", str(repo),
                "-c", "agents.enabled=true",
                "debug", "prompt-input",
                "AI-Auto synthetic agent discovery validation",
            ],
            env=env,
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=60,
        )

        require(
            result.returncode == 0,
            f"diagnostic exit code {result.returncode}",
        )

        return json.dumps(
            json.loads(result.stdout),
            ensure_ascii=False,
        )

    before = snapshot()

    destination = codex / "agents"
    destination.mkdir()

    for name in definitions:
        shutil.copyfile(
            AGENTS / f"{name}.toml",
            destination / f"{name}.toml",
        )

    after = snapshot()

    print("\n=== NATIVE DISCOVERY ===")

    for name, data in definitions.items():
        require(name not in before, f"baseline collision: {name}")
        require(name in after, f"name not discovered: {name}")

        require(
            data["description"] in after,
            f"description not discovered: {name}",
        )

        marker = data["developer_instructions"].strip().splitlines()[0]

        require(
            marker not in after,
            f"unexpected instruction marker: {name}",
        )

        print(f"{name}: DISCOVERY PASS")

    old = len(before.encode("utf-8"))
    new = len(after.encode("utf-8"))

    print("\nBaseline snapshot bytes:", old)
    print("With agent templates:", new)
    print("Observed byte difference:", new - old)

print("\n=== RESULT ===")
print("Static validation: PASS")
print("Native discovery: PASS")
print("Temporary installation cleaned.")
print("No agents spawned.")
print("No explicit model generation command.")
print("Behavioral compliance: DEFERRED")
