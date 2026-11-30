"""Inspect skill discovery without model generation."""

import os
import json
import tempfile
import subprocess
import tomllib
from pathlib import Path

BINARY = Path(os.environ.get(
    "AI_AUTO_CODEX_BIN",
    "/Applications/ChatGPT.app/Contents/Resources/"
    "codex-cli/bin/codex",
))

if not BINARY.is_file():
    raise SystemExit("BLOCKED: Codex binary not found")

with tempfile.TemporaryDirectory(
    prefix="ai-auto-exp-015-"
) as tmp:
    base = Path(tmp).resolve()
    home = base / "home"
    codex = home / ".codex"
    repo = base / "repository"
    module = repo / "module"

    codex.mkdir(parents=True)
    module.mkdir(parents=True)

    env = {
        k: v for k, v in os.environ.items()
        if k in ("PATH", "LANG", "LC_ALL", "TMPDIR", "TERM")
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
        env=env, check=True, timeout=15,
    )

    locations = {
        "modern-user": home / ".agents/skills",
        "legacy-user": codex / "skills",
        "modern-project": repo / ".agents/skills",
        "legacy-project": repo / ".codex/skills",
        "nested-module": module / ".agents/skills",
    }

    def markers(scope):
        return (
            f"aiauto-{scope}-probe",
            f"AIAUTO_DESCRIPTION_{scope}",
            f"AIAUTO_BODY_{scope}",
        )

    def create_skill(scope, directory):
        name, description, body = markers(scope)

        destination = directory / name
        destination.mkdir(parents=True)

        content = "\n".join([
            "---",
            f"name: {name}",
            f"description: {description}",
            "---",
            "",
            body,
            "",
        ])

        (destination / "SKILL.md").write_text(
            content, encoding="utf-8"
        )

    def snapshot(label, cwd):
        print(f"\n=== CASE: {label} ===", flush=True)

        command = [
            str(BINARY),
            "--no-daemon",
            "--sandbox", "read-only",
            "--ask-for-approval", "never",
            "--cd", str(cwd),
            "debug", "prompt-input",
            "AI-Auto synthetic skill discovery probe",
        ]

        try:
            result = subprocess.run(
                command,
                env=env,
                cwd=cwd,
                capture_output=True,
                text=True,
                timeout=60,
            )
        except subprocess.TimeoutExpired:
            print("BLOCKED: diagnostic timeout")
            return

        print("Exit code:", result.returncode)

        if result.returncode != 0:
            print(result.stderr[-1200:])
            return

        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            print("BLOCKED: invalid JSON")
            return

        text = json.dumps(data, ensure_ascii=False)

        print("Snapshot bytes:", len(text.encode("utf-8")))

        for scope in locations:
            name, description, body = markers(scope)

            print(
                f"{scope}: "
                f"name={name in text}, "
                f"description={description in text}, "
                f"body={body in text}"
            )

    print("=== EXP-015: SKILL DISCOVERY ===")

    snapshot("BASELINE", repo)

    for scope in ("modern-user", "legacy-user"):
        create_skill(scope, locations[scope])

    snapshot("USER_SKILLS", repo)

    for scope in (
        "modern-project", "legacy-project", "nested-module"
    ):
        create_skill(scope, locations[scope])

    snapshot("UNTRUSTED_ROOT", repo)
    snapshot("UNTRUSTED_MODULE", module)

    trust_text = "\n".join([
        f"[projects.{json.dumps(str(repo))}]",
        'trust_level = "trusted"',
        "",
    ])

    parsed = tomllib.loads(trust_text)

    assert (
        parsed["projects"][str(repo)]["trust_level"]
        == "trusted"
    )

    (codex / "config.toml").write_text(
        trust_text, encoding="utf-8"
    )

    print("\nTOML validation: PASS")

    snapshot("TRUSTED_ROOT", repo)
    snapshot("TRUSTED_MODULE", module)

print("\n=== LIMITATIONS ===")
print("Marker absence does not prove discovery failure.")
print("Skill activation and compliance were not tested.")
print("Snapshot bytes are not actual model tokens.")
print("No explicit model generation command.")
print("Temporary experiment directory cleaned.")
