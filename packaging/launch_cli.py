# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point of the frozen command-line program (pdkinspector.exe)."""

import sys

from pdkinspector.cli import main

if __name__ == "__main__":
    sys.exit(main())
