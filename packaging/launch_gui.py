# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point of the frozen GUI (pdkinspector-gui.exe)."""

import sys

from pdkinspector.app.main import main

if __name__ == "__main__":
    sys.exit(main())
