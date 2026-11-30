#!/usr/bin/env python3
"""Run the isolated unified task CLI lifecycle with a fake native adapter."""

import subprocess
import sys
from pathlib import Path


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    raise SystemExit(subprocess.call([
        sys.executable, "-B", "-m", "unittest", "discover", "-s", "tests",
        "-p", "test_task.py", "-k", "test_execute_successful_lifecycle", "-v",
    ], cwd=root))
