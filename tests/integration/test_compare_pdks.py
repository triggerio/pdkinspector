# SPDX-License-Identifier: GPL-3.0-or-later
"""Model comparison (FR-CMP-02) and reports on real PDK devices; needs ``.pdk/``."""

from __future__ import annotations

import numpy as np
import pytest

from pdkinspector.core.compare import (
    Comparison,
    Subject,
    alternative_models,
    difference,
    max_difference,
    run_all,
    single_workspace,
)
from pdkinspector.core.export.report import check_self_contained, device_report
from pdkinspector.core.testbench import get_bench
from tools.refsim.bench_cases import CASE_BY_NAME, PDK_DIR, build_session

pytestmark = pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present")


def test_psp_quasi_static_vs_non_quasi_static() -> None:
    case = CASE_BY_NAME["ihp_nmos_mag"]
    session = build_session(case)
    dut = session.instantiate(case.device, case.params)
    (nqs,) = alternative_models(dut)
    assert nqs.osdi_map == {"psp103": "psp103_nqs"}
    ws, sel = single_workspace(session, case.device, case.params)
    runs = run_all(ws, sel, Comparison([Subject(), nqs]), "mos.mag", case.settings)
    assert [r.label for r in runs] == ["as simulated", "PSP103 non-quasi-static"]
    res = [r.result for r in runs if r.result is not None]
    assert max(max_difference(res[0], res[1]).values()) > 1.0  # percent at high frequency ...
    # ... but the DC transconductance is the same (Re Y21 well below the NQS corner)
    g_qs = next(c for c in res[0].curves if c.label == "Re Y21")
    g_nqs = next(c for c in res[1].curves if c.label == "Re Y21")
    low = g_qs.x < 1e8
    assert np.allclose(g_nqs.y[low], g_qs.y[low], rtol=1e-3)
    d = difference(res[1], res[0], labels=("NQS", "QS"))
    assert d.curves and d.provenance["difference"] == ["NQS", "QS"]


def test_vbic_four_and_five_terminal_models_agree_without_thermal_drive() -> None:
    case = CASE_BY_NAME["ihp_npn_mag"]
    session = build_session(case)
    dut = session.instantiate(case.device, case.params)
    (four,) = alternative_models(dut)
    assert four.osdi_map == {"vbic_1p3_5t": "vbic_1p3_4t"}
    ws, sel = single_workspace(session, case.device, case.params)
    runs = run_all(ws, sel, Comparison([Subject(), four]), "bjt.mag", case.settings)
    res = [r.result for r in runs if r.result is not None]
    assert (
        max(max_difference(res[0], res[1]).values()) < 1e-3
    )  # percent: the thermal node is open in both


def test_report_of_a_pdk_device() -> None:
    case = CASE_BY_NAME["ihp_nmos_id_vgs"]
    dut = build_session(case).instantiate(case.device, case.params)
    html = device_report(dut, ["mos.op", "mos.id_vgs"])
    assert check_self_contained(html) == []
    assert "psp103" in html and html.count("<svg") >= 2
    assert get_bench("mos.op").title in html


def test_real_pdk_against_itself_is_empty() -> None:
    """VER-PDKV-06: a full PDK copy against itself, model level with effects: no difference."""
    import time

    from pdkinspector.core.versions import IDENTICAL, compare_versions
    from pdkinspector.core.workspace import load_folder

    from ..conftest import OSDI_DIR

    root = PDK_DIR / "ihp-sg13g2"
    a, b = load_folder(root, OSDI_DIR), load_folder(root, OSDI_DIR)
    t0 = time.perf_counter()
    diff = compare_versions(a, b, level="electrical")
    seconds = time.perf_counter() - t0
    print(f"VER-PDKV-06: ihp-sg13g2 against itself, {len(diff.devices)} devices, {seconds:.2f} s")
    assert diff.is_empty and not diff.files
    assert sum(d.status == IDENTICAL for d in diff.devices) >= 30
    assert all(not d.benches for d in diff.devices)  # nothing simulated


