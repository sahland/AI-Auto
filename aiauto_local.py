"""Local verification with streaming evidence logs."""

import argparse
import subprocess
import sys
import time

from pathlib import Path


ROOT = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(
        description="Run an explicitly authorized local check"
    )

    parser.add_argument("--project", required=True)
    parser.add_argument("--check-id", required=True)
    parser.add_argument("--log", required=True)
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("command", nargs=argparse.REMAINDER)

    args = parser.parse_args()
    command = args.command

    if command and command[0] == "--":
        command = command[1:]

    if not command or args.timeout <= 0:
        parser.error("Command and positive timeout required")

    project = Path(args.project).resolve()
    log = Path(args.log).absolute()

    if not project.is_dir():
        parser.error("Project not found")

    if log.exists() or log.is_symlink():
        parser.error("Evidence log already exists")

    print("Check:", args.check_id, flush=True)
    print("Project:", project, flush=True)
    print("Evidence log:", log, flush=True)

    process = subprocess.Popen(
        [
            sys.executable,
            str(ROOT / "aiauto_check.py"),
            "--project", str(project),
            "--check-id", args.check_id,
            "--log", str(log),
            "--timeout", str(args.timeout),
            "--",
            *command,
        ],
        cwd=ROOT,
    )

    offset = 0

    def drain():
        nonlocal offset

        if not log.is_file():
            return

        with log.open("rb") as stream:
            stream.seek(offset)

            while True:
                chunk = stream.read(65536)

                if not chunk:
                    break

                sys.stdout.buffer.write(chunk)
                sys.stdout.buffer.flush()
                offset += len(chunk)

    while process.poll() is None:
        drain()
        time.sleep(0.25)

    drain()

    print("\\nCollector exit code:", process.returncode)
    print("Evidence:", log)

    return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
