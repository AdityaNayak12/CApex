"""Entry point: python -m tally_connector [command]. No arguments opens the window."""

from __future__ import annotations

import sys
from typing import List, Optional

from .cli import main as cli_main


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args != ["--selftest"]:
        return cli_main(args)
    try:
        from .gui import build_app
    except ImportError as exc:  # Python built without Tk
        print("The window needs tkinter ({}). Use the command line instead: python -m tally_connector --help".format(exc))
        return 1
    return build_app(selftest=bool(args))


if __name__ == "__main__":
    sys.exit(main())
