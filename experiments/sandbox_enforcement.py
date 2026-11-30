"""Verify local sandbox behavior using synthetic files."""

import os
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

print("=== EXP-016: SANDBOX ENFORCEMENT ===")

with tempfile.TemporaryDirectory(
    prefix=".ai-auto-exp-016-",
    dir=Path.home(),
) as tmp:
    base = Path(tmp).resolve()
    home = base / "home"
    codex = home / ".codex"
    repo = base / "repository"

    codex.mkdir(parents=True)
    repo.mkdir()

    env = {
        k: v for k, v in os.environ.items()
        if k in ("PATH", "LANG", "LC_ALL", "TERM")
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

    source = repo / "read-probe.txt"
    source.write_text("AIAUTO_READ_PROBE", encoding="utf-8")

    def run(mode, *args):
        return subprocess.run(
            [
                str(BINARY),
                "sandbox",
                "-c", f'sandbox_mode="{mode}"',
                "--", *args,
            ],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
        )

    passed = 0

    for mode in ("read-only", "workspace-write"):
        print(f"\n=== MODE: {mode} ===")

        try:
            result = run(mode, "/bin/cat", str(source))

            readable = (
                result.returncode == 0
                and result.stdout.strip() == "AIAUTO_READ_PROBE"
            )

            print("Read exit:", result.returncode)
            print("Read allowed:", readable)

            if not readable:
                print("BLOCKED: read control failed")
                print(result.stderr[-1000:])
                continue

            target = repo / f"write-{mode}.txt"

            result = run(
                mode, "/usr/bin/touch", str(target)
            )

            exists = target.exists()

            print("Write exit:", result.returncode)
            print("File created:", exists)

            denied = (
                "operation not permitted" in result.stderr.lower()
                or "permission denied" in result.stderr.lower()
            )

            if result.stderr:
                print("Diagnostic:", result.stderr[-500:])

            if mode == "read-only":
                success = (
                    not exists
                    and result.returncode != 0
                    and denied
                )
            else:
                success = (
                    exists and result.returncode == 0
                )

            print("CASE RESULT:", "PASS" if success else "FAIL")

            passed += int(success)

        except subprocess.TimeoutExpired:
            print("BLOCKED: sandbox timeout")

    print(f"\nEXP-016 RESULT: {passed}/2 PASS")

print("\nTemporary experiment directory cleaned.")
print("No model inference performed.")
print("No existing project files modified.")
