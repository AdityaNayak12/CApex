"""PyInstaller entry for TallyConnectorCli.exe (console): the command line only.

With no arguments it prints the CLI help; it never opens the window.
"""

import sys

from tally_connector.cli import main

if __name__ == "__main__":
    sys.exit(main())
