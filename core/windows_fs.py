"""Win32 artifact operations on ordinary local NTFS paths."""

import ctypes as C
import msvcrt
import os
import re
import stat
import struct
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as W
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from core.windows_rename import rename_buffer

kernel = C.WinDLL("kernel32", use_last_error=True)
security = C.WinDLL("advapi32", use_last_error=True)
profiles = C.WinDLL("userenv", use_last_error=True)
nt = C.WinDLL("ntdll")


def api(library, name, result, *args):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = args
    return function


def require(result):
    if not result:
        raise C.WinError(C.get_last_error())
    return result


class Information(C.Structure):
    _fields_ = [
        ("attributes", W.DWORD), ("created", W.FILETIME), ("accessed", W.FILETIME),
        ("modified", W.FILETIME), ("volume", W.DWORD), ("size_high", W.DWORD),
        ("size_low", W.DWORD), ("links", W.DWORD), ("index_high", W.DWORD),
        ("index_low", W.DWORD),
    ]


class Overlapped(C.Structure):
    _fields_ = [("internal", C.c_size_t), ("internal_high", C.c_size_t),
                ("offset", W.DWORD), ("offset_high", W.DWORD), ("event", W.HANDLE)]


class UnicodeName(C.Structure):
    _fields_ = [("length", W.USHORT), ("capacity", W.USHORT), ("buffer", C.c_void_p)]


class ObjectAttributes(C.Structure):
    _fields_ = [("size", W.DWORD), ("root", W.HANDLE), ("name", C.POINTER(UnicodeName)),
                ("flags", W.DWORD), ("security", C.c_void_p), ("security_quality", C.c_void_p)]


class IOStatus(C.Structure):
    _fields_ = [("status_or_pointer", C.c_void_p), ("information", C.c_size_t)]


nt_open = api(nt, "NtCreateFile", C.c_long, C.POINTER(W.HANDLE), W.DWORD,
              C.POINTER(ObjectAttributes), C.POINTER(IOStatus), C.c_void_p, W.DWORD,
              W.DWORD, W.DWORD, W.DWORD, C.c_void_p, W.DWORD)
nt_set = api(nt, "NtSetInformationFile", C.c_long, W.HANDLE, C.POINTER(IOStatus),
             C.c_void_p, W.DWORD, C.c_int)
nt_to_error = api(nt, "RtlNtStatusToDosError", W.ULONG, C.c_long)
nt_list = api(nt, "NtQueryDirectoryFile", C.c_long, W.HANDLE, W.HANDLE, C.c_void_p,
              C.c_void_p, C.POINTER(IOStatus), C.c_void_p, W.ULONG, C.c_int,
              C.c_ubyte, C.c_void_p, C.c_ubyte)

open_handle = api(kernel, "CreateFileW", W.HANDLE, W.LPCWSTR, W.DWORD,
                  W.DWORD, C.c_void_p, W.DWORD, W.DWORD, W.HANDLE)
close = api(kernel, "CloseHandle", W.BOOL, W.HANDLE)
get_info = api(kernel, "GetFileInformationByHandle", W.BOOL, W.HANDLE, C.POINTER(Information))
get_info_ex = api(kernel, "GetFileInformationByHandleEx", W.BOOL, W.HANDLE, C.c_int,
                  C.c_void_p, W.DWORD)
query_device = api(kernel, "QueryDosDeviceW", W.DWORD, W.LPCWSTR, W.LPWSTR, W.DWORD)
drive_type = api(kernel, "GetDriveTypeW", W.UINT, W.LPCWSTR)
volume_info = api(kernel, "GetVolumeInformationW", W.BOOL, W.LPCWSTR, W.LPWSTR, W.DWORD,
                  C.c_void_p, C.c_void_p, C.c_void_p, W.LPWSTR, W.DWORD)
final_path = api(kernel, "GetFinalPathNameByHandleW", W.DWORD, W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD)
lock_file = api(kernel, "LockFileEx", W.BOOL, W.HANDLE, W.DWORD, W.DWORD, W.DWORD,
                W.DWORD, C.POINTER(Overlapped))
