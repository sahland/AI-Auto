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
from core.platform_support import HANDLED_SIGNALS, WINDOWS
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


def model_candidate(profile):
    registry = tomllib.loads(
        REGISTRY.read_text(encoding="utf-8")
    )

    candidate = registry["profiles"].get(profile)

    if not candidate or not candidate["uses_model"]:
        raise ValueError("Expected a model-backed profile")

    return {key: candidate[key] for key in ("model", "reasoning_effort")}


def build_command(binary, project, profile, output):
    candidate = model_candidate(profile)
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

    if WINDOWS:
        env.update({key: os.environ[key] for key in ("SystemRoot", "WINDIR") if key in os.environ})
        env["USERPROFILE"] = str(home)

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

    if WINDOWS:
        from core.quality.artifacts import artifact_path

        directory = artifact_path(run_directory)
    else:
        directory = Path(run_directory).expanduser().resolve()

    if directory.is_relative_to(root):
        raise ValueError("Run artifacts must be outside workspace")

    if WINDOWS:
        from core.windows_fs import create_directory, directory as guarded_directory
        from core.quality.fingerprint import checkout_identity

        with guarded_directory(directory.parent, checkout_identity(root)) as parent:
            create_directory(parent, directory.name)
    else:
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

    pending = None

    def cancel(signum, frame):
        nonlocal pending
        if pending is None:
            pending = signum

    # Defer handled signals during spawn and cleanup. The child inherits
    # neither a blocked signal mask nor the parent's Python handlers.
    previous = {}
    process = None
    try:
        for signum in HANDLED_SIGNALS:
            previous[signum] = signal.signal(signum, cancel)
        if WINDOWS:
            from contextlib import ExitStack
            from tempfile import TemporaryFile

            from core.quality.artifacts import artifact
            from core.windows_process import execute as execute_windows

            def check_cancelled():
                if pending is not None:
                    raise KeyboardInterrupt

            with ExitStack() as stack:
                stdout = stack.enter_context(stack.enter_context(artifact(events, checkout_identity(root))).open(create=True))
                stderr = stack.enter_context(stack.enter_context(artifact(diagnostics, checkout_identity(root))).open(create=True))
                stdin = stack.enter_context(TemporaryFile(dir=directory))
                stdin.write(prompt.encode("utf-8"))
                stdin.seek(0)
                code, result = execute_windows(command, root, stdin, stdout, stderr, timeout, check_cancelled, env)
                status = {"PASS": "PROCESS_COMPLETED", "TIMEOUT": "TIMEOUT"}.get(result, "PROCESS_FAILED")
                check_cancelled()
            return NativeResult(status, code, time.monotonic() - started, events, diagnostics, final_message)
        with (
            events.open("xb") as stdout,
            diagnostics.open("xb") as stderr,
        ):
            events.chmod(0o600)
            diagnostics.chmod(0o600)
            try:
                if pending is not None:
                    raise KeyboardInterrupt
                process = subprocess.Popen(
                    command, cwd=root, env=env, stdin=subprocess.PIPE,
                    stdout=stdout, stderr=stderr, start_new_session=True, shell=False,
                )
                deadline = time.monotonic() + timeout
                data = prompt.encode("utf-8")
                while pending is None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        status = "TIMEOUT"
                        break
                    try:
                        process.communicate(data, timeout=min(remaining, 0.1))
                    except subprocess.TimeoutExpired:
                        # Poll the same child. communicate retains its pending input.
                        data = None
                        continue
                    code = process.returncode
                    if code == 0:
                        status = "PROCESS_COMPLETED"
                    break
            finally:
                if process is not None:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
                    if process.stdin is not None:
                        process.stdin.close()
                    if status == "TIMEOUT":
                        code = process.returncode
            if pending is not None:
                raise KeyboardInterrupt
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)

    return NativeResult(
        status=status,
        exit_code=code,
        elapsed_seconds=time.monotonic() - started,
        events_path=events,
        diagnostics_path=diagnostics,
        final_message_path=final_message,
    )
