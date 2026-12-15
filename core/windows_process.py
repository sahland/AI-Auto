"""Win32 process creation with kernel-enforced Job Object membership."""

import ctypes as C
import msvcrt
import os
import stat
import subprocess
import time
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as W
from pathlib import Path

from core.windows_fs import REPARSE, api, close, kernel, require


class StartupInfo(C.Structure):
    _fields_ = [
        ("size", W.DWORD), ("reserved", W.LPWSTR), ("desktop", W.LPWSTR),
        ("title", W.LPWSTR), ("x", W.DWORD), ("y", W.DWORD),
        ("x_size", W.DWORD), ("y_size", W.DWORD), ("x_chars", W.DWORD),
        ("y_chars", W.DWORD), ("fill", W.DWORD), ("flags", W.DWORD),
        ("show", W.WORD), ("reserved_length", W.WORD), ("reserved_data", C.c_void_p),
        ("stdin", W.HANDLE), ("stdout", W.HANDLE), ("stderr", W.HANDLE),
    ]


class StartupInfoEx(C.Structure):
    _fields_ = [("info", StartupInfo), ("attributes", C.c_void_p)]


class ProcessInfo(C.Structure):
    _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE),
                ("process_id", W.DWORD), ("thread_id", W.DWORD)]


class BasicLimits(C.Structure):
    _fields_ = [
        ("process_time", C.c_longlong), ("job_time", C.c_longlong), ("flags", W.DWORD),
        ("minimum_working_set", C.c_size_t), ("maximum_working_set", C.c_size_t),
        ("active_process_limit", W.DWORD), ("affinity", C.c_size_t),
        ("priority", W.DWORD), ("scheduling", W.DWORD),
    ]


class ExtendedLimits(C.Structure):
    _fields_ = [("basic", BasicLimits), ("io", C.c_ulonglong * 6),
                ("memory_limits", C.c_size_t * 4)]


class Accounting(C.Structure):
    _fields_ = [("times", C.c_longlong * 4), ("faults", W.DWORD),
                ("total", W.DWORD), ("active", W.DWORD), ("terminated", W.DWORD)]


new_job = api(kernel, "CreateJobObjectW", W.HANDLE, C.c_void_p, W.LPCWSTR)
set_job = api(kernel, "SetInformationJobObject", W.BOOL, W.HANDLE, C.c_int, C.c_void_p, W.DWORD)
query_job = api(kernel, "QueryInformationJobObject", W.BOOL, W.HANDLE, C.c_int, C.c_void_p,
                W.DWORD, C.c_void_p)
terminate_job = api(kernel, "TerminateJobObject", W.BOOL, W.HANDLE, W.UINT)
initialize_attributes = api(kernel, "InitializeProcThreadAttributeList", W.BOOL, C.c_void_p,
                            W.DWORD, W.DWORD, C.POINTER(C.c_size_t))
update_attribute = api(kernel, "UpdateProcThreadAttribute", W.BOOL, C.c_void_p, W.DWORD,
                       C.c_size_t, C.c_void_p, C.c_size_t, C.c_void_p, C.c_void_p)
delete_attributes = api(kernel, "DeleteProcThreadAttributeList", None, C.c_void_p)
create_process = api(kernel, "CreateProcessW", W.BOOL, W.LPCWSTR, W.LPWSTR, C.c_void_p, C.c_void_p,
                     W.BOOL, W.DWORD, C.c_void_p, W.LPCWSTR, C.POINTER(StartupInfoEx),
                     C.POINTER(ProcessInfo))
wait_process = api(kernel, "WaitForSingleObject", W.DWORD, W.HANDLE, W.DWORD)
exit_code = api(kernel, "GetExitCodeProcess", W.BOOL, W.HANDLE, C.POINTER(W.DWORD))

JOB_LIST = 0x0002000D
HANDLE_LIST = 0x00020002
CREATE_FLAGS = 0x00080000 | 0x00000400 | 0x00000008  # Extended startup, Unicode, detached (no console host).