get_security = api(security, "GetSecurityInfo", W.DWORD, W.HANDLE, W.DWORD, W.DWORD,
                   C.c_void_p, C.c_void_p, C.c_void_p, C.c_void_p, C.POINTER(C.c_void_p))
to_sddl = api(security, "ConvertSecurityDescriptorToStringSecurityDescriptorW", W.BOOL,
              C.c_void_p, W.DWORD, W.DWORD, C.POINTER(C.c_wchar_p), C.c_void_p)
from_sddl = api(security, "ConvertStringSecurityDescriptorToSecurityDescriptorW", W.BOOL,
                W.LPCWSTR, W.DWORD, C.POINTER(C.c_void_p), C.c_void_p)
local_free = api(kernel, "LocalFree", C.c_void_p, C.c_void_p)
current_process = api(kernel, "GetCurrentProcess", W.HANDLE)
open_token = api(security, "OpenProcessToken", W.BOOL, W.HANDLE, W.DWORD, C.POINTER(W.HANDLE))
profile_directory = api(profiles, "GetUserProfileDirectoryW", W.BOOL, W.HANDLE, W.LPWSTR,
                        C.POINTER(W.DWORD))
token_info = api(security, "GetTokenInformation", W.BOOL, W.HANDLE, W.DWORD, C.c_void_p,
                 W.DWORD, C.POINTER(W.DWORD))
sid_string = api(security, "ConvertSidToStringSidW", W.BOOL, C.c_void_p, C.POINTER(C.c_wchar_p))

INVALID_HANDLE = C.c_void_p(-1).value
READ_CONTROL = 0x20000
READ_ATTRIBUTES = 0x80
TRAVERSE = 0x20
GENERIC_READ = 0x80000000
GENERIC_WRITE = 0x40000000
REPARSE = 0x400
DIRECTORY = 0x10
NO_FOLLOW = 0x00200000
BACKUP_SEMANTICS = 0x02000000


def validate_component(name):
    reserved = os.path.isreserved(name) if hasattr(os.path, "isreserved") else Path(name).is_reserved()
    if (name in {"", ".", ".."} or name.endswith((" ", "."))
            or len(name.encode("utf-16-le")) > 510
            or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or reserved):
        raise ValueError("Unsupported Windows path component")


def checked_path(path, *, allow_root=False):
    path = Path(path).expanduser()
    if path.drive and not path.is_absolute():
        raise ValueError("Drive-relative Windows paths are unsupported")
    path = path.absolute()
    if not re.fullmatch(r"[A-Za-z]:\\", path.anchor) or (not allow_root and len(path.parts) < 2):
        raise ValueError("A local Windows drive path is required")
    for part in path.parts[1:]:
        validate_component(part)
    return path


def require_ntfs(path):
    filesystem = C.create_unicode_buffer(32)
    device = C.create_unicode_buffer(32768)
    require(query_device(path.drive, device, len(device)))
    if drive_type(path.anchor) != 3 or not re.fullmatch(r"\\Device\\HarddiskVolume[0-9]+", device.value):
        raise ValueError("A fixed local NTFS drive is required")
    require(volume_info(path.anchor, None, 0, None, None, None, filesystem, len(filesystem)))
    if filesystem.value != "NTFS":
        raise ValueError("A fixed local NTFS drive is required")


def information(handle):
    info = Information()
    require(get_info(handle, C.byref(info)))
    return info


def stat_information(info, mode):
    def nanoseconds(value):
        return ((value.dwHighDateTime << 32 | value.dwLowDateTime) - 116444736000000000) * 100

    return SimpleNamespace(
        st_dev=info.volume, st_ino=info.index_high << 32 | info.index_low,
        st_nlink=info.links, st_size=info.size_high << 32 | info.size_low,
        st_mode=mode, st_mtime_ns=nanoseconds(info.modified), st_ctime_ns=nanoseconds(info.created),
    )


