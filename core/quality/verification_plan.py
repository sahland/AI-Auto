"""Read-only change impact and evidence diagnostics. The Quality Gate never consumes this plan."""

import hashlib
import io
import os
from contextlib import suppress
import re
import stat
from pathlib import Path

from core.context.memory import open_source, relative, stamp
from core.quality.artifacts import artifact
from core.quality.fingerprint import git, supported_index
from core.quality.receipt import read_json_object, read_receipt


MAX_CHANGES = 100
WIDE_NAMES = {"makefile", "dockerfile", "gradlew", "build.gradle", "build.gradle.kts", "settings.gradle",
              "settings.gradle.kts", "gradle.properties", "pom.xml", "package.json", "package-lock.json",
              "pnpm-lock.yaml", "yarn.lock", "cargo.lock", "pyproject.toml", "uv.lock", "go.mod", "go.sum",
              "global.json", "nuget.config", "tsconfig.json", ".gitignore", ".gitattributes", "agents.md"}
WIDE_DIRS = {".github", ".gitlab", "build-logic", "gradle", "fixtures", "test-infrastructure",
             "generated", "dist", "build", "node_modules"}


def mapping(path, current, contract):
    if path is None:
        return {}, None
    with artifact(path, current.root_identity) as location, location.open() as stream:
        before = stamp(location.verify(stream))
        raw = stream.read(32769)
        if len(raw) > 32768 or stamp(location.verify(stream)) != before:
            raise ValueError("Impact map exceeds 32 KiB or changed during reading")
    data = read_json_object(io.BytesIO(raw))
    components = data.get("components")
    if (data.keys() != {"schema_version", "components"} or type(data["schema_version"]) is not int
            or data["schema_version"] != 1 or not isinstance(components, dict) or len(components) > 64):
        raise ValueError("Expected a bounded version 1 impact map")
    for name, item in components.items():
        if (not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name)
                or not isinstance(item, dict) or item.keys() != {"paths", "depends_on", "diagnostics"}
                or any(not isinstance(values, list) or len(values) > 64
                       or not all(isinstance(s, str) for s in values) or len(values) != len(set(values))
                       for values in item.values())
                or not item["paths"] or not set(item["depends_on"]) <= components.keys()
                or not set(item["diagnostics"]) <= contract.checks.keys()):
            raise ValueError("Impact map has invalid paths, components, or unapproved diagnostic IDs")
        for value in item["paths"]:
            relative(value)
    return components, hashlib.sha256(raw).hexdigest()


def inventories(current, base):
    root = current.root
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", base):
        raise ValueError("--base requires a full lowercase Git commit ID")
    if git(root, "--no-replace-objects", "rev-parse", "--verify", base + "^{commit}").decode().strip() != base:
        raise ValueError("--base must identify a commit")
    algorithm = git(root, "rev-parse", "--show-object-format").decode().strip()
    if algorithm not in ("sha1", "sha256"):
        raise ValueError("Unsupported Git object format for planning")
    tree = {}
    for entry in git(root, "--no-replace-objects", "ls-tree", "-r", "-z", base).split(b"\0"):
        if entry:
            meta, name = entry.split(b"\t", 1)
            mode, _, oid = meta.decode().split()
            tree[name.decode()] = mode, oid
    index = {}
    for entry in supported_index(root).split(b"\0"):
        if entry:
            meta, name = entry.split(b"\t", 1)
            mode, oid, _ = meta.decode().split()
            index[name.decode()] = mode, oid
    names = git(root, "ls-files", "--others", "--exclude-standard", "-z")
    workspace = {}
    project = {"project": str(root), "root_identity": list(current.root_identity)}
    for name in sorted(set(index) | {path.decode() for path in names.split(b"\0") if path}):
        with suppress(FileNotFoundError), open_source(project, name, missing_ok=True) as stream:
            if stream is None:
                continue
            metadata = os.fstat(stream.fileno())
            digest = hashlib.new(algorithm)
            digest.update(f"blob {metadata.st_size}\0".encode())
            while chunk := stream.read(65536):
                digest.update(chunk)
            mode = "100755" if metadata.st_mode & stat.S_IXUSR else "100644"
            workspace[name] = mode, digest.hexdigest()
    return tree, index, workspace


