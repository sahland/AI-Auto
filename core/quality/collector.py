"""Collect state-bound evidence from explicit local commands."""

import hashlib
import os
import subprocess
import time

from dataclasses import dataclass
from pathlib import Path

from core.quality.fingerprint import (
    project_root,
    workspace_fingerprint,
)
from core.quality.gate import Evidence


@dataclass(frozen=True)
class CheckResult:
    evidence: Evidence | None
    exit_code: int | None
    elapsed_seconds: float
    log_sha256: str
    reason: str


def collect(
    project,
    check_id,
    argv,
    log_path,
    timeout=120,
):
    if not isinstance(check_id, str) or not check_id.strip():
        raise ValueError("Invalid check identifier")

    if (
        not isinstance(argv, tuple)
        or not argv
        or not all(
            isinstance(arg, str) and arg and "\0" not in arg
            for arg in argv
        )
    ):
        raise ValueError("Expected explicit command arguments")

    if type(timeout) is not int or timeout <= 0:
        raise ValueError("Invalid timeout")

    root = project_root(project)

    log_path = Path(log_path).expanduser()
    log = log_path.parent.resolve(strict=True) / log_path.name

    if log.is_relative_to(root):
        raise ValueError("Evidence log must be outside workspace")

    if log.exists() or log.is_symlink():
        raise ValueError("Evidence log already exists")

    before = workspace_fingerprint(root)
    started = time.monotonic()

    code = None
    reason = ""

    fd = os.open(
        log,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        0o600,
    )

    with os.fdopen(fd, "wb") as stream:
        try:
            result = subprocess.run(
                argv,
                cwd=root,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                timeout=timeout,
                check=False,
                shell=False,
            )

            code = result.returncode

        except subprocess.TimeoutExpired:
            reason = "Verification timed out"

        except OSError:
            reason = "Verification command could not start"

    elapsed = time.monotonic() - started

    with log.open("rb") as stream:
        log_digest = hashlib.file_digest(
            stream, "sha256"
        ).hexdigest()

    after = workspace_fingerprint(root)

    if before != after:
        return CheckResult(
            None, code, elapsed, log_digest,
            "Workspace changed during verification",
        )

    if code is None:
        return CheckResult(
            None, code, elapsed, log_digest, reason
        )

    evidence = Evidence(
        check_id=check_id,
        status="PASS" if code == 0 else "FAIL",
        state_id=after,
        reference=str(log),
    )

    return CheckResult(
        evidence,
        code,
        elapsed,
        log_digest,
        "Verification completed",
    )
