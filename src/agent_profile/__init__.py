import sys
from collections.abc import Sequence

from agent_profile.cli import run


def main(argv: Sequence[str] | None = None) -> int:
    return run(argv)


def entry() -> None:
    sys.exit(main())