def test_two_related_ihp_pdks() -> None:
    """Real-data check of the pairing: sg13g2 against sg13cmos5l (the PNP library moved from
    cornerHBT.lib to cornerPNP.lib and is still paired; the MOM capacitors changed)."""
    from pdkinspector.core.versions import CHANGED, IDENTICAL, REMOVED, compare_versions
    from pdkinspector.core.workspace import load_folder as load

    from ..conftest import OSDI_DIR

    a = load(PDK_DIR / "ihp-sg13g2", OSDI_DIR)
    b = load(PDK_DIR / "ihp-sg13cmos5l", OSDI_DIR)
    diff = compare_versions(a, b, level="model", effects=False)
    keys = {(lib.key_a, lib.key_b) for lib in diff.libraries}
    hbt = "libs.tech/ngspice/models/cornerHBT.lib"
    assert (hbt, "libs.tech/ngspice/models/cornerPNP.lib") in keys
    status = {d.name: d.status for d in diff.devices}
    assert status["pnpmpa"] == IDENTICAL and status["npn13g2"] == REMOVED
    assert status["cap_cmomi"] == CHANGED


def test_devices_of_three_open_pdks() -> None:
    """VER-CMP-06: sky130, IHP SG13G2 and gf180 open side by side: counterparts by class,
    polarity and supply, the same physical W/L in each library's units, corner mapping."""
    from pdkinspector.core.compare import Comparison, Link, Selection, run_all
    from pdkinspector.core.workspace import Workspace, find_counterpart, load_folder

    from ..conftest import OSDI_DIR

    ws = Workspace()
    for name in ("sky130A", "ihp-sg13g2", "gf180mcuD"):
        ws.add(load_folder(PDK_DIR / name, OSDI_DIR))
    assert ws.version_of == {}
    sky = ws.folders["sky130A"]
    key = sky.libraries_with("sky130_fd_pr__nfet_01v8")[0]
    for dev, ihp, gf in (
        ("sky130_fd_pr__nfet_01v8", "sg13_lv_nmos", "nfet_03v3"),
        ("sky130_fd_pr__pfet_01v8", "sg13_lv_pmos", "pfet_03v3"),
    ):
        assert find_counterpart(ws, "sky130A", key, dev, "ihp-sg13g2")[0][1] == ihp  # type: ignore[index]
        assert find_counterpart(ws, "sky130A", key, dev, "gf180mcuD")[0][1] == gf  # type: ignore[index]
        # and back: sky130's plain devices are internal helpers, still the best counterparts
        kb = ws.folders["ihp-sg13g2"].libraries_with(ihp)[0]
        assert find_counterpart(ws, "ihp-sg13g2", kb, ihp, "sky130A")[0][1] == dev  # type: ignore[index]
    sel = Selection("sky130A", key, "sky130_fd_pr__nfet_01v8", "tt", {"w": 1.0, "l": 0.15})
    cmp = Comparison(
        [Subject(), Subject(folder="ihp-sg13g2"), Subject(folder="gf180mcuD")],
        link=Link(normalise=True),
        delta="relative",
    )
    settings = {"vgs": {"start": 0.0, "stop": 1.2, "points": 13}, "vds": [0.05, 1.2]}
    runs = run_all(ws, sel, cmp, "mos.id_vgs", settings)
    assert [(r.device, r.corner) for r in runs] == [
        ("sky130_fd_pr__nfet_01v8", "tt"),
        ("sg13_lv_nmos", "mos_tt"),
        ("nfet_03v3", "typical"),
    ]
    assert runs[0].dut is not None and runs[0].dut.params == {"w": 1.0, "l": 0.15}  # um
    assert runs[1].dut is not None
    assert runs[1].dut.params == {"w": pytest.approx(1e-6), "l": pytest.approx(0.15e-6)}  # m
    assert runs[2].dut is not None and runs[2].dut.params["l"] == pytest.approx(0.28e-6)
    assert any("outside its range" in n for n in runs[2].notes)  # gf180: L >= 0.28 um
    for r in runs:
        assert r.result is not None, r.error
        ids = next(c for c in r.result.curves if c.label.startswith("Id"))
        assert ids.y_unit == "A/µm" and 1e-6 < ids.y[-1] < 2e-3  # sane on-current per um
