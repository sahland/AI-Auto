"""Read-only Antigravity runtime discovery."""

import os
import plistlib
import re
import shutil
import subprocess
from pathlib import Path


APP_BUNDLES = {
    "desktop_app_version": Path("/Applications/Antigravity.app/Contents/Info.plist"),
    "ide_version": Path("/Applications/Antigravity IDE.app/Contents/Info.plist"),
}

VERSION_PATTERN = re.compile(r"^[0-9]+(?:\.[0-9]+){1,2}(?:[-+][0-9A-Za-z.-]+)?$")


def resolve_binary():
    override = os.environ.get("AI_AUTO_ANTIGRAVITY_BIN")

    if override:
        candidates = (Path(override).expanduser(),)
    else:
        located = shutil.which("agy")
        candidates = (
            Path(located) if located else None,
            Path.home() / ".local/bin/agy",
        )

    for candidate in candidates:
        if (
            candidate is not None
            and candidate.is_file()
            and os.access(candidate, os.X_OK)
        ):
            return candidate.resolve()

    raise ValueError("Antigravity executable not found")


def inspect_app_version(plist_path):
    try:
        with plist_path.open("rb") as stream:
            data = plistlib.load(stream)
    except (OSError, ValueError, plistlib.InvalidFileException):
        return None
    version = data.get("CFBundleShortVersionString")
    return version if isinstance(version, str) and version.strip() else None


def parse_version(stdout):
    parts = stdout.strip().split()
    if len(parts) == 1:
        version = parts[0]
    elif len(parts) == 2 and parts[0] in {"agy", "antigravity"}:
        version = parts[1]
    else:
        raise ValueError("Unexpected version output")

    if not VERSION_PATTERN.fullmatch(version):
        raise ValueError("Unexpected version output")
    return version


def inspect_runtime():
    binary = resolve_binary()

    result = subprocess.run(
        [str(binary), "--version"],
        capture_output=True,
        text=True,
        timeout=15,
        check=True,
    )

    version = parse_version(result.stdout)

    return {
        "runtime": "antigravity",
        "version": version,
        "tested_version": None,
        "compatibility": "DETECTED_UNQUALIFIED",
        "qualification": "not_qualified",
        **{
            key: inspect_app_version(path)
            for key, path in APP_BUNDLES.items()
        },
        "inference_performed": False,
    }
