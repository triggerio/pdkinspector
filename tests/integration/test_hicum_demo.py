# SPDX-License-Identifier: GPL-3.0-or-later
"""The HICUM demonstration library (examples/hicum_demo): scanning, corners, scaling, benches and
the comparison of a device with another one (HICUM/L2 vs. its L0 counterpart, FR-CMP-02)."""

from __future__ import annotations

import pytest

from pdkinspector.core.compare import device_variants, max_difference, run_variants
from pdkinspector.core.scan.layouts import detect_entries
from pdkinspector.core.scan.scanner import scan_folder
from pdkinspector.core.session import Session
from pdkinspector.core.testbench import get_bench

from ..conftest import OSDI_DIR, REPO

DEMO = REPO / "examples" / "hicum_demo"


@pytest.fixture(scope="module")
def session() -> Session:
    (entry,) = [e for e in detect_entries(scan_folder(DEMO)) if e.kind == "corner-library"]
    return Session(entry, osdi_dir=OSDI_DIR)


def test_library_lists_three_bjts_and_three_corners(session: Session) -> None:
    devices = {d.name: d for d in session.catalog.listed()}
    assert set(devices) == {"npn_hicum", "npn_hicum_5t", "npn_hicum_l0"}
    assert {d.device_class for d in devices.values()} == {"bjt"}
    assert session.corner == "hbt_typ"
    assert set(session.entry.corners) == {"hbt_typ", "hbt_bcs", "hbt_wcs"}


def test_devices_build_without_diagnostics(session: Session) -> None:
    for name in ("npn_hicum", "npn_hicum_5t", "npn_hicum_l0"):
        dut = session.instantiate(name, {})
        assert not [d for d in dut.diagnostics if d.severity in ("error", "warning")], name


def test_emitter_count_scales_the_current(session: Session) -> None:
    bench = get_bench("bjt.op")
    settings = {"vbe": 0.75, "vce": 1.5}
    one = bench.run(session.instantiate("npn_hicum", {"selft": 0.0}), settings)
    four = bench.run(session.instantiate("npn_hicum", {"selft": 0.0, "nx": 4.0}), settings)
    ratio = four.scalars["Ic"].value / one.scalars["Ic"].value
    assert 3.6 < ratio < 4.0  # area x 4, slightly less because of the series resistances


def test_corners_order_the_current(session: Session) -> None:
    bench = get_bench("bjt.op")
    ic = {
        c: bench.run(session.with_corner(c).instantiate("npn_hicum", {"selft": 0.0}), {"vbe": 0.7})
        .scalars["Ic"]
        .value
        for c in ("hbt_wcs", "hbt_typ", "hbt_bcs")
    }
    assert ic["hbt_wcs"] < ic["hbt_typ"] < ic["hbt_bcs"]


def test_l2_and_its_l0_counterpart_compare_as_other_devices(session: Session) -> None:
    variants = device_variants([session], "bjt", exclude=(session, "npn_hicum"))
    assert [v.label for v in variants] == ["npn_hicum_5t", "npn_hicum_l0"]
    l0 = variants[1]
    settings = {"vbe": {"start": 0.55, "stop": 0.70, "points": 7}, "vce": 1.5}
    a, b = run_variants(
        session,
        "npn_hicum",
        "bjt.beta",
        [l0.__class__("npn_hicum"), l0],
        base_params={"selft": 0.0, "nx": 2.0},  # both devices have Nx and selft
        settings=settings,
    )
    assert a.provenance["variant"] == "npn_hicum" and b.provenance["variant"] == "npn_hicum_l0"
    # a rough counterpart: within 25 % at low current (not an extraction)
    assert max_difference(a, b)["Ic"] < 25.0
    assert (
        b.curve("Ic").y[-1]
        > 1.8
        * run_variants(
            session, "npn_hicum_l0", "bjt.beta", [l0], base_params={"selft": 0.0}, settings=settings
        )[0]
        .curve("Ic")
        .y[-1]
    )  # Nx = 2 reached the other device
