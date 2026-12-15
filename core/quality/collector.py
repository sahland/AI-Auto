"""Collect state-bound evidence from explicit local commands."""

import os
import signal
import subprocess
import time

from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timezone

from core.platform_support import WINDOWS, directory_stat
from core.quality.artifacts import artifact, identity
from core.quality.contract import load_contract
from core.quality.fingerprint import FINGERPRINT_VERSION, workspace_snapshot
from core.quality.gate import Evidence
from core.quality.receipt import (
    SCHEMA_VERSION,
    DEFAULT_TIMEOUT,
    LIMITATIONS,
    Receipt,
    log_digest,
    matches_attempt,
    valid_argv,
    valid_timeout,
    timeout_bound,
    workspace_bound,
    write_receipt,
)


@dataclass(frozen=True)
class CheckResult:
    evidence: Evidence | None
    exit_code: int | None
    elapsed_seconds: float
    log_sha256: str
    reason: str
    status: str


class CheckCancelled(Exception):
    pass


class Cancellation:
    """The first event decides whether collection may publish."""

    _PUBLICATION = object()

    def __init__(self):
        self._events = deque()

    def request(self, signum, _frame=None):
        if not self._events:
            self._events.append(signum)

    @property
    def signum(self):
        if self._events and self._events[0] is not self._PUBLICATION:
            return self._events[0]
        return None

    def check(self):
        signum = self.signum
        if signum is not None:
            raise CheckCancelled(signum)

    def commit(self):
        # Signal handlers and publication compete to append the first event.
        # deque.append is atomic, so a handler cannot interrupt that transition.
        self._events.append(self._PUBLICATION)
        self.check()


def signal_group(pid, signum):
    try:
        os.killpg(pid, signum)
    except ProcessLookupError:
        return False
    return True


def drain_output(log_fd, output_fd, offset):
    if output_fd is None:
        return offset
    chunk = os.pread(log_fd, 65536, offset)
    if not chunk:
        return offset
    try:
        return offset + os.write(output_fd, chunk)
    except BlockingIOError:
        return offset


def execute(argv, root, stream, timeout, output_fd, cancellation):
    if WINDOWS:
        from core.windows_process import execute as execute_windows

        try:
            with open(os.devnull, "rb") as stdin:
                code, status = execute_windows(
                    argv, root, stdin, stream, stream, timeout, cancellation.check,
                )
        except (OSError, ValueError):
            return None, "INCOMPLETE", "Windows verification command could not execute"
        messages = {
            "PASS": "Verification completed", "FAIL": "Verification completed",
            "TIMEOUT": "Verification timed out",
            "INCOMPLETE": "Verification left managed descendants",
        }
        # The complete log is written by the job. Display it after the job closes.
        if output_fd is not None:
            stream.seek(0)
            while chunk := stream.read(65536):
                cancellation.check()
                pending = memoryview(chunk)
                while pending:
                    written = os.write(output_fd, pending)
                    if not written:
                        raise OSError("Verification output could not be displayed")
                    pending = pending[written:]
        return code, status, messages[status]
    cancellation.check()
    deadline = time.monotonic() + timeout
    try:
        process = subprocess.Popen(
            argv, cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, start_new_session=True,
        )
    except OSError:
        return None, "INCOMPLETE", "Verification command could not start"

    offset = 0
    code = None
    pipe_fd = process.stdout.fileno()
    log_fd = stream.fileno()
    try:
        os.set_blocking(pipe_fd, False)
        while True:
            cancellation.check()
            if code is None:
                code = process.poll()
                if code is not None and signal_group(process.pid, signal.SIGKILL):
                    return code, "INCOMPLETE", "Verification left managed descendants"
            if time.monotonic() >= deadline:
                return None, "TIMEOUT", "Verification timed out"

            try:
                chunk = os.read(pipe_fd, 65536)
            except BlockingIOError:
                if code is not None:
                    return code, "INCOMPLETE", "Verification output still has a writer"
                chunk = None

            if chunk:
                stream.write(chunk)
                stream.flush()
            offset = drain_output(log_fd, output_fd, offset)

            if chunk == b"" and code is not None:
                break
            if not chunk:
                time.sleep(0.025)

        while True:
            cancellation.check()
            advanced = drain_output(log_fd, output_fd, offset)
            if advanced == offset:
                break
            offset = advanced

        return code, "PASS" if code == 0 else "FAIL", "Verification completed"
    finally:
        try:
            if process.returncode is None:
                signal_group(process.pid, signal.SIGKILL)
                process.wait()
        finally:
            process.stdout.close()