def differences(before, after):
    removed = before.keys() - after.keys()
    added = after.keys() - before.keys()
    old_values, new_values = {}, {}
    for name in removed:
        old_values.setdefault(before[name], []).append(name)
    for name in added:
        new_values.setdefault(after[name], []).append(name)
    for value in old_values.keys() & new_values.keys():
        if len(old_values[value]) == len(new_values[value]) == 1 and value[0] in ("100644", "100755"):
            old, new = old_values[value][0], new_values[value][0]
            removed.remove(old)
            added.remove(new)
            yield "renamed_exact", new, old
    for name in removed:
        yield "deleted", name, None
    for name in added:
        yield "added", name, None
    for name in before.keys() & after.keys():
        if before[name] != after[name]:
            yield "modified", name, None


def impact(current, contract, base, map_path):
    components, map_digest = mapping(map_path, current, contract)
    tree, index, workspace = inventories(current, base)
    by_change = {}
    for layer, end in (("index", index), ("workspace", workspace)):
        for change in differences(tree, end):
            by_change.setdefault(change, []).append(layer)
    affected, unmapped, wide = set(), 0, 0
    visible = []
    for (status, path, old), layers in sorted(by_change.items()):
        paths = (path,) if old is None else (old, path)
        owners = set()
        unknown = False
        for name in paths:
            candidate = Path(name)
            matches = {component for component, config in components.items()
                       if any(candidate.is_relative_to(Path(prefix)) for prefix in config["paths"])}
            owners.update(matches)
            unknown |= not matches
        wider = any(Path(name).name.casefold() in WIDE_NAMES or
                    any(part.casefold() in WIDE_DIRS for part in Path(name).parts[:-1]) for name in paths)
        affected.update(owners)
        unmapped += unknown
        wide += wider
        if len(visible) < MAX_CHANGES:
            row = {"status": status, "path": path, "layers": layers}
            if old is not None:
                row["old_path"] = old
            visible.append(row)
    while True:
        dependents = {name for name, entry in components.items() if affected.intersection(entry["depends_on"])}
        if dependents <= affected:
            break
        affected.update(dependents)
    suggestions = {check for name in affected for check in components[name]["diagnostics"]}
    return {"base": base, "head": current.head, "map_sha256": map_digest,
            "changes": visible, "omitted_changes": len(by_change) - len(visible),
            "unmapped_change_count": unmapped, "potentially_wide_change_count": wide,
            "affected_components": sorted(affected),
            "diagnostic_suggestions": [check for check in contract.checks if check in suggestions],
            "dependency_closure_proven": False,
            "unobserved_inputs": ["ignored_and_generated_inputs", "runtime_environment_and_services",
                                  "toolchain_and_external_dependencies", "dynamic_dependencies", "full_file_permission_changes"]}


def evidence(state, current, contract, checks):
    latest = {entry["check_id"]: entry for entry in state["attempts"]}
    rows = []
    for check, status in checks.items():
        row = {"check_id": check, "current": status}
        entry = latest.get(check)
        if entry is not None:
            row["attempt_id"] = entry["attempt_id"]
            row["timeout_seconds"] = entry.get("timeout_seconds")
            row["recorded_result"] = entry.get("result", {}).get("status")
            try:
                receipt = read_receipt(entry["receipt"], current.root_identity)
            except (OSError, ValueError, TypeError, RuntimeError):
                pass
            else:
                if (receipt.attempt_id == entry["attempt_id"] and receipt.project == contract.project
                        and receipt.check_id == check and receipt.contract_digest == contract.digest
                        and tuple(receipt.argv) == contract.checks[check]
                        and receipt.timeout_seconds == entry.get("timeout_seconds")):
                    row["receipt_recorded_result"] = receipt.status
                    if row["recorded_result"] is None:
                        row["recorded_result"] = receipt.status
        rows.append(row)
    return rows
