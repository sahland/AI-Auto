"""Fingerprint a committed Git project's visible working state."""

import hashlib
import json
import os
import stat
import subprocess

from pathlib import Path


def git(root, *args):
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("GIT_")
    }

    return subprocess.run(
        ["git", "-C", str(root), *args],
        env=env,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


def project_root(project):
    root = Path(project).expanduser().resolve(strict=True)

    actual = Path(os.fsdecode(
        git(root, "rev-parse", "--show-toplevel").rstrip(b"\n")
    )).resolve()

    if actual != root:
        raise ValueError("Expected explicit Git project root")

    return root


def workspace_fingerprint(project):
    root = project_root(project)

    head = git(root, "rev-parse", "--verify", "HEAD")

    index = git(root, "ls-files", "--stage", "-z")

    for entry in index.split(b"\0"):
        if not entry:
            continue

        metadata, _ = entry.split(b"\t", 1)
        mode, _, stage = metadata.split()

        if stage != b"0":
            raise ValueError("Unmerged index entries")

        if mode not in {b"100644", b"100755"}:
            raise ValueError("Unsupported tracked file type")

    names = git(
        root,
        "ls-files",
        "--cached",
        "--others",
        "--exclude-standard",
        "-z",
    )

    digest = hashlib.sha256()

    def include(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    include(b"aiauto-workspace-v1")
    include(head)
    include(index)

    for raw_name in sorted(set(names.split(b"\0"))):
        if not raw_name:
            continue

        relative = Path(os.fsdecode(raw_name))

        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid repository path")

        path = root

        for part in relative.parts:
            path = path / part

            if path.is_symlink():
                raise ValueError("Symbolic link unsupported")

        include(raw_name)

        if not path.exists():
            include(b"missing")
            continue

        metadata = path.stat()

        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("Unsupported workspace file type")

        with path.open("rb") as stream:
            before = os.fstat(stream.fileno())
            content = hashlib.file_digest(stream, "sha256")
            after = os.fstat(stream.fileno())

        if (
            before.st_size != after.st_size
            or before.st_mtime_ns != after.st_mtime_ns
            or before.st_ctime_ns != after.st_ctime_ns
        ):
            raise ValueError("File changed during fingerprinting")

        include(json.dumps({
            "mode": stat.S_IMODE(after.st_mode),
            "size": after.st_size,
        }, sort_keys=True).encode())

        include(content.digest())

    return digest.hexdigest()
