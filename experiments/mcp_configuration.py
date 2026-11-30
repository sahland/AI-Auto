"""Inspect MCP configuration precedence without real servers."""

import os
import json
import tomllib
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

with tempfile.TemporaryDirectory(
    prefix="ai-auto-exp-017-"
) as tmp:
    base = Path(tmp).resolve()
    home = base / "home"
    codex = home / ".codex"
    repo = base / "repository"

    codex.mkdir(parents=True)
    (repo / ".codex").mkdir(parents=True)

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
        env=env, check=True, timeout=15,
    )

    def write_toml(path, content):
        tomllib.loads(content)
        path.write_text(content, encoding="utf-8")

    user_config = """
[mcp_servers.aiauto_probe]
command = "/usr/bin/false"
enabled = true
"""

    project_config = """
[mcp_servers.aiauto_probe]
enabled = false
"""

    write_toml(codex / "config.toml", user_config)

    def inspect(label, overrides=()):
        print(f"\n=== CASE: {label} ===")

        try:
            result = subprocess.run(
                [
                    str(BINARY),
                    *overrides,
                    "mcp", "list", "--json",
                ],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except subprocess.TimeoutExpired:
            print("BLOCKED: diagnostic timeout")
            return

        print("Exit code:", result.returncode)

        if result.returncode != 0:
            print(result.stderr[-1000:])
            return

        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError:
            print("BLOCKED: invalid JSON")
            return

        # Print only synthetic probe configuration.
        def find_probe(value):
            if isinstance(value, dict):
                if value.get("name") == "aiauto_probe":
                    return value

                if "aiauto_probe" in value:
                    return value["aiauto_probe"]

                for child in value.values():
                    found = find_probe(child)
                    if found is not None:
                        return found

            elif isinstance(value, list):
                for child in value:
                    found = find_probe(child)
                    if found is not None:
                        return found

            return None

        probe = find_probe(data)

        if isinstance(probe, dict):
            print("Probe present: True")
            print("Enabled:", probe.get("enabled", "N/A"))
        else:
            print("Probe present: False")

    print("=== EXP-017: MCP CONFIGURATION ===")

    inspect("USER_ENABLED")

    inspect(
        "CLI_DISABLED",
        ("-c", "mcp_servers.aiauto_probe.enabled=false"),
    )

    write_toml(
        repo / ".codex/config.toml",
        project_config,
    )

    inspect("UNTRUSTED_PROJECT")

    trust_config = user_config + "\n".join([
        "",
        f"[projects.{json.dumps(str(repo))}]",
        'trust_level = "trusted"',
        "",
    ])

    write_toml(codex / "config.toml", trust_config)

    inspect("TRUSTED_PROJECT")

    inspect(
        "TRUSTED_CLI_ENABLED",
        ("-c", "mcp_servers.aiauto_probe.enabled=true"),
    )

print("\n=== LIMITATIONS ===")
print("MCP list may expose only a subset of config layers.")
print("Actual server initialization was not tested.")
print("Tool invocation was not tested.")
print("Temporary experiment directory cleaned.")
print("No model inference performed.")