def collect(
    project, check_id, argv, log_path, timeout=DEFAULT_TIMEOUT, *,
    receipt_path=None, contract_path=None, output_fd=None, cancellation=None,
    attempt_id=None, expected_state=None, verify_custody=None,
):
    if not isinstance(check_id, str) or not check_id.strip():
        raise ValueError("Invalid check identifier")
    if not isinstance(argv, tuple) or not valid_argv(argv):
        raise ValueError("Expected explicit command arguments")
    if not valid_timeout(timeout):
        raise ValueError("Invalid timeout")

    if cancellation is None:
        cancellation = Cancellation()

    before = workspace_snapshot(project)
    if expected_state is not None and before.state_id != expected_state:
        raise ValueError("Workspace differs from the authorized verification state")
    contract = None
    if contract_path is not None:
        contract = load_contract(contract_path, before)
        if receipt_path is None:
            raise ValueError("A contract-bound check requires a receipt")
        if contract.checks.get(check_id) != argv:
            raise ValueError("Check identifier and arguments must match the contract")

    bound_timeout = timeout if timeout_bound(attempt_id) else None
    registered = expected_state if workspace_bound(attempt_id) else None
    if attempt_id is not None and (
        contract is None or not matches_attempt(attempt_id, before, contract, check_id, bound_timeout, registered)
    ):
        raise ValueError("Attempt identity must match the project, contract, check and timeout")

    with ExitStack() as stack:
        log = stack.enter_context(artifact(log_path, before.root_identity))
        log.require_absent()
        receipt = None
        if receipt_path is not None:
            receipt = stack.enter_context(artifact(receipt_path, before.root_identity))
            receipt.require_absent()
            if receipt.path.name == log.path.name and identity(directory_stat(receipt.parent_fd)) == identity(directory_stat(log.parent_fd)):
                raise ValueError("Receipt and log paths must differ")

        stream = stack.enter_context(log.open(create=True))
        if receipt is not None:
            # Also detects case-folded aliases of the newly created log.
            receipt.require_absent()
        timestamp = datetime.now(timezone.utc).isoformat()
        started = time.monotonic()
        if expected_state is not None and workspace_snapshot(before.root) != before:
            raise ValueError("Workspace changed before verification launch")
        if verify_custody is not None:
            verify_custody()
        code, status, reason = execute(
            argv, before.root, stream, timeout, output_fd, cancellation,
        )
        elapsed = time.monotonic() - started
        digest = log_digest(stream)

        limitations = LIMITATIONS
        try:
            after = workspace_snapshot(before.root)
        except (OSError, ValueError, subprocess.SubprocessError):
            after = None
            limitations += ("The post-check workspace could not be fingerprinted.",)

        evidence = None
        if after is None:
            reason = "Workspace state unavailable after verification"
        elif before != after:
            reason = "Workspace changed during verification"
        elif status in ("PASS", "FAIL"):
            evidence = Evidence(check_id, status, after.state_id, str(log.path))

        log_metadata = log.verify(stream)
        log_id = (*identity(log_metadata), log_metadata.st_ctime_ns)
        record = None
        if receipt is not None:
            record = Receipt(
                schema_version=SCHEMA_VERSION,
                check_id=check_id,
                project=str(before.root),
                head=before.head,
                argv=argv,
                status=status,
                exit_code=code,
                before_state=before.state_id,
                after_state=after.state_id if after else None,
                log=str(log.path),
                log_sha256=digest,
                started_at=timestamp,
                duration_seconds=elapsed,
                limitations=limitations,
                fingerprint_version=FINGERPRINT_VERSION,
                log_identity=log_id,
                contract_digest=contract.digest if contract else None,
                attempt_id=attempt_id,
                timeout_seconds=bound_timeout,
            )

        if verify_custody is not None:
            verify_custody()
        cancellation.commit()
        if record is not None:
            write_receipt(receipt, record)

        return CheckResult(evidence, code, elapsed, digest, reason, status)
