"""Open local verification artifacts relative to verified directories."""

import os
import stat
import sys

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from core.platform_support import WINDOWS, directory_stat, file_stat

if WINDOWS:
    from core import windows_fs


def identity(metadata):
    return metadata.st_dev, metadata.st_ino


def artifact_path(path):
    if WINDOWS:
        return windows_fs.checked_path(path)
    path = Path(path).expanduser().absolute()
    if path.anchor != "/" or ".." in path.parts or len(path.parts) < 2:
        raise ValueError("Expected an absolute artifact path without parent traversal")
    # Darwin's system-managed temporary directories have standard aliases.
    if sys.platform == "darwin" and path.parts[1] in ("tmp", "var"):
        physical = Path("/private") / path.relative_to("/")
        alias = Path("/") / path.parts[1]
        if not alias.samefile(Path("/private") / alias.name):
            raise ValueError("Unexpected system directory alias")
        return physical
    return path


@contextmanager
def directory(path, excluded, *, create=False):
    if WINDOWS:
        with windows_fs.directory(path, excluded, create=create) as directory_handle:
            yield directory_handle
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in path.parts[1:]:
            try:
                child = os.open(part, flags, dir_fd=fd)
            except FileNotFoundError:
                if not create:
                    raise
                try:
                    os.mkdir(part, mode=0o700, dir_fd=fd)
                except FileExistsError:
                    pass
                child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            if identity(os.fstat(fd)) == excluded:
                raise ValueError("Evidence artifacts must be outside workspace")
        yield fd
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Artifact:
    path: Path
    parent_fd: object
    excluded: tuple[int, int] | None

    def metadata(self):
        if WINDOWS:
            return windows_fs.file_metadata(self.parent_fd, self.path.name)
        return os.stat(self.path.name, dir_fd=self.parent_fd, follow_symlinks=False)

    def require_absent(self):
        try:
            self.metadata()
        except FileNotFoundError:
            return
        raise ValueError("Evidence artifact already exists")

    def verify(self, stream=None):
        with directory(self.path.parent, self.excluded) as fd:
            if identity(directory_stat(fd)) != identity(directory_stat(self.parent_fd)):
                raise ValueError("Evidence directory was replaced")
        if stream is not None:
            opened = file_stat(stream.fileno())
            named = self.metadata()
            if (
                not stat.S_ISREG(opened.st_mode)
                or opened.st_nlink != 1
                or identity(opened) != identity(named)
            ):
                raise ValueError("Evidence file was replaced or has multiple links")
            return opened

    @contextmanager
    def open(self, *, create=False, verify_on_close=True, writable=False):
        self.verify()
        if WINDOWS:
            fd = windows_fs.open_file(self.parent_fd, self.path.name, create=create, writable=writable)
        else:
            flags = os.O_NOFOLLOW | os.O_NONBLOCK
            if create:
                flags |= os.O_RDWR | os.O_CREAT | os.O_EXCL
            fd = os.open(self.path.name, flags, 0o600, dir_fd=self.parent_fd)
        mode = "w+b" if create else "r+b" if writable and WINDOWS else "rb"
        with os.fdopen(fd, mode) as stream:
            self.verify(stream)
            if not WINDOWS:
                os.set_blocking(fd, True)
            yield stream
            if verify_on_close:
                self.verify(stream)


@contextmanager
def artifact(path, excluded=None):
    path = artifact_path(path)
    with directory(path.parent, excluded) as fd:
        yield Artifact(path, fd, excluded)
