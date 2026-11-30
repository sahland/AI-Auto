"""Explicit native Codex execution for controlled experiments."""

import json
import os
import signal
import subprocess
import time
import tomllib

from dataclasses import dataclass
from pathlib import Path

from adapters.codex.runtime import resolve_binary
from core.quality.fingerprint import project_root


REGISTRY = (
    Path(__file__).resolve().parents[2]
    / "adapters/codex/routing/model_candidates.toml"
)


@dataclass(frozen=True)
class NativeResult:
    status: str
    exit_code: int | None
    elapsed_seconds: float
    events_path: Path
    diagnostics_path: Path
    final_message_path: Path


def build_command(binary, project, profile, output):
    registry = tomllib.loads(
        REGISTRY.read_text(encoding="utf-8")
    )

    candidate = registry["profiles"].get(profile)

    if not candidate or not candidate["uses_model"]:
        raise ValueError("Expected a model-backed profile")

    sandbox = (
        "read-only"
        if profile == "independent_review"
        else "workspace-write"
    )

    return [
        str(binary),
        "--no-daemon",
        "--ask-for-approval", "never",
        "exec",
        "--strict-config",
        "--cd", str(project),
        "--sandbox", sandbox,
        "--model", candidate["model"],
        "-c", (
            "model_reasoning_effort="
            + json.dumps(candidate["reasoning_effort"])
        ),
        "--json",
        "--color", "never",
        "--output-last-message", str(output),
        "-",
    ]


def isolated_environment(home):
    home = Path(home).expanduser().resolve(strict=True)

    if home == Path.home().resolve():
        raise ValueError("Dedicated benchmark home required")

    codex = home / ".codex"

    if codex.is_symlink() or not codex.is_dir():
        raise ValueError("Dedicated CODEX_HOME required")

    env = {
        key: value
        for key, value in os.environ.items()
        if key in ("PATH", "LANG", "LC_ALL", "TERM", "TMPDIR")
    }

    env.update({
        "HOME": str(home),
        "CODEX_HOME": str(codex),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "GIT_CONFIG_NOSYSTEM": "1",
    })

    return env


def execute(
    project,
    profile,
    prompt,
    home,
    run_directory,
    *,
    allow_inference=False,
    timeout=600,
):
    if allow_inference is not True:
        raise PermissionError("Explicit inference consent required")

    if not isinstance(prompt, str) or not prompt.strip():
        raise ValueError("Missing task prompt")

    if type(timeout) is not int or timeout <= 0:
        raise ValueError("Invalid execution timeout")

    root = project_root(project)
    env = isolated_environment(home)

    directory = Path(run_directory).expanduser().resolve()

    if directory.is_relative_to(root):
        raise ValueError("Run artifacts must be outside workspace")

    directory.mkdir(mode=0o700, exist_ok=False)

    events = directory / "events.jsonl"
    diagnostics = directory / "stderr.log"
    final_message = directory / "final-message.txt"

    command = build_command(
        resolve_binary(), root, profile, final_message
    )

    started = time.monotonic()
    status = "PROCESS_FAILED"
    code = None

    def terminate_group(process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

        process.wait()

    with (
        events.open("xb") as stdout,
        diagnostics.open("xb") as stderr,
    ):
        events.chmod(0o600)
        diagnostics.chmod(0o600)

        process = subprocess.Popen(
            command,
            cwd=root,
            env=env,
            stdin=subprocess.PIPE,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
            shell=False,
        )

        try:
            process.communicate(
                prompt.encode("utf-8"),
                timeout=timeout,
            )

            code = process.returncode

            if code == 0:
                status = "PROCESS_COMPLETED"

        except subprocess.TimeoutExpired:
            terminate_group(process)
            code = process.returncode
            status = "TIMEOUT"

        except BaseException:
            terminate_group(process)
            raise

    return NativeResult(
        status=status,
        exit_code=code,
        elapsed_seconds=time.monotonic() - started,
        events_path=events,
        diagnostics_path=diagnostics,
        final_message_path=final_message,
    )
