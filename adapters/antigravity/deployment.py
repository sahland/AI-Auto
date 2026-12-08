"""Project-local Antigravity work skill installation."""

import ctypes
import errno
import os
import sys
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from core.quality.artifacts import Artifact, directory
from core.quality.fingerprint import project_root as git_root


ROOT = Path(__file__).resolve().parents[2]
SKILL_SOURCE = ROOT / "adapters/antigravity/skills/aiauto-work/SKILL.md"


def publish_new(fd, source, destination):
    # Python's rename/replace can overwrite an existing destination.
    if sys.platform == "darwin":
        symbol, flags = "renameatx_np", 0x4  # RENAME_EXCL
    elif sys.platform == "linux":
        symbol, flags = "renameat2", 1  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "Exclusive rename is unavailable")
    rename = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if rename is None:
        raise OSError(errno.ENOTSUP, "Exclusive rename is unavailable")
    rename.argtypes = (
        ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
        ctypes.c_char_p, ctypes.c_uint,
    )
    rename.restype = ctypes.c_int
    if rename(fd, os.fsencode(source), fd, os.fsencode(destination), flags) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination)


def install_work(project, *, replace=False):
    root = git_root(project)
    destination = root / ".agents/skills/aiauto-work"
    desired = {
        "SKILL.md": SKILL_SOURCE.read_bytes(),
        "controller-root": (str(ROOT) + "\n").encode(),
    }
    with directory(destination, None, create=True) as fd:
        existing = {}
        for name in desired:
            item = Artifact(destination / name, fd, None)
            try:
                item.metadata()
            except FileNotFoundError:
                continue
            with item.open() as stream:
                existing[name] = stream.read()
        if existing == desired:
            return {"status": "ALREADY_INSTALLED"}
        differs = any(content != desired[name] for name, content in existing.items())
        if differs and replace is not True:
            raise ValueError("Existing work skill differs. Inspect it before using --replace")

        for name, content in desired.items():
            if existing.get(name) == content:
                continue
            item = Artifact(destination / name, fd, None)
            item.verify()
            temporary = f".{uuid4().hex}.tmp"
            handle = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644, dir_fd=fd)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(content)
                item.verify()
                if name in existing:
                    with item.open() as stream:
                        if stream.read() != existing[name]:
                            raise ValueError("Work skill changed during installation")
                    os.replace(temporary, name, src_dir_fd=fd, dst_dir_fd=fd)
                else:
                    publish_new(fd, temporary, name)
            finally:
                with suppress(FileNotFoundError):
                    os.unlink(temporary, dir_fd=fd)
    return {"status": "REPLACED" if differs else "INSTALLED"}
