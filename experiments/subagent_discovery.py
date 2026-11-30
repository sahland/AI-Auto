"""Inspect native subagent discovery without model inference."""

import os
import json
import tempfile
import subprocess
from pathlib import Path

BINARY = Path(os.environ.get(
    "AI_AUTO_CODEX_BIN",
    "/Applications/ChatGPT.app/Contents/Resources/"
    "codex-cli/bin/codex",
))

if not BINARY.is_file():
    raise SystemExit("BLOCKED: Codex binary not found")

MARKERS = {
    "global_name": "aiauto_global_probe",
    "global_description": "AIAUTO_GLOBAL_DESCRIPTION",
    "global_instructions": "AIAUTO_GLOBAL_INSTRUCTIONS",
    "project_name": "aiauto_project_probe",
    "project_description": "AIAUTO_PROJECT_DESCRIPTION",
    "project_instructions": "AIAUTO_PROJECT_INSTRUCTIONS",
}

def agent_definition(scope):
    return (
        f'name = "{MARKERS[scope + "_name"]}"\n'
        f'description = "{MARKERS[scope + "_description"]}"\n'
        f'developer_instructions = '
        f'"{MARKERS[scope + "_instructions"]}"\n'
        'model_reasoning_effort = "low"\n'
    )

with tempfile.TemporaryDirectory(
    prefix="ai-auto-exp-012-"
) as tmp:
    base = Path(tmp).resolve()
    home = base / "home"
    codex = home / ".codex"
    repo = base / "repository"

    for directory in (codex, repo):
        directory.mkdir(parents=True)

    env = {
        key: value
        for key, value in os.environ.items()
        if key in (
            "PATH", "LANG", "LC_ALL", "TMPDIR", "TERM"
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

    def run(args):
        return subprocess.run(
            [str(BINARY), *args],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )

    print("=== EXP-012: SUBAGENT DISCOVERY ===")

    print("\n=== RELATED FEATURE FLAGS ===")

    try:
        result = run(["features", "list"])

        print("Exit code:", result.returncode)

        if result.returncode == 0:
            for line in result.stdout.splitlines():
                if any(word in line.lower() for word in (
                    "agent", "collab", "spawn", "delegat"
                )):
                    print(line)
        else:
            print(result.stderr[-1000:])
    except subprocess.TimeoutExpired:
        print("BLOCKED: features timeout")

    def snapshot(label, enabled, v2=False):
        print(f"\n=== CASE: {label} ===", flush=True)

        args = [
            "--no-daemon",
            "--sandbox", "read-only",
            "--ask-for-approval", "never",
            "--cd", str(repo),
            "-c", f"agents.enabled={str(enabled).lower()}",
            *(["--enable", "multi_agent_v2"] if v2 else []),
            "debug", "prompt-input",
            "AI-Auto synthetic subagent discovery probe",
        ]

        try:
            result = run(args)
        except subprocess.TimeoutExpired:
            print("BLOCKED: diagnostic timeout")
            return

        print("Exit code:", result.returncode)

        if result.returncode != 0:
            print(result.stderr[-1500:])
            return

        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            print("BLOCKED: output is not valid JSON")
            return

        serialized = json.dumps(data, ensure_ascii=False)

        print("Snapshot bytes:", len(
            serialized.encode("utf-8")
        ))

        for key, marker in MARKERS.items():
            print(f"{key}: {marker in serialized}")

        print("Diagnostic completed.")

    snapshot("BASELINE", True)
    snapshot("BASELINE_V2", True, v2=True)

    global_agents = codex / "agents"
    global_agents.mkdir()

    (global_agents / "global-probe.toml").write_text(
        agent_definition("global"),
        encoding="utf-8",
    )

    snapshot("GLOBAL", True)

    project_agents = repo / ".codex" / "agents"
    project_agents.mkdir(parents=True)

    (project_agents / "project-probe.toml").write_text(
        agent_definition("project"),
        encoding="utf-8",
    )

    snapshot("PROJECT", True)
    snapshot("PROJECT_V2", True, v2=True)
    snapshot("DISABLED", False)
    snapshot("DISABLED_V2", False, v2=True)

    # Trust only the isolated synthetic repository.
    trust_config = codex / "config.toml"

    import tomllib

    trust_text = chr(10).join((
        f"[projects.{json.dumps(str(repo))}]",
        'trust_level = "trusted"',
        "",
    ))

    parsed = tomllib.loads(trust_text)
    assert parsed["projects"][str(repo)]["trust_level"] == "trusted"

    trust_config.write_text(
        trust_text, encoding="utf-8"
    )

    print("TOML validation: PASS")

    snapshot("TRUSTED_PROJECT", True)
    snapshot("TRUSTED_PROJECT_V2", True, v2=True)
    snapshot("TRUSTED_DISABLED", False)
    snapshot("TRUSTED_DISABLED_V2", False, v2=True)


print("\n=== LIMITATIONS ===")
print("Marker absence does not prove discovery failure.")
print("Tool definitions may be outside prompt-input.")
print("Project trust may affect configuration discovery.")
print("No agents spawned.")
print("No explicit model generation command.")
print("Temporary experiment directory cleaned.")
