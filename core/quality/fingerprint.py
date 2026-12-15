"""Fingerprint a committed Git project's visible working state."""

import hashlib
import json
import os
import re
import stat
import subprocess

from dataclasses import dataclass
from pathlib import Path

from core.platform_support import WINDOWS, directory_stat, file_stat
from core.quality.artifacts import artifact, directory, identity

if WINDOWS:
    from core import windows_fs


FINGERPRINT_VERSION = 2
INDEX_DEBUG = re.compile(
    rb"  ctime: [0-9]+:[0-9]+\n  mtime: [0-9]+:[0-9]+\n"
    rb"  dev: [0-9]+\tino: [0-9]+\n  uid: [0-9]+\tgid: [0-9]+\n"
    rb"  size: [0-9]+\tflags: ([0-9a-f]+)\n"
)


@dataclass(frozen=True)
class WorkspaceSnapshot:
    root: Path
    head: str
    state_id: str
    root_identity: tuple[int, int]


def git(root, *args):
    env = {
        key: value for key, value in os.environ.items()
        if not key.startswith("GIT_")
    }

    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1")

    return subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
        env=env,
        capture_output=True,
        check=True,
        timeout=30,
    ).stdout


def project_root(project):
    try:
        root = (windows_fs.canonical_directory(project) if WINDOWS
                else Path(project).expanduser().resolve(strict=True))
        actual = Path(os.fsdecode(
            git(root, "rev-parse", "--show-toplevel").rstrip(b"\n")
        )).resolve(strict=True)
    except RuntimeError as error:
        raise ValueError("Cannot resolve Git project root") from error

    if (actual != root if WINDOWS else not actual.samefile(root)):
        raise ValueError("Expected explicit Git project root")

    return actual


def supported_index(root):
    raw = git(root, "ls-files", "--stage", "--debug", "-z")
    entries = []
    cursor = 0
    while cursor < len(raw):
        end = raw.index(b"\0", cursor)
        entry = raw[cursor:end]
        debug = INDEX_DEBUG.match(raw, end + 1)
        if debug is None or int(debug[1], 16) != 0:
            raise ValueError("Unsupported Git index flags or format")
        metadata, _ = entry.split(b"\t", 1)
        mode, _, stage = metadata.split()
        if stage != b"0" or mode not in {b"100644", b"100755"}:
            raise ValueError("Unsupported Git index entry")
        entries.append(entry + b"\0")
        cursor = debug.end()
    return b"".join(entries)


def checkout_identity(root):
    if WINDOWS:
        with directory(root, None) as handle:
            return identity(directory_stat(handle))
    return identity(root.stat())


def windows_content(path):
    try:
        with artifact(path) as item, item.open() as stream:
            before = file_stat(stream.fileno())
            digest = hashlib.file_digest(stream, "sha256")
            return before, item.verify(stream), digest
    except FileNotFoundError:
        return None


def workspace_fingerprint(project):
    return workspace_snapshot(project).state_id


def workspace_snapshot(project):
    root = project_root(project)
    if WINDOWS:
        with directory(root, None) as handle:
            return snapshot_root(root, identity(directory_stat(handle)))
    return snapshot_root(root, checkout_identity(root))


def snapshot_root(root, root_identity):
    head = git(root, "rev-parse", "--verify", "HEAD")
    index = supported_index(root)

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

    include(f"aiauto-workspace-v{FINGERPRINT_VERSION}".encode("ascii"))
    include(head)
    include(index)

    seen_windows_paths = set()
    for raw_name in sorted(set(names.split(b"\0"))):
        if not raw_name:
            continue

        relative = Path(os.fsdecode(raw_name))

        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Invalid repository path")

        include(raw_name)
        if WINDOWS:
            if relative in seen_windows_paths:
                raise ValueError("Case-aliased Git paths are unsupported on Windows")
            seen_windows_paths.add(relative)
            entry = windows_content(root / relative)
            if entry is None:
                include(b"missing")
                continue
            before, after, content = entry
        else:
            path = root
            for part in relative.parts:
                path = path / part
                if path.is_symlink():
                    raise ValueError("Symbolic link unsupported")
            if not path.exists():
                include(b"missing")
                continue
            if not stat.S_ISREG(path.stat().st_mode):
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

    if checkout_identity(root) != root_identity:
        raise ValueError("Project directory changed during fingerprinting")
    return WorkspaceSnapshot(
        root, head.decode("ascii").strip(), digest.hexdigest(), root_identity
    )
