"""Read-only Codex runtime discovery."""

import os
import shutil
import subprocess
from pathlib import Path

from core.platform_support import WINDOWS


TESTED_VERSION = "0.171.0-alpha.13.2"

EMBEDDED_BINARY = Path(
    "/Applications/ChatGPT.app/Contents/Resources/"
    "codex-cli/bin/codex"
)


def resolve_binary():
    override = os.environ.get("AI_AUTO_CODEX_BIN")

    if override:
        candidates = (Path(override).expanduser(),)
    else:
        located = shutil.which("codex.exe" if WINDOWS else "codex")

        candidates = (
            None if WINDOWS else EMBEDDED_BINARY,
            Path(located) if located else None,
        )

    for candidate in candidates:
        if (
            candidate is not None
            and (not WINDOWS or candidate.suffix.lower() == ".exe")
            and candidate.is_file()
            and os.access(candidate, os.X_OK)
        ):
            return candidate.resolve()

    raise ValueError("Codex executable not found")


def inspect_runtime():
    binary = resolve_binary()

    result = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )

    parts = result.stdout.strip().split()

    if len(parts) != 2 or parts[0] not in {
        "codex", "codex-cli"
    }:
        raise ValueError("Unexpected version output")

    version = parts[1]

    return {
        "runtime": "codex",
        "version": version,
        "tested_version": TESTED_VERSION,
        "compatibility": (
            "TESTED_VERSION"
            if version == TESTED_VERSION
            else "UNVERIFIED_VERSION"
        ),
        "inference_performed": False,
    }
