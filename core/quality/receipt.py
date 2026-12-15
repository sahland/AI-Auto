"""Versioned local evidence handoff (C-QLT-002 through C-QLT-005)."""

import hashlib
import json
import math
import os
import re

from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from core.platform_support import file_stat
from core.quality.artifacts import artifact, identity
from core.quality.fingerprint import FINGERPRINT_VERSION, WorkspaceSnapshot
from core.quality.gate import Evidence, nonempty, valid_state


LIMITATIONS = (
    "Fingerprints cover Git HEAD, the index, tracked files and non-ignored untracked files.",
    "Snapshots do not observe transient changes or reproduce the execution environment.",
    "Receipts are developer-controlled local records without authentication.",
)
SCHEMA_VERSION = 2
DEFAULT_TIMEOUT = 120
TIMEOUT_PREFIX = "timeout."
WORKSPACE_PREFIX = "workspace."
ATTEMPT_ID = re.compile(r"(?:(?:timeout|workspace)\.)?([0-9a-f]{32})\.[0-9a-f]{64}")


def valid_timeout(value):
    if type(value) not in (int, float):
        return False
    try:
        seconds = float(value)
    except OverflowError:
        return False
    return 0 < seconds < math.inf and seconds == value


def parse_timeout(value):
    try:
        timeout = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Expected a positive finite timeout in seconds") from None
    if isinstance(value, bool) or not valid_timeout(timeout) or (
        type(value) is int and timeout != value
    ):
        raise ValueError("Expected a positive finite timeout in seconds")
    return timeout


def timeout_bound(attempt_id):
    return isinstance(attempt_id, str) and attempt_id.startswith((TIMEOUT_PREFIX, WORKSPACE_PREFIX))


def workspace_bound(attempt_id):
    return isinstance(attempt_id, str) and attempt_id.startswith(WORKSPACE_PREFIX)


@dataclass(frozen=True)
class Receipt:
    schema_version: int
    check_id: str
    project: str
    head: str
    argv: tuple[str, ...]
    status: str
    exit_code: int | None
    before_state: str
    after_state: str | None
    log: str
    log_sha256: str
    started_at: str
    duration_seconds: float
    limitations: tuple[str, ...]


    fingerprint_version: int
    log_identity: tuple[int, int, int]
    contract_digest: str | None = None
    attempt_id: str | None = None
    timeout_seconds: float | None = None


def attempt_identity(nonce, current, contract, check_id, timeout_seconds=None, registration_state=None):
    if not isinstance(nonce, str) or not re.fullmatch(r"[0-9a-f]{32}", nonce):
        raise ValueError("Invalid attempt nonce")
    binding = (nonce, str(current.root), current.root_identity,
               contract.task_id, contract.digest, check_id)
    if timeout_seconds is not None:
        if not valid_timeout(timeout_seconds):
            raise ValueError("Invalid verification timeout")
        binding += (float(timeout_seconds),)
    if registration_state is not None:
        if timeout_seconds is None or not valid_state(registration_state):
            raise ValueError("Invalid registered workspace state")
        binding += (registration_state,)
    digest = hashlib.sha256(json.dumps(binding, separators=(",", ":")).encode("ascii"))
    prefix = TIMEOUT_PREFIX if timeout_seconds is not None else ""
    if registration_state is not None:
        prefix = WORKSPACE_PREFIX
    return f"{prefix}{nonce}.{digest.hexdigest()}"


def matches_attempt(value, current, contract, check_id, timeout_seconds=None, registration_state=None):
    if not isinstance(value, str) or timeout_bound(value) != (timeout_seconds is not None):
        return False
    if workspace_bound(value) != (registration_state is not None):
        return False
    if registration_state is not None and not valid_state(registration_state):
        return False
    match = ATTEMPT_ID.fullmatch(value)
    if not match or (timeout_seconds is not None and not valid_timeout(timeout_seconds)):
        return False
    return value == attempt_identity(match[1], current, contract, check_id, timeout_seconds, registration_state)


def write_receipt(destination, receipt):
    data = asdict(receipt)
    for optional in ("attempt_id", "timeout_seconds"):
        if data[optional] is None:
            del data[optional]
    with destination.open(create=True) as stream:
        stream.write(json.dumps(data, separators=(",", ":")).encode("ascii"))
        stream.write(b"\n")
        stream.flush()


def log_digest(stream):
    before = file_stat(stream.fileno())
    stream.seek(0)
    digest = hashlib.file_digest(stream, "sha256").hexdigest()
    after = file_stat(stream.fileno())
    if (before.st_size, before.st_mtime_ns, before.st_ctime_ns) != (
        after.st_size, after.st_mtime_ns, after.st_ctime_ns
    ):
        raise ValueError("Evidence log changed while reading")
    return digest


def read_json_object(stream):
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    data = json.load(stream, object_pairs_hook=unique_pairs)
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    return data


def read_object(path, excluded=None):
    with artifact(path, excluded) as location, location.open() as stream:
        return read_json_object(stream)


def absolute_path(value):
    return nonempty(value) and "\0" not in value and Path(value).is_absolute()


