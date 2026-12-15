"""Read-only Antigravity runtime discovery."""

import ctypes
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path


WINDOWS = sys.platform == "win32"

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


def resolve_windows_desktop_binary():
    if not WINDOWS:
        return None
    override = os.environ.get("AI_AUTO_ANTIGRAVITY_DESKTOP_BIN")
    if override:
        candidates = (Path(override).expanduser(),)
    else:
        local_app_data = os.environ.get("LOCALAPPDATA")
        base = Path(local_app_data) if local_app_data else Path.home() / "AppData/Local"
        candidates = (base / "Programs/Antigravity/Antigravity.exe",)

    for candidate in candidates:
        if candidate.is_file():
            return candidate.resolve()
    return None


def inspect_windows_pe_version(executable):
    if not WINDOWS or executable is None or not executable.is_file():
        return None
    try:
        version_dll = ctypes.WinDLL("version", use_last_error=True)
        get_size = version_dll.GetFileVersionInfoSizeW
        get_size.argtypes = (ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_uint32))
        get_size.restype = ctypes.c_uint32

        get_info = version_dll.GetFileVersionInfoW
        get_info.argtypes = (ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p)
        get_info.restype = ctypes.c_int

        ver_query = version_dll.VerQueryValueW
        ver_query.argtypes = (
            ctypes.c_void_p, ctypes.c_wchar_p,
            ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_uint32),
        )
        ver_query.restype = ctypes.c_int

        class FixedFileInfo(ctypes.Structure):
            _fields_ = [
                ("dwSignature", ctypes.c_uint32),
                ("dwStrucVersion", ctypes.c_uint32),
                ("dwFileVersionMS", ctypes.c_uint32),
                ("dwFileVersionLS", ctypes.c_uint32),
                ("dwProductVersionMS", ctypes.c_uint32),
                ("dwProductVersionLS", ctypes.c_uint32),
            ]

        path_text = str(executable)
        handle = ctypes.c_uint32(0)
        size = get_size(path_text, ctypes.byref(handle))
        if not size:
            return None
        buffer = ctypes.create_string_buffer(size)
        if not get_info(path_text, 0, size, buffer):
            return None
        value_ptr = ctypes.c_void_p()
        value_len = ctypes.c_uint32(0)
        if not ver_query(buffer, "\\", ctypes.byref(value_ptr), ctypes.byref(value_len)):
            return None
        if not value_ptr.value or value_len.value < ctypes.sizeof(FixedFileInfo):
            return None
        fixed = FixedFileInfo.from_address(value_ptr.value)
        if fixed.dwSignature != 0xFEEF04BD:
            return None
        major = (fixed.dwProductVersionMS >> 16) & 0xFFFF
        minor = fixed.dwProductVersionMS & 0xFFFF
        patch = (fixed.dwProductVersionLS >> 16) & 0xFFFF
        version = f"{major}.{minor}.{patch}"
        return version if VERSION_PATTERN.fullmatch(version) else None
    except (OSError, ValueError, AttributeError):
        return None


def inspect_app_version(plist_path):
    if WINDOWS:
        if plist_path == APP_BUNDLES["desktop_app_version"]:
            return inspect_windows_pe_version(resolve_windows_desktop_binary())
        return None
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
    override = os.environ.get("AI_AUTO_ANTIGRAVITY_BIN")
    cli_version = None
    cli_available = False

    if override:
        binary = resolve_binary()
        result = subprocess.run(
            [str(binary), "--version"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        cli_version = parse_version(result.stdout)
        cli_available = True
    else:
        try:
            binary = resolve_binary()
        except ValueError:
            binary = None
        if binary is not None:
            result = subprocess.run(
                [str(binary), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=True,
            )
            cli_version = parse_version(result.stdout)
            cli_available = True

    bundles = {
        key: inspect_app_version(path)
        for key, path in APP_BUNDLES.items()
    }
    desktop_version = bundles["desktop_app_version"]
    desktop_available = desktop_version is not None

    if not cli_available and not desktop_available:
        raise ValueError("Antigravity executable not found")

    supported_modes = []
    if desktop_available:
        supported_modes.append("desktop_interactive")
    if cli_available:
        supported_modes.append("headless_cli")

    return {
        "runtime": "antigravity",
        "version": cli_version if cli_available else desktop_version,
        "cli_available": cli_available,
        "cli_version": cli_version,
        "desktop_available": desktop_available,
        "supported_execution_modes": supported_modes,
        "tested_version": None,
        "compatibility": "DETECTED_UNQUALIFIED",
        "qualification": "not_qualified",
        **bundles,
        "inference_performed": False,
    }
