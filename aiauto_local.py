"""Local verification with streaming evidence logs."""

import sys

from aiauto_check import main as check_main
from core.platform_support import decode_windows_handoff


def main(argv=None, *, standalone=False):
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["--windows-handoff"]:
        try:
            if len(argv) != 2:
                raise ValueError("Expected a single handoff payload")
            argv = decode_windows_handoff(argv[1])
        except (ValueError, RecursionError):
            print("Invalid Windows verification handoff", file=sys.stderr)
            return 2
    return check_main(streaming=True, standalone=standalone, argv=argv)


if __name__ == "__main__":
    raise SystemExit(main(standalone=True))