def valid_timestamp(value):
    if not isinstance(value, str):
        return False
    try:
        return datetime.fromisoformat(value).tzinfo is not None
    except ValueError:
        return False


def valid_exit(receipt):
    code = receipt.exit_code
    if receipt.status == "PASS":
        return type(code) is int and code == 0
    if receipt.status == "FAIL":
        return type(code) is int and code != 0
    if receipt.status == "TIMEOUT":
        return code is None
    return receipt.status == "INCOMPLETE" and (code is None or type(code) is int)


class UnsupportedReceipt(ValueError):
    pass


def valid_argv(argv):
    return (
        isinstance(argv, (tuple, list)) and bool(argv)
        and all(isinstance(arg, str) and arg and "\0" not in arg for arg in argv)
    )


def read_receipt(path, excluded):
    data = read_object(path, excluded)
    version = data.get("schema_version")
    if type(version) is not int:
        raise ValueError("malformed_receipt")
    if version != SCHEMA_VERSION:
        raise UnsupportedReceipt("unsupported_schema")
    fingerprint_version = data.get("fingerprint_version")
    if type(fingerprint_version) is not int or fingerprint_version != FINGERPRINT_VERSION:
        raise UnsupportedReceipt("unsupported_fingerprint")
    item = Receipt(**data)
    if not (
        nonempty(item.check_id)
        and absolute_path(item.project)
        and isinstance(item.head, str)
        and re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", item.head)
        and isinstance(item.argv, list)
        and valid_argv(item.argv)
        and valid_exit(item)
        and valid_state(item.before_state)
        and (item.after_state is None or valid_state(item.after_state))
        and absolute_path(item.log)
        and valid_state(item.log_sha256)
        and isinstance(item.log_identity, list)
        and len(item.log_identity) == 3
        and all(type(value) is int and value >= 0 for value in item.log_identity)
        and (item.contract_digest is None or valid_state(item.contract_digest))
        and (item.attempt_id is None or (
            valid_state(item.contract_digest)
            and isinstance(item.attempt_id, str)
            and ATTEMPT_ID.fullmatch(item.attempt_id)
        ))
        and (("timeout_seconds" in data) == timeout_bound(item.attempt_id))
        and ("timeout_seconds" not in data or valid_timeout(item.timeout_seconds))
        and valid_timestamp(item.started_at)
        and type(item.duration_seconds) in (int, float)
        and 0 <= item.duration_seconds < math.inf
        and isinstance(item.limitations, list)
        and item.limitations
        and all(nonempty(value) for value in item.limitations)
    ):
        raise ValueError("malformed_receipt")
    return item


def validate_receipt(path, current: WorkspaceSnapshot, contract=None, *, attempt=None):
    """Read evidence without executing commands. Return passing or negative gate evidence."""
    try:
        item = read_receipt(path, current.root_identity)
    except UnsupportedReceipt as error:
        return None, str(error)
    except FileNotFoundError:
        # Not yet published (or removed). Distinct from unreadable or invalid content.
        return None, "missing_receipt"
    except (ValueError, OSError, TypeError, RuntimeError):
        return None, "malformed_receipt"

    if item.project != str(current.root):
        return None, "wrong_project"
    if contract is not None:
        if item.contract_digest != contract.digest:
            return None, "wrong_contract"
        if contract.checks.get(item.check_id) != tuple(item.argv):
            return None, "unapproved_command"
    if attempt is not None:
        check_id, attempt_id = attempt
        if item.check_id != check_id:
            return None, "wrong_check"
        if item.attempt_id is None:
            return None, "unbound_attempt"
        if item.attempt_id != attempt_id:
            return None, "wrong_attempt"
    if item.attempt_id is not None and contract is None:
        return None, "attempt_contract_required"
    if item.attempt_id is not None and contract is not None:
        registered = item.before_state if workspace_bound(item.attempt_id) else None
        if not matches_attempt(item.attempt_id, current, contract, item.check_id, item.timeout_seconds, registered):
            return None, "invalid_attempt_binding"
    if item.after_state is None:
        return None, "state_unavailable"
    if item.before_state != item.after_state:
        return None, "workspace_changed"
    if item.head != current.head or item.after_state != current.state_id:
        return None, "stale_state"

    try:
        with artifact(item.log, current.root_identity) as log, log.open() as stream:
            if identity(log.verify(stream)) != tuple(item.log_identity[:2]):
                return None, "log_replaced"
            digest = log_digest(stream)
            ctime = log.verify(stream).st_ctime_ns
    except (OSError, ValueError, RuntimeError):
        return None, "log_unavailable"
    if digest != item.log_sha256:
        return None, "log_changed"
    if ctime != item.log_identity[2]:
        return None, "log_replaced"

    if item.status == "TIMEOUT":
        return None, "check_timed_out"
    if item.status == "INCOMPLETE":
        return None, "check_incomplete"

    evidence = Evidence(item.check_id, item.status, item.after_state, item.log)
    return evidence, "check_failed" if item.status == "FAIL" else None
