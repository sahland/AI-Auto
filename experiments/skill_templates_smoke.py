"""Validate portable AI-Auto skills and native Codex discovery."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BINARY = Path(os.environ.get(
    "AI_AUTO_CODEX_BIN",
    "/Applications/ChatGPT.app/Contents/Resources/"
    "codex-cli/bin/codex",
)).expanduser().resolve()

SKILLS = ROOT / "core/skills"

EXPECTED = {
    "aiauto-verify",
    "aiauto-recover",
    "aiauto-critical-review",
}


def require(condition, message):
    if not condition:
        raise SystemExit(f"FAIL: {message}")


print("=== AI-AUTO SKILL VALIDATION ===")

require(BINARY.is_file(), "Codex binary not found")

definitions = {}

for path in sorted(SKILLS.glob("*/SKILL.md")):
    text = path.read_text(encoding="utf-8")

    # Validate our intentionally restricted front matter format.
    # This is not a general-purpose YAML parser.
    match = re.fullmatch(
        r"---\nname: ([a-z0-9-]+)\n"
        r"description: ([^\n]+)\n---\n(.*)",
        text,
        flags=re.DOTALL,
    )

    require(match is not None, f"invalid metadata: {path.name}")

    name, description, body = match.groups()

    require(name == path.parent.name, "directory/name mismatch")
    require(name not in definitions, f"duplicate skill: {name}")
    require(bool(description.strip()), f"empty description: {name}")
    require(bool(body.strip()), f"empty body: {name}")

    marker = body.strip().splitlines()[0]

    definitions[name] = {
        "path": path,
        "description": description,
        "marker": marker,
    }

    print(f"{name}: STATIC PASS")

require(set(definitions) == EXPECTED, "skill inventory mismatch")

constitution = (
    ROOT / "core/CONSTITUTION.md"
).read_text(encoding="utf-8")

policy = (
    SKILLS / "POLICY.md"
).read_text(encoding="utf-8")

normative = set(re.findall(
    r"^(C-[A-Z]{3}-\d{3}):",
    constitution,
    re.MULTILINE,
))

references = set(re.findall(
    r"\bC-[A-Z]{3}-\d{3}\b",
    policy,
))

require(bool(references), "missing constitutional references")
require(references <= normative, "unknown constitutional reference")

print("Constitutional references: PASS")
print("Referenced requirements:", len(references))

with tempfile.TemporaryDirectory(
    prefix="ai-auto-skill-smoke-"
) as tmp:
    base = Path(tmp).resolve()
    home = base / "home"
    codex = home / ".codex"
    repo = base / "repository"

    codex.mkdir(parents=True)
    repo.mkdir()

    env = {
        k: v for k, v in os.environ.items()
        if k in ("PATH", "LANG", "LC_ALL", "TERM", "TMPDIR")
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
                "debug", "prompt-input",
                "AI-Auto skill discovery validation",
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

    destination = home / ".agents/skills"
    destination.mkdir(parents=True)

    for name, data in definitions.items():
        shutil.copytree(
            data["path"].parent,
            destination / name,
        )

    after = snapshot()

    print("\n=== NATIVE SKILL DISCOVERY ===")

    for name, data in definitions.items():
        require(name not in before, f"baseline collision: {name}")
        require(name in after, f"skill not discovered: {name}")

        require(
            data["description"] in after,
            f"description missing: {name}",
        )

        require(
            data["marker"] not in after,
            f"body marker present: {name}",
        )

        print(f"{name}: DISCOVERY PASS")

    old = len(before.encode("utf-8"))
    new = len(after.encode("utf-8"))

    print("\nBaseline snapshot bytes:", old)
    print("With skills:", new)
    print("Observed byte difference:", new - old)

print("\n=== RESULT ===")
print("Static validation: PASS")
print("Native discovery: PASS")
print("Temporary installation cleaned.")
print("No explicit model generation command.")
print("Skill activation and compliance: DEFERRED")