def validated_handle(handle, *, directory):
    try:
        info = information(handle)
        if info.attributes & REPARSE or bool(info.attributes & DIRECTORY) != directory:
            raise ValueError("Unexpected file type or Windows reparse point")
        if directory:
            flags = W.DWORD()
            require(get_info_ex(handle, 23, C.byref(flags), C.sizeof(flags)))  # FileCaseSensitiveInfo
            if flags.value:
                raise ValueError("Case-sensitive Windows directories are unsupported")
        elif info.links != 1:
            raise ValueError("Expected a singly linked artifact")
        return handle
    except BaseException:
        close(handle)
        raise


def nt_check(status):
    if status < 0:
        raise C.WinError(nt_to_error(status))


def child_handle(parent, name, access, share, *, create=False, directory=False):
    validate_component(name)
    encoded_length = len(name.encode("utf-16-le"))
    name_buffer = C.create_unicode_buffer(name)
    native_name = UnicodeName(encoded_length, encoded_length + 2, C.addressof(name_buffer))
    descriptor = C.c_void_p()
    if create:
        acl = f"D:P(A;;FA;;;{user_sid()})(A;;FA;;;SY)(A;;FA;;;BA)"
        require(from_sddl(acl, 1, C.byref(descriptor), None))
    attributes = ObjectAttributes(C.sizeof(ObjectAttributes), parent, C.pointer(native_name),
                                  0x40, descriptor, None)
    handle = W.HANDLE()
    # Use a synchronous handle and refuse reparse processing for the named child.
    options = NO_FOLLOW | 0x20 | (1 if directory else 0x40)
    try:
        nt_check(nt_open(C.byref(handle), access | 0x100000, C.byref(attributes),
                         C.byref(IOStatus()), None, 0x80, share, 2 if create else 1,
                         options, None, 0))
    finally:
        if descriptor:
            local_free(descriptor)
    return validated_handle(handle.value, directory=directory)


@dataclass(frozen=True)
class Directory:
    handle: int


@contextmanager
def directory(path, excluded, *, create=False):
    path = checked_path(path, allow_root=True)
    require_ntfs(path)
    # Rename opens the target directory internally for FILE_WRITE_DATA. Allow
    # write sharing on directory guards, but deny delete sharing throughout
    # traversal so checked ancestors cannot be renamed or removed.
    with ExitStack() as stack:
        handle = open_handle(path.anchor, READ_ATTRIBUTES | TRAVERSE, 3, None, 3,
                             NO_FOLLOW | BACKUP_SEMANTICS, None)
        if handle == INVALID_HANDLE:
            raise C.WinError(C.get_last_error())
        handle = validated_handle(handle, directory=True)
        stack.callback(close, handle)
        for index, part in enumerate((None, *path.parts[1:])):
            if part is not None:
                access = READ_ATTRIBUTES | TRAVERSE
                if index == len(path.parts) - 1:
                    access |= READ_CONTROL
                try:
                    child = child_handle(handle, part, access, 3, directory=True)
                except FileNotFoundError:
                    if not create:
                        raise
                    try:
                        child = child_handle(handle, part, access, 3, create=True, directory=True)
                    except FileExistsError:
                        child = child_handle(handle, part, access, 3, directory=True)
                stack.callback(close, child)
                handle = child
            info = directory_stat(Directory(handle))
            if (info.st_dev, info.st_ino) == excluded:
                raise ValueError("Evidence artifacts must be outside workspace")
        yield Directory(handle)


def create_directory(parent, name):
    close(child_handle(parent.handle, name, READ_ATTRIBUTES, 3, create=True, directory=True))


def canonical_directory(path):
    with directory(path, None) as item:
        buffer = C.create_unicode_buffer(32768)
        size = require(final_path(item.handle, buffer, len(buffer), 0))
        if size >= len(buffer) or not buffer.value.startswith("\\\\?\\"):
            raise ValueError("Could not establish canonical Windows checkout path")
        return checked_path(buffer.value[4:])


def directory_stat(item):
    return stat_information(information(item.handle), stat.S_IFDIR)