def executable(argv0, root):
    name = Path(argv0)
    if name.anchor and not name.is_absolute():
        raise ValueError("Drive-relative Windows executable paths are unsupported")
    if "/" in argv0 or chr(92) in argv0 or name.drive:
        selected = root / name
        if not selected.suffix:
            selected = selected.with_suffix(".exe")
    else:
        filename = name if name.suffix else name.with_suffix(".exe")
        directories = (Path(part) for part in os.get_exec_path() if part)
        selected = next((path / filename for path in directories
                         if path.is_absolute() and (path / filename).is_file()), None)
    if selected is None or selected.suffix.lower() != ".exe" or not selected.is_file():
        raise ValueError("Windows verification requires a native .exe executable")
    metadata = selected.lstat()
    if getattr(metadata, "st_file_attributes", 0) & REPARSE or not stat.S_ISREG(metadata.st_mode):
        raise ValueError("Windows executable reparse points are unsupported")
    return str(selected.absolute())


def active_processes(job):
    counts = Accounting()
    require(query_job(job, 1, C.byref(counts), C.sizeof(counts), None))
    return counts.active


@contextmanager
def process_job(argv, root, stdin, stdout, stderr, env=None):
    """Create the process inside the job before its first instruction executes."""
    image = executable(argv[0], root)
    with ExitStack() as stack:
        job = require(new_job(None, None))
        stack.callback(close, job)
        settings = ExtendedLimits()
        settings.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        require(set_job(job, 9, C.byref(settings), C.sizeof(settings)))
        size = C.c_size_t()
        initialize_attributes(None, 2, 0, C.byref(size))
        if not size.value:
            raise C.WinError(C.get_last_error())
        attributes = C.create_string_buffer(size.value)
        require(initialize_attributes(attributes, 2, 0, C.byref(size)))
        stack.callback(delete_attributes, attributes)
        handles = {}
        for stream in (stdin, stdout, stderr):
            fd = stream.fileno()
            if fd not in handles:
                duplicate = os.dup(fd)
                stack.callback(os.close, duplicate)
                handle = msvcrt.get_osfhandle(duplicate)
                os.set_handle_inheritable(handle, True)
                handles[fd] = handle
        inherited = (W.HANDLE * len(handles))(*handles.values())
        jobs = (W.HANDLE * 1)(job)
        require(update_attribute(attributes, 0, HANDLE_LIST, inherited, C.sizeof(inherited), None, None))
        require(update_attribute(attributes, 0, JOB_LIST, jobs, C.sizeof(jobs), None, None))
        startup = StartupInfoEx()
        startup.info.size = C.sizeof(startup)
        startup.info.flags = 0x100  # STARTF_USESTDHANDLES
        startup.info.stdin, startup.info.stdout, startup.info.stderr = (
            handles[s.fileno()] for s in (stdin, stdout, stderr)
        )
        startup.attributes = C.cast(attributes, C.c_void_p)
        command = C.create_unicode_buffer(subprocess.list2cmdline(argv))
        block = None
        if env is not None:
            block = C.create_unicode_buffer("\0".join(
                f"{key}={value}" for key, value in sorted(env.items(), key=lambda item: item[0].upper())
            ) + "\0")
        process = ProcessInfo()
        require(create_process(image, command, None, None, True, CREATE_FLAGS, block, str(root),
                               C.byref(startup), C.byref(process)))
        stack.callback(close, process.process)
        stack.callback(close, process.thread)
        # The child has its own copies. Remove inheritable handles from this process.
        for handle in handles.values():
            os.set_handle_inheritable(handle, False)
        try:
            yield job, process.process
        finally:
            if active_processes(job):
                require(terminate_job(job, 1))
            deadline = time.monotonic() + 5
            while active_processes(job):
                if time.monotonic() >= deadline:
                    raise RuntimeError("Managed Windows process cleanup could not be confirmed")
                time.sleep(0.025)


def execute(argv, root, stdin, stdout, stderr, timeout, check_cancelled, env=None):
    deadline = time.monotonic() + timeout
    check_cancelled()
    with process_job(argv, root, stdin, stdout, stderr, env) as (job, process):
        while True:
            check_cancelled()
            if time.monotonic() >= deadline:
                return None, "TIMEOUT"
            result = wait_process(process, 25)
            if result == 0:
                code = W.DWORD()
                require(exit_code(process, C.byref(code)))
                if active_processes(job):
                    return code.value, "INCOMPLETE"
                return code.value, "PASS" if code.value == 0 else "FAIL"
            if result != 258:
                raise C.WinError(C.get_last_error())
