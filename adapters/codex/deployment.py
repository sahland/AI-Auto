"""Non-overwriting project-local AI-Auto deployment."""

import ctypes
import errno
import hashlib
import json
import os
import sys
from contextlib import suppress
from uuid import uuid4

from core.platform_support import WINDOWS, create_file, remove_file, replace_file
from core.quality.artifacts import Artifact, directory
from core.quality.fingerprint import project_root as git_root
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
RECEIPT = ".aiauto-install.json"

ROLES = ("explorer", "worker", "reviewer")
SKILLS = ("verify", "recover", "critical-review")

COMPONENTS = {
    **{
        f".codex/agents/aiauto-{role}.toml":
        ROOT / f"adapters/codex/agents/aiauto-{role}.toml"
        for role in ROLES
    },
    **{
        f".agents/skills/aiauto-{skill}/SKILL.md":
        ROOT / f"core/skills/aiauto-{skill}/SKILL.md"
        for skill in SKILLS
    },
}


def digest(content):
    return hashlib.sha256(content).hexdigest()


def project_root(project):
    root = Path(project).expanduser().resolve(strict=True)

    if not root.is_dir() or not (root / ".git").exists():
        raise ValueError("Expected an explicit Git project root")

    return root


def checked_path(root, relative):
    current = root
    parts = Path(relative).parts

    if not parts or any(
        part in {"/", "..", "."} for part in parts
    ):
        raise ValueError("Invalid component path")

    for index, part in enumerate(parts):
        current = current / part

        if current.is_symlink():
            raise ValueError(f"Symlink rejected: {relative}")

        if (
            index < len(parts) - 1
            and current.exists()
            and not current.is_dir()
        ):
            raise ValueError(f"Invalid parent: {relative}")

    if current.exists() and not current.is_file():
        raise ValueError(f"Invalid target: {relative}")

    return current


def load_receipt(root):
    path = checked_path(root, RECEIPT)
    data = json.loads(path.read_text(encoding="utf-8"))

    if (
        not isinstance(data, dict)
        or set(data) != {"schema_version", "files"}
        or type(data["schema_version"]) is not int
        or data["schema_version"] != 1
        or not isinstance(data["files"], dict)
        or set(data["files"]) != set(COMPONENTS)
    ):
        raise ValueError("Invalid installation receipt")

    for value in data["files"].values():
        if (
            not isinstance(value, str)
            or len(value) != 64
            or any(c not in "0123456789abcdef" for c in value)
        ):
            raise ValueError("Invalid receipt digest")

    return data


def verify_installed(root, receipt):
    for relative, expected in receipt["files"].items():
        path = checked_path(root, relative)

        if not path.is_file():
            raise ValueError(f"Installed file missing: {relative}")

        if digest(path.read_bytes()) != expected:
            raise ValueError(f"Installed file modified: {relative}")


def deploy(project, apply=False):
    if WINDOWS:
        raise ValueError("The auxiliary deployment bundle is unsupported on native Windows")
    root = project_root(project)
    receipt_path = checked_path(root, RECEIPT)

    content = {
        relative: source.read_bytes()
        for relative, source in COMPONENTS.items()
    }

    receipt = {
        "schema_version": 1,
        "files": {
            relative: digest(data)
            for relative, data in content.items()
        },
    }

    if receipt_path.exists():
        existing = load_receipt(root)
        verify_installed(root, existing)

        if existing != receipt:
            raise ValueError("Existing installation differs")

        return {
            "status": "ALREADY_INSTALLED",
            "files": sorted(COMPONENTS),
        }

    for relative in COMPONENTS:
        target = checked_path(root, relative)

        if target.exists():
            raise ValueError(f"Existing file conflict: {relative}")

    if not apply:
        return {
            "status": "DRY_RUN",
            "operation": "deploy",
            "files": sorted(COMPONENTS),
        }

    created = []

    try:
        for relative, data in content.items():
            target = checked_path(root, relative)
            target.parent.mkdir(parents=True, exist_ok=True)
            target = checked_path(root, relative)

            with target.open("xb") as stream:
                created.append(target)
                stream.write(data)

        with receipt_path.open("x", encoding="utf-8") as stream:
            created.append(receipt_path)
            json.dump(receipt, stream, indent=2, sort_keys=True)
            stream.write("\n")

        verify_installed(root, load_receipt(root))

    except Exception:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise

    return {
        "status": "INSTALLED",
        "files": sorted(COMPONENTS),
    }


def rollback(project, apply=False):
    if WINDOWS:
        raise ValueError("The auxiliary deployment bundle is unsupported on native Windows")
    root = project_root(project)
    receipt_path = checked_path(root, RECEIPT)

    if not receipt_path.exists():
        return {
            "status": "NOT_INSTALLED",
            "files": [],
        }

    receipt = load_receipt(root)
    verify_installed(root, receipt)

    if not apply:
        return {
            "status": "DRY_RUN",
            "operation": "rollback",
            "files": sorted(COMPONENTS),
        }

    for relative in receipt["files"]:
        checked_path(root, relative).unlink()

    receipt_path.unlink()

    return {
        "status": "ROLLED_BACK",
        "files": sorted(COMPONENTS),
    }


def publish_new(fd, source, destination):
    # Python's rename/replace can overwrite an existing destination.
    if WINDOWS:
        from core.windows_fs import replace_file as windows_replace

        windows_replace(fd, source, destination, exclusive=True)
        return
    if sys.platform == "darwin":
        symbol, flags = "renameatx_np", 0x4  # RENAME_EXCL
    elif sys.platform == "linux":
        symbol, flags = "renameat2", 1  # RENAME_NOREPLACE
    else:
        raise OSError(errno.ENOTSUP, "Exclusive rename is unavailable")
    rename = getattr(ctypes.CDLL(None, use_errno=True), symbol, None)
    if rename is None:
        raise OSError(errno.ENOTSUP, "Exclusive rename is unavailable")
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(fd, os.fsencode(source), fd, os.fsencode(destination), flags) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), destination)


def install_work(project, *, replace=False):
    root = git_root(project)
    destination = root / ".agents/skills/aiauto-work"
    skill = (ROOT / "core/skills/aiauto-work/SKILL.md").read_bytes()
    if WINDOWS:
        skill = skill.replace(b"`python3 -m aiauto`", b"`py -3 -m aiauto`")
    desired = {
        "SKILL.md": skill,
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
            handle = create_file(fd, temporary, 0o644)
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(content)
                item.verify()
                if name in existing:
                    with item.open() as stream:
                        if stream.read() != existing[name]:
                            raise ValueError("Work skill changed during installation")
                    replace_file(fd, temporary, name)
                else:
                    publish_new(fd, temporary, name)
            finally:
                with suppress(FileNotFoundError):
                    remove_file(fd, temporary)
    return {"status": "REPLACED" if differs else "INSTALLED"}
