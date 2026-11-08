# SPDX-License-Identifier: GPL-3.0-or-later
"""Locations of bundled resources (compiled OSDI models, reference data)."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def project_root() -> Path:
    """The repository root in a development checkout, the install folder in a frozen build."""
    if getattr(sys, "frozen", False):  # PyInstaller: bundled data lives in sys._MEIPASS
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[3]


def default_osdi_dir() -> Path:
    """Folder with the compiled ``*.osdi`` files (override with ``PDKINSPECTOR_OSDI``)."""
    env = os.environ.get("PDKINSPECTOR_OSDI")
    return Path(env) if env else project_root() / "models" / "osdi" / "win_x64"


def default_reference_dir() -> Path:
    """Folder with stored reference-simulator data for the overlay (development aid)."""
    env = os.environ.get("PDKINSPECTOR_REFERENCE")
    return Path(env) if env else project_root() / "tests" / "golden" / "bench"


def validation_report() -> Path | None:
    """The HTML validation report of this version (shipped next to the program), if present."""
    from .. import __version__

    roots = [project_root()]
    if getattr(sys, "frozen", False):
        roots.append(Path(sys.executable).parent)
    for root in roots:
        path = root / "docs" / "validation" / __version__ / "report.html"
        if path.exists():
            return path
    return None
