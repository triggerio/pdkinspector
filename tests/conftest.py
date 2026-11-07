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


FIXTURES = REPO / "tests" / "fixtures"


def synthetic_session(root: Path, devices: str, *, sky130: bool = False):  # type: ignore[no-untyped-def]
    """A ``Session`` on a library written to ``root``: ``.lib tt`` with ``devices`` and, with
    ``sky130``, the committed sky130 nfet/pfet fixture (binned BSIM4, ``.option scale=1u``)."""
    from pdkinspector.core.scan.layouts import detect_entries
    from pdkinspector.core.scan.scanner import scan_folder
    from pdkinspector.core.session import Session

    inc = ""
    if sky130:
        d = FIXTURES / "sky130"
        inc = (
            ".option scale=1.0u\n.param mc_mm_switch=0 mc_pr_switch=0\n"
            f'.include "{(d / "lod.spice").as_posix()}"\n'
        )
        for dev in ("nfet_01v8", "pfet_01v8"):
            inc += f'.include "{(d / f"sky130_fd_pr__{dev}__mismatch.corner.spice").as_posix()}"\n'
            inc += f'.include "{(d / f"sky130_fd_pr__{dev}__tt.pm3.spice").as_posix()}"\n'
    text = f".lib tt\n{inc}{devices}\n.endl tt\n"
    root.mkdir(parents=True, exist_ok=True)
    (root / "synthetic.lib").write_text(text, encoding="utf-8", newline="\n")
    (entry,) = [e for e in detect_entries(scan_folder(root)) if e.kind == "corner-library"]
    return Session(entry, "tt", osdi_dir=OSDI_DIR)
