# SPDX-License-Identifier: GPL-3.0-or-later
"""GUI entry point: ``pdkinspector-gui [FOLDER]``."""

from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from .window import MainWindow


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv if argv is None else argv)
    app = QApplication(args)
    app.setApplicationName("pdkInspector")
    window = MainWindow()
    window.show()
    if len(args) > 1:
        window.open_folder(args[1])
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