def list_directory(item):
    # ReOpenFile cannot reopen our NtCreateFile directory guards on Windows.
    # An empty relative NT name reopens the same object with its own scan cursor.
    name = UnicodeName(0, 0, None)
    attributes = ObjectAttributes(C.sizeof(ObjectAttributes), item.handle, C.pointer(name),
                                  0x40, None, None)
    result = W.HANDLE()
    nt_check(nt_open(C.byref(result), GENERIC_READ | 0x100000, C.byref(attributes),
                     C.byref(IOStatus()), None, 0, 3, 1, NO_FOLLOW | 0x20 | 1, None, 0))
    handle = result.value
    handle = validated_handle(handle, directory=True)
    names = []
    try:
        block = C.create_string_buffer(65536)
        restart = True
        while True:
            result = IOStatus()
            status = nt_list(handle, None, None, None, C.byref(result), block, len(block),
                             12, False, None, restart)  # FileNamesInformation
            if status < 0 and nt_to_error(status) in (2, 18):  # No entries or no more files.
                return names
            nt_check(status)
            restart = False
            if not 12 <= result.information <= len(block):
                raise ValueError("Invalid Windows directory enumeration")
            offset = 0
            while True:
                following, _, length = struct.unpack_from("<III", block, offset)
                end = offset + 12 + length
                if end > result.information or (following and following < 12 + length):
                    raise ValueError("Invalid Windows directory entry")
                name = block[offset + 12:end].decode("utf-16-le")
                if name not in {".", ".."}:
                    names.append(name)
                if not following:
                    break
                offset += following
                if offset + 12 > result.information:
                    raise ValueError("Invalid Windows directory entry offset")
    finally:
        close(handle)


def file_stat(fd):
    info = information(msvcrt.get_osfhandle(fd))
    return stat_information(info, os.fstat(fd).st_mode)


def file_metadata(item, name):
    handle = child_handle(item.handle, name, READ_ATTRIBUTES, 3)
    try:
        info = information(handle)
        mode = stat.S_IFREG | (0o444 if info.attributes & 1 else 0o666)
        return stat_information(info, mode)
    finally:
        close(handle)


def open_file(item, name, *, create=False, writable=False):
    writable = writable or create
    access = GENERIC_READ | (GENERIC_WRITE if writable else 0)
    handle = child_handle(item.handle, name, access, 3, create=create)
    try:
        return msvcrt.open_osfhandle(handle, os.O_BINARY | (os.O_RDWR if writable else os.O_RDONLY))
    except BaseException:
        close(handle)
        raise


def remove_file(item, name):
    handle = child_handle(item.handle, name, READ_ATTRIBUTES | 0x10000, 7)
    try:
        delete = C.c_ubyte(1)
        nt_check(nt_set(handle, C.byref(IOStatus()), C.byref(delete), C.sizeof(delete), 13))
    finally:
        close(handle)


def replace_file(item, source, destination, *, exclusive=False):
    validate_component(destination)
    handle = child_handle(item.handle, source, READ_ATTRIBUTES | 0x10000, 7)
    try:
        buffer = rename_buffer(item.handle, destination, exclusive=exclusive)
        nt_check(nt_set(handle, C.byref(IOStatus()), buffer, len(buffer), 10))
    finally:
        close(handle)


def lock_exclusive(stream, nonblocking):
    flags = 2 | int(nonblocking)
    if not lock_file(msvcrt.get_osfhandle(stream.fileno()), flags, 0, 1, 0, C.byref(Overlapped())):
        error = C.get_last_error()
        if error == 33 and nonblocking:
            raise BlockingIOError("Windows task store is already locked")
        raise C.WinError(error)


@contextmanager
def account_token():
    token = W.HANDLE()
    require(open_token(current_process(), 8, C.byref(token)))
    try:
        yield token
    finally:
        close(token)


def account_profile():
    with account_token() as token:
        size = W.DWORD()
        if profile_directory(token, None, C.byref(size)) or C.get_last_error() != 122 or not size.value:
            raise OSError("Could not resolve the Windows account profile")
        buffer = C.create_unicode_buffer(size.value)
        require(profile_directory(token, buffer, C.byref(size)))
    profile = Path(buffer.value)
    if not profile.is_absolute():
        raise ValueError("Windows account profile must be an absolute path")
    return canonical_directory(profile)


