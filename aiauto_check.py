"""Deterministic evidence collection CLI."""

import argparse
import os
import signal
import subprocess
import sys
from contextlib import nullcontext

from pathlib import Path

from core.platform_support import HANDLED_SIGNALS, WINDOWS
from core.quality.collector import Cancellation, CheckCancelled, collect
from core.quality.receipt import DEFAULT_TIMEOUT, parse_timeout


def main(*, streaming=False, standalone=False, argv=None):
    parser = argparse.ArgumentParser(
        description="Run a trusted deterministic verification command."
    )
    parser.add_argument("--project", type=Path, required=True, action=SetOnce)
    parser.add_argument("--check-id", required=True, action=SetOnce)
    parser.add_argument("--log", type=Path, required=True, action=SetOnce)
    parser.add_argument("--receipt", type=Path, action=SetOnce)
    parser.add_argument("--contract", type=Path, action=SetOnce)
    parser.add_argument("--attempt-id", action=SetOnce)
    parser.add_argument("--timeout", type=parse_timeout, action=SetOnce)
    if streaming:
        parser.add_argument("--task-id", action=SetOnce)
        parser.add_argument("--task-store", type=Path, action=SetOnce)
        parser.add_argument("--confirm-legacy-state", action=SetOnce)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)

    command = args.command
    if command and command[0] == "--":
        command = command[1:]
    timeout = args.timeout if args.timeout is not None else DEFAULT_TIMEOUT
    if not command:
        parser.error("Command required")

    from adapters.codex.task_execution import host_verification, managed_host_receipt

    task_id = getattr(args, "task_id", None)
    guard = nullcontext((None, None))
    if task_id is not None:
        if not all((task_id, args.task_store, args.contract, args.receipt, args.attempt_id)):
            parser.error("Registered host verification requires task, store, contract, receipt and attempt")
        guard = host_verification(args, tuple(command), timeout, with_custody=True)
    elif (getattr(args, "task_store", None) is not None
          or getattr(args, "confirm_legacy_state", None) is not None
          or (args.attempt_id is not None and managed_host_receipt(args.receipt))):
        parser.error("Managed host verification requires the registered task and store")

    cancellation = Cancellation()
    previous = {signum: signal.signal(signum, cancellation.request)
                for signum in HANDLED_SIGNALS}
    output_fd = None
    try:
        if streaming:
            print("Check:", args.check_id, flush=True)
            print("Project:", args.project, flush=True)
            print("Evidence log:", args.log, flush=True)
            sys.stdout.flush()
            output_fd = sys.stdout.fileno()
            if not WINDOWS:
                blocking = os.get_blocking(output_fd)
                os.set_blocking(output_fd, False)
        try:
            with guard as (expected_state, verify_custody):
                result = collect(
                    args.project, args.check_id, tuple(command), args.log, timeout,
                    receipt_path=args.receipt, contract_path=args.contract,
                    output_fd=output_fd, cancellation=cancellation, attempt_id=args.attempt_id,
                    expected_state=expected_state, verify_custody=verify_custody,
                )
        finally:
            if output_fd is not None and not WINDOWS:
                os.set_blocking(output_fd, blocking)
    except (CheckCancelled, OSError, ValueError, TypeError, RuntimeError,
            subprocess.SubprocessError) as error:
        signum = cancellation.signum
        if signum is not None:
            return 128 + signum
        parser.error(str(error))
    else:
        status = result.evidence.status if result.evidence else "UNKNOWN"
        if not streaming:
            print("Check:", args.check_id)
        print("Status:", status)
        print("Model inference: NONE")
        code = 0 if status == "PASS" else 1
        if streaming:
            print("Collector exit code:", code)
            print("Evidence:", args.log)
        return code
    finally:
        # CLI signal policy applies through process exit. Embedded callers
        # regain their previous handlers when this operation returns.
        if not standalone:
            for signum, handler in previous.items():
                signal.signal(signum, handler)


class SetOnce(argparse.Action):
    """Reject repeated options that describe a single input."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"{option_string} may only be supplied once")
        setattr(namespace, self.dest, self.const if self.nargs == 0 else values)


if __name__ == "__main__":
    raise SystemExit(main(standalone=True))
