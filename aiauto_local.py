"""Local verification with streaming evidence logs."""

from aiauto_check import main as check_main


def main(*, standalone=False):
    return check_main(streaming=True, standalone=standalone)


if __name__ == "__main__":
    raise SystemExit(main(standalone=True))