def user_sid():
    with account_token() as token:
        size = W.DWORD()
        token_info(token, 1, None, 0, C.byref(size))
        if not size.value:
            raise C.WinError(C.get_last_error())
        buffer = C.create_string_buffer(size.value)
        require(token_info(token, 1, buffer, size.value, C.byref(size)))
        result = C.c_wchar_p()
        require(sid_string(C.cast(buffer, C.POINTER(C.c_void_p))[0], C.byref(result)))
        try:
            return result.value
        finally:
            local_free(result)


def require_private_handle(handle):
    descriptor = C.c_void_p()
    owner_sid, acl_pointer = C.c_void_p(), C.c_void_p()
    status = get_security(handle, 1, 5, C.byref(owner_sid), None, C.byref(acl_pointer),
                          None, C.byref(descriptor))
    if status:
        raise C.WinError(status)
    try:
        result = C.c_wchar_p()
        require(to_sddl(descriptor, 1, 5, C.byref(result), None))
        try:
            owner, delimiter, dacl = result.value.partition("D:")
        finally:
            local_free(result)
    finally:
        local_free(descriptor)
    account = user_sid()
    acl = re.fullmatch(r"(?:P|AI|AR)*(\([^()]+\)(?:\([^()]+\))*)", dacl)
    if owner != "O:" + account or not delimiter or acl is None:
        raise ValueError("Windows store requires a private developer-owned DACL")
    for ace in re.findall(r"\(([^()]+)\)", acl[1]):
        fields = ace.split(";")
        if len(fields) != 6 or fields[0] not in {"A", "D"} or (
                fields[0] == "A" and fields[5] not in {account, "SY", "BA", "OW"}):
            raise ValueError("Windows store ACL includes an unsupported trustee or rule")


def require_private(item):
    require_private_handle(item.handle)


def require_private_file(fd):
    require_private_handle(msvcrt.get_osfhandle(fd))


_WRITE_RIGHTS = frozenset({"GA", "GW", "FA", "FW", "SD", "WD", "WO", "CC", "DC", "WP", "SW", "RP", "LC"})


def _grants_write_access(rights):
    if not rights:
        return True  # Fail closed on empty/unknown rights field.
    if rights.startswith("0x"):
        try:
            mask = int(rights, 16)
        except ValueError:
            return True
        # Reject any write, append, delete, write-DAC, write-owner, or generic write/all bits.
        return bool(mask & 0x500D0116)
    if len(rights) % 2 != 0:
        return True
    tokens = [rights[i:i + 2] for i in range(0, len(rights), 2)]
    if any(t not in {"GR", "GW", "GX", "GA", "FR", "FW", "FX", "FA", "RC", "SD", "WD", "WO",
                     "CC", "DC", "LC", "SW", "RP", "WP", "DT", "LO", "CR", "KA", "KR", "KW", "KX"} for t in tokens):
        return True
    return any(t in _WRITE_RIGHTS for t in tokens)


def require_user_controlled(item):
    descriptor = C.c_void_p()
    owner_sid, acl_pointer = C.c_void_p(), C.c_void_p()
    status = get_security(item.handle, 1, 5, C.byref(owner_sid), None, C.byref(acl_pointer),
                          None, C.byref(descriptor))
    if status:
        raise C.WinError(status)
    try:
        result = C.c_wchar_p()
        require(to_sddl(descriptor, 1, 5, C.byref(result), None))
        try:
            owner, delimiter, dacl = result.value.partition("D:")
        finally:
            local_free(result)
    finally:
        local_free(descriptor)
    account = user_sid()
    acl = re.fullmatch(r"(?:P|AI|AR)*(\([^()]+\)(?:\([^()]+\))*)", dacl)
    if owner != "O:" + account or not delimiter or acl is None:
        raise ValueError("Git administrative directory is not controlled by this user")
    for ace in re.findall(r"\(([^()]+)\)", acl[1]):
        fields = ace.split(";")
        if len(fields) != 6 or fields[0] not in {"A", "D"}:
            raise ValueError("Git administrative directory ACL is unsupported")
        if fields[0] == "A" and fields[5] not in {account, "SY", "BA", "OW"} and _grants_write_access(fields[2]):
            raise ValueError("Git administrative directory grants write access to another trustee")
