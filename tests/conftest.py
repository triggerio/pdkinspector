# SPDX-License-Identifier: GPL-3.0-or-later
from __future__ import annotations

from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
OSDI_DIR = REPO / "models" / "osdi" / "win_x64"
GOLDEN = REPO / "tests" / "golden"


@pytest.fixture(scope="session")
def osdi_dir() -> Path:
    return OSDI_DIR


def osdi_path(name: str) -> Path:
    return OSDI_DIR / f"{name}.osdi"
