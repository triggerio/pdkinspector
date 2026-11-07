# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-CAT-01/02 on the real PDKs and NFR-02 (scan speed).

VER-CAT-01/02: the device list, the class and the terminal roles of every device are frozen in
``tests/golden/catalog/<pdk>.json`` (``tools/catalog_golden.py``); any change must be reviewed and
the golden file regenerated deliberately. Needs the PDK copy in ``.pdk/``.
"""

from __future__ import annotations

import json
import time

import pytest

from pdkinspector.core.scan.layouts import detect_entries
from pdkinspector.core.scan.scanner import ScanLimits, scan_folder
from tools.catalog_golden import PDK_DIR, PDKS, SCAN_DEPTH, snapshot

from ..conftest import GOLDEN

pytestmark = [
    pytest.mark.golden,
    pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present"),
]


@pytest.fixture(scope="module", params=PDKS)
def snap(request: pytest.FixtureRequest) -> tuple[str, dict[str, object]]:
    return request.param, snapshot(request.param)


def test_catalogue_matches_the_frozen_list(snap) -> None:  # type: ignore[no-untyped-def]
    """VER-CAT-01 (device list) and VER-CAT-02 (class, terminal roles)."""
    pdk, current = snap
    frozen = json.loads((GOLDEN / "catalog" / f"{pdk}.json").read_text(encoding="utf-8"))
    cur = json.loads(json.dumps(current))
    assert set(cur["entries"]) == set(frozen["entries"])
    for entry, rec in frozen["entries"].items():
        got = cur["entries"][entry]
        assert got["nominal"] == rec["nominal"] and got["corners"] == rec["corners"]
        assert set(got["devices"]) == set(rec["devices"]), entry
        for name, dev in rec["devices"].items():
            assert got["devices"][name] == dev, (entry, name)


def test_every_device_has_class_and_role_for_every_port(snap) -> None:  # type: ignore[no-untyped-def]
    _, current = snap
    for entry in current["entries"].values():  # type: ignore[attr-defined]
        for name, dev in entry["devices"].items():
            assert dev["class"] in {"mos", "bjt", "resistor", "capacitor", "diode", "other"}
            assert set(dev["roles"]) == set(dev["ports"]), name
            assert all(isinstance(r, str) and r for r in dev["roles"].values())


def test_core_devices_have_the_expected_roles(snap) -> None:  # type: ignore[no-untyped-def]
    """Spot checks that do not depend on the frozen file: well-known devices."""
    pdk, current = snap
    devices = {
        n: d
        for e in current["entries"].values()  # type: ignore[attr-defined]
        for n, d in e["devices"].items()
    }
    expect = {
        "sky130A": {
            "sky130_fd_pr__nfet_01v8": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "sky130_fd_pr__pfet_01v8": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "sky130_fd_pr__npn_05v5_w1p00l1p00": ("bjt", {"c": "c", "b": "b", "e": "e", "s": "s"}),
            "sky130_fd_pr__res_generic_po": ("resistor", {"t1": "p", "t2": "n"}),
        },
        "gf180mcuD": {
            "nfet_03v3": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "pfet_03v3": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "npn_10p00x10p00": ("bjt", {"c": "c", "b": "b", "e": "e", "s": "s"}),
            "nplus_u": ("resistor", {"1": "p", "2": "n", "3": "b"}),
        },
        "ihp-sg13g2": {
            "sg13_lv_nmos": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "sg13_hv_pmos": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "npn13g2": ("bjt", {"c": "c", "b": "b", "e": "e", "bn": "s"}),
            "npn13g2_5t": ("bjt", {"c": "c", "b": "b", "e": "e", "bn": "s", "t": "t"}),
            "rsil": ("resistor", {"1": "p", "2": "n", "bn": "b"}),
            "cap_cmomf": ("capacitor", {"plus": "p", "minus": "n"}),
        },
        "ihp-sg13cmos5l": {
            "sg13_lv_nmos": ("mos", {"d": "d", "g": "g", "s": "s", "b": "b"}),
            "rhigh": ("resistor", {"1": "p", "2": "n", "bn": "b"}),
        },
    }[pdk]
    for name, (cls, roles) in expect.items():
        assert name in devices, name
        assert devices[name]["class"] == cls, name
        assert devices[name]["roles"] == roles, name


@pytest.mark.parametrize("pdk", PDKS)
def test_scan_speed_nfr_02(pdk: str) -> None:
    """NFR-02: scanning the IHP SG13G2 model folder < 5 s (all PDKs checked, entries included)."""
    t0 = time.perf_counter()
    res = scan_folder(PDK_DIR / pdk, ScanLimits(max_depth=SCAN_DEPTH))
    entries = detect_entries(res)
    dt = time.perf_counter() - t0
    assert entries and not res.truncated
    assert dt < 5.0, f"{pdk}: {dt:.2f} s"
    if pdk == "ihp-sg13g2":
        assert dt < 1.0  # in practice a few milliseconds
