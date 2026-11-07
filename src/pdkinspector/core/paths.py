# SPDX-License-Identifier: GPL-3.0-or-later
"""Locations of bundled resources (compiled OSDI models, reference data)."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def project_root() -> Path:
    """The repository root in a development checkout, the install folder in a frozen build."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).resolve().parents[3]


def default_osdi_dir() -> Path:
    """Folder with the compiled ``*.osdi`` files (override with ``PDKINSPECTOR_OSDI``)."""
    env = os.environ.get("PDKINSPECTOR_OSDI")
    return Path(env) if env else project_root() / "models" / "osdi" / "win_x64"


def default_reference_dir() -> Path:
    """Folder with stored reference-simulator data for the overlay (development aid)."""
    env = os.environ.get("PDKINSPECTOR_REFERENCE")
    return Path(env) if env else project_root() / "tests" / "golden" / "bench"
