# SPDX-License-Identifier: GPL-3.0-or-later
"""Model comparison (FR-CMP-02) and reports on real PDK devices; needs ``.pdk/``."""

from __future__ import annotations

import numpy as np
import pytest

from pdkinspector.core.compare import (
    Variant,
    alternative_models,
    difference,
    max_difference,
    run_variants,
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
    res = run_variants(
        session,
        case.device,
        "mos.mag",
        [Variant("quasi-static"), nqs],
        base_params=case.params,
        settings=case.settings,
    )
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
    res = run_variants(
        session,
        case.device,
        "bjt.mag",
        [Variant("5T"), four],
        base_params=case.params,
        settings=case.settings,
    )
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

    from pdkinspector.core.versions import IDENTICAL, compare_versions, load_version

    from ..conftest import OSDI_DIR

    root = PDK_DIR / "ihp-sg13g2"
    a, b = load_version(root, OSDI_DIR), load_version(root, OSDI_DIR)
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
    from pdkinspector.core.versions import load_version as load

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
