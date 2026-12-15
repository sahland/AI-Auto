"""Small platform boundary for filesystem operations and host command rendering."""

import base64
import json
import re
import os
import shlex
import signal
import sys
from pathlib import Path, PureWindowsPath

WINDOWS = sys.platform == "win32"
HANDLED_SIGNALS = (signal.SIGINT, signal.SIGTERM,
                   signal.SIGBREAK if WINDOWS else signal.SIGHUP)

if WINDOWS:
    from core import windows_fs
else:
    import fcntl
    import pwd


def coordination_home():
    return windows_fs.account_profile() if WINDOWS else Path(pwd.getpwuid(os.geteuid()).pw_dir)


def host_command(argv, *, windows=WINDOWS):
    if not windows:
        return shlex.join(argv)
    executable, bridge, *arguments = argv
    payload = base64.b64encode(json.dumps(arguments).encode("ascii")).decode("ascii")

    def path_expression(path):
        encoded = base64.b64encode(path.encode("utf-8")).decode("ascii")
        return f"([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('{encoded}')))"

    return f"& {path_expression(executable)} {path_expression(bridge)} --windows-handoff '{payload}'"


def decode_windows_handoff(payload):
    raw = base64.b64decode(payload, validate=True)
    if base64.b64encode(raw).decode("ascii") != payload:
        raise ValueError("Noncanonical Windows verification handoff payload")
    argv = json.loads(raw.decode("utf-8"))
    if not isinstance(argv, list) or len(argv) < 13:
        raise ValueError("Expected Windows verification handoff arguments")
    if any(not isinstance(arg, str) or not arg or "\0" in arg for arg in argv):
        raise ValueError("Invalid Windows verification handoff argument")
    for arg in argv:
        arg.encode("utf-8")  # JSON escapes can otherwise introduce lone surrogates.
    paths = [PureWindowsPath(argv[i]) for i in (1, 3, 8, 10)]
    index = 11
    if index + 1 < len(argv) and argv[index] == "--timeout":
        try:
            timeout_value = float(argv[index + 1])
        except ValueError:
            raise ValueError("Invalid Windows verification handoff timeout") from None
        if not (timeout_value > 0):
            raise ValueError("Invalid Windows verification handoff timeout")
        index += 2
    if index + 2 < len(argv) and argv[index].startswith("--task-id=") and argv[index + 1] == "--task-store":
        if not argv[index][10:].strip():
            raise ValueError("Invalid Windows verification handoff task identifier")
        paths.append(PureWindowsPath(argv[index + 2]))
        index += 3
        if index + 1 < len(argv) and argv[index] == "--confirm-legacy-state":
            if not re.fullmatch(r"[0-9a-f]{64}", argv[index + 1]):
                raise ValueError("Invalid Windows verification handoff legacy state")
            index += 2
    if (
        argv[0:4:2] != ["--project", "--contract"]
        or not argv[4].startswith("--check-id=") or not argv[4][11:].strip()
        or argv[5:11:2] != ["--attempt-id", "--receipt", "--log"]
        or index >= len(argv) or argv[index] != "--" or index + 1 >= len(argv)
        or re.fullmatch(r"(?:(?:timeout|workspace)\.)?[a-f0-9]{32}\.[a-f0-9]{64}", argv[6]) is None
        or not all(re.fullmatch(r"[A-Za-z]:\\", p.anchor) and ".." not in p.parts for p in paths)
    ):
        raise ValueError("Invalid Windows verification handoff structure")
    return argv


def directory_stat(directory):
    return windows_fs.directory_stat(directory) if WINDOWS else os.fstat(directory)


def file_stat(fd):
    return windows_fs.file_stat(fd) if WINDOWS else os.fstat(fd)


def list_directory(directory):
    return windows_fs.list_directory(directory) if WINDOWS else os.listdir(directory)


def create_file(directory, name, mode=0o600):
    if WINDOWS:
        return windows_fs.open_file(directory, name, create=True)
    return os.open(name, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode, dir_fd=directory)


def remove_file(directory, name):
    if WINDOWS:
        return windows_fs.remove_file(directory, name)
    os.unlink(name, dir_fd=directory)


def replace_file(directory, source, destination):
    if WINDOWS:
        return windows_fs.replace_file(directory, source, destination)
    os.replace(source, destination, src_dir_fd=directory, dst_dir_fd=directory)


def require_private(directory):
    if WINDOWS:
        return windows_fs.require_private(directory)
    metadata = os.fstat(directory)
    if metadata.st_uid != os.geteuid() or metadata.st_mode & 0o077:
        raise ValueError("Memory directory must be private and developer-controlled")


def require_private_file(fd):
    if WINDOWS:
        return windows_fs.require_private_file(fd)
    metadata = os.fstat(fd)
    if metadata.st_uid != os.geteuid() or (metadata.st_mode & 0o7777) != 0o600:
        raise ValueError("Identity files must be private and user-owned")


def require_user_controlled(directory):
    if WINDOWS:
        return windows_fs.require_user_controlled(directory)
    metadata = os.fstat(directory)
    if metadata.st_uid != os.geteuid() or metadata.st_mode & 0o022:
        raise ValueError("Git administrative directory is not controlled by this user")


def lock_exclusive(stream, nonblocking):
    if WINDOWS:
        return windows_fs.lock_exclusive(stream, nonblocking)
    fcntl.flock(stream, fcntl.LOCK_EX | (fcntl.LOCK_NB if nonblocking else 0))
