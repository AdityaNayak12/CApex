"""PyInstaller entry for TallyConnector.exe (windowed): the GUI, or --selftest."""

import sys

from tally_connector.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
