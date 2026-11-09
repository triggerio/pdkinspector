# SPDX-License-Identifier: GPL-3.0-or-later
"""Comparison of devices across folders and PDKs (FR-CMP-01…06, decision D-8,
VERIFICATION §3.14: VER-CMP-01…05)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from pdkinspector.cli import main
from pdkinspector.core.catalog.catalog import GeometryLimits, ParamDefault
from pdkinspector.core.compare import (
    MAX_RUNS,
    Comparison,
    Link,
    Selection,
    Subject,
    merge,
    normalise,
    parameter_sweep,
    resolve,
    run_all,
    run_comparison,
    temperature_sweep,
    transfer_geometry,
    unit_size,
)
from pdkinspector.core.export.compare_report import compare_report
from pdkinspector.core.export.report import check_self_contained
from pdkinspector.core.plotstyle import curve_styles
from pdkinspector.core.testbench import get_bench
from pdkinspector.core.workspace import (
    Workspace,
    corner_kind,
    device_polarity,
    find_counterpart,
    load_folder,
    looks_like_version,
    map_corner,
    match_score,
    name_tokens,
)

from ..conftest import OSDI_DIR, synthetic_session
from .test_testbench import NFET, SYNTHETIC

# the same polysilicon resistor in two "PDKs": instance units of um (.option scale) and metres
LIB_UM = """\
.lib tt
.option scale=1.0u
.model rm r rsh=100
.subckt rpoly_01v8 p n l=10 w=1
r1 p n rm l={l} w={w}
.ends
.endl tt
.lib ff
.option scale=1.0u
.model rm r rsh=90
.subckt rpoly_01v8 p n l=10 w=1
r1 p n rm l={l} w={w}
.ends
.endl ff
"""
LIB_M = """\
.lib typ
.model rm r rsh=100
.subckt rpoly_lv p n l=10u w=1u
r1 p n rm l={l} w={w}
.ends
.endl typ
.lib fast
.model rm r rsh=80
.subckt rpoly_lv p n l=10u w=1u
r1 p n rm l={l} w={w}
.ends
.endl fast
"""
QUICK = {"vgs": {"start": 0.0, "stop": 1.8, "points": 10}, "vds": [1.8]}


@pytest.fixture(scope="module")
def two_pdks(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    root = tmp_path_factory.mktemp("pdks")
    ws = Workspace()
    for name, text in (("pdk_um", LIB_UM), ("pdk_m", LIB_M)):
        (root / name).mkdir()
        (root / name / "res.lib").write_text(text, encoding="utf-8", newline="\n")
        ws.add(load_folder(root / name, OSDI_DIR))
    return ws


@pytest.fixture(scope="module")
def twins(tmp_path_factory: pytest.TempPathFactory) -> Workspace:
    """The same library (sky130 nfet fixture and generic devices) in two folders."""
    root = tmp_path_factory.mktemp("twins")
    ws = Workspace()
    for name in ("one", "two"):
        synthetic_session(root / name, SYNTHETIC, sky130=True)
        ws.add(load_folder(root / name, OSDI_DIR))
    return ws


def _sel(ws: Workspace, folder: str, device: str, **params: float) -> Selection:
    f = ws.folders[folder]
    key = f.libraries_with(device)[0]
    return Selection(folder, key, device, f.sessions[key].corner, dict(params))


# --- VER-CMP-01: a device against itself ------------------------------------------------------
@pytest.mark.parametrize("versions", [False, True])
def test_same_device_in_two_folders_differs_by_nothing(twins: Workspace, versions: bool) -> None:
    if versions:
        twins.set_version("two", "one")
    try:
        assert looks_like_version(twins.folders["one"], twins.folders["two"])
        sel = _sel(twins, "one", NFET, w=1.0, l=0.15)
        cmp = Comparison([Subject(), Subject(folder="two")], delta="absolute")
        runs = run_all(twins, sel, cmp, "mos.id_vgs", QUICK)
        assert [r.label for r in runs] == ["one", "two"]
        assert runs[1].dut is not None and runs[1].dut.params == {"w": 1.0, "l": 0.15}
        a, b = (r.result for r in runs)
        assert a is not None and b is not None
        for ca, cb in zip(a.curves, b.curves, strict=True):
            assert np.array_equal(ca.y, cb.y)  # bit-identical
        out = merge(runs, cmp)
        deltas = [c for c in out.curves if c.group.startswith("Δ")]
        assert deltas and all(np.all(c.y == 0.0) for c in deltas)
        assert all(s.value == 0.0 for k, s in out.scalars.items() if k.startswith("Δ"))
    finally:
        twins.set_version("two", None)


# --- VER-CMP-02: geometry and bias links ---------------------------------------------------------
def test_physical_geometry_goes_through_the_scale_of_each_library(two_pdks: Workspace) -> None:
    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    cmp = Comparison([Subject(), Subject(folder="pdk_m")])
    runs = resolve(two_pdks, sel, cmp)
    assert [r.device for r in runs] == ["rpoly_01v8", "rpoly_lv"]
    assert runs[1].corner == "typ" and "rpoly_lv: corner typ for tt" in runs[1].notes
    m = runs[1].dut
    assert m is not None
    assert m.params["l"] == pytest.approx(20e-6, rel=1e-12)
    assert m.params["w"] == pytest.approx(2e-6, rel=1e-12)
    res = run_comparison(two_pdks, sel, cmp, "res.z_vs_f")
    r_um = res.scalars["rpoly_01v8 (pdk_um): R_lowf"].value
    r_m = res.scalars["rpoly_lv (pdk_m): R_lowf"].value
    assert r_um == pytest.approx(1000.0, rel=1e-6) and r_m == pytest.approx(r_um, rel=1e-9)
    assert "linked: the same physical W/L, bias scaled to each device's supply" in res.notes


def test_preset_and_own_geometry_links(two_pdks: Workspace) -> None:
    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    own = Comparison([Subject(), Subject(folder="pdk_m")], link=Link("own"))
    runs = resolve(two_pdks, sel, own)
    assert runs[0].dut is not None and runs[0].dut.params == {"l": 20.0, "w": 2.0}
    assert runs[1].dut is not None and runs[1].dut.params == {}  # the device's defaults
    preset = Comparison([Subject(), Subject(folder="pdk_m")], link=Link("preset:minimum"))
    runs = resolve(two_pdks, sel, preset)
    for r in runs:
        assert r.dut is not None
        session = two_pdks.folders[r.folder].session(r.library, r.corner)
        assert session is not None
        assert r.dut.params == session.geometry_presets(r.device)["minimum"]


def test_transfer_geometry_clamps_to_the_limits_of_the_other_device() -> None:
    def dev(name: str, lo: float) -> SimpleNamespace:
        return SimpleNamespace(
            name=name,
            params={
                "l": ParamDefault("1", 1.0, True),
                "w": ParamDefault("1", 1.0, True),
                "nf": ParamDefault("1", 1.0, True),
            },
            geometry=GeometryLimits(l_min=lo, w_min=lo),
        )

    def sess(scale: float) -> SimpleNamespace:
        return SimpleNamespace(catalog=SimpleNamespace(scale=scale))

    src, dst = dev("a", 0.1e-6), dev("b", 0.28e-6)
    params, notes = transfer_geometry(sess(1e-6), src, {"l": 0.15, "w": 1.0}, sess(1.0), dst)
    assert params == {"l": pytest.approx(0.28e-6), "w": pytest.approx(1e-6)}
    assert notes == ["b: L = 0.15 µm is outside its range, 0.28 µm used"]
    same, notes = transfer_geometry(sess(1.0), src, {"l": 1e-6}, sess(1.0), src)
    assert same == {"l": 1e-6, "w": 1.0} and notes == []  # default w of the source: 1 (m)


def test_bias_link_scaled_or_absolute(two_pdks: Workspace) -> None:
    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    for bias, vdds in (("scaled", [1.8, 1.2]), ("absolute", [1.8, 1.8])):
        cmp = Comparison([Subject(), Subject(folder="pdk_m")], link=Link(bias=bias))
        runs = run_all(two_pdks, sel, cmp, "res.r_vs_v")
        assert [r.result.settings["vdd"] for r in runs if r.result] == vdds, bias


# --- sweeps and styles ---------------------------------------------------------------------------
def test_devices_times_sweep_colour_per_sweep_value_style_per_device(
    two_pdks: Workspace,
) -> None:
    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    cmp = Comparison(
        [Subject(), Subject(folder="pdk_m")], temperature_sweep([0.0, 100.0]), delta="relative"
    )
    runs = run_all(two_pdks, sel, cmp, "res.r_vs_v")
    assert [r.label for r in runs] == [
        "rpoly_01v8 (pdk_um), 0 °C",
        "rpoly_01v8 (pdk_um), 100 °C",
        "rpoly_lv (pdk_m), 0 °C",
        "rpoly_lv (pdk_m), 100 °C",
    ]
    out = merge(runs, cmp)
    plain = [c for c in out.curves if not c.group.startswith("Δ")]
    first = plain[0].base_label
    same = [c for c in plain if c.base_label == first]
    styles = curve_styles(same)
    by_curve = {c.variant: s for c, s in zip(same, styles, strict=True)}
    um0, um100 = by_curve["rpoly_01v8 (pdk_um), 0 °C"], by_curve["rpoly_01v8 (pdk_um), 100 °C"]
    m0 = by_curve["rpoly_lv (pdk_m), 0 °C"]
    assert um0[0] != um100[0] and um0[0] == m0[0]  # colour: the temperature
    assert um0[1] == um100[1] != m0[1]  # line style: the device
    # Δ of each device against the reference device at the same temperature
    deltas = [c for c in out.curves if c.group.startswith("Δ")]
    assert {c.variant for c in deltas} == {"rpoly_lv (pdk_m), 0 °C", "rpoly_lv (pdk_m), 100 °C"}
    too_many = Comparison([Subject(), Subject(folder="pdk_m")], parameter_sweep("w", [1.0] * 7))
    with pytest.raises(ValueError, match=f"at most {MAX_RUNS}"):
        resolve(two_pdks, sel, too_many)


def test_corner_sweep_maps_the_corners_of_the_other_pdk(two_pdks: Workspace) -> None:
    from pdkinspector.core.compare import corner_sweep

    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    cmp = Comparison([Subject(), Subject(folder="pdk_m")], corner_sweep(["tt", "ff"]))
    runs = resolve(two_pdks, sel, cmp)
    assert [(r.device, r.corner) for r in runs] == [
        ("rpoly_01v8", "tt"),
        ("rpoly_01v8", "ff"),
        ("rpoly_lv", "typ"),
        ("rpoly_lv", "fast"),
    ]


# --- VER-CMP-03: unit size ------------------------------------------------------------------------
def test_normalised_mos_current_does_not_depend_on_the_width(twins: Workspace) -> None:
    sel = _sel(twins, "one", NFET, w=1.0, l=0.15)
    cmp = Comparison(sweep=parameter_sweep("w", [1.0, 2.0]), link=Link(normalise=True))
    runs = run_all(twins, sel, cmp, "mos.id_vgs", QUICK)
    a, b = (r.result for r in runs)
    assert a is not None and b is not None
    ia = next(c for c in a.curves if c.label.startswith("Id"))
    ib = next(c for c in b.curves if c.label.startswith("Id"))
    assert ia.y_unit == "A/µm"
    assert ib.y[-1] == pytest.approx(ia.y[-1], rel=0.05)  # per µm: the same current
    assert runs[0].dut is not None and unit_size(runs[0].dut) == (
        pytest.approx(1.0),
        "/µm",
        "per µm of width (W = 1 µm)",
    )
    vth = [k for k in a.scalars if k.startswith("Vth")]
    raw = get_bench("mos.id_vgs").run(runs[0].dut, QUICK)
    assert vth and all(a.scalars[k].value == raw.scalars[k].value for k in vth)  # voltages stay
    gm = run_all(twins, sel, Comparison(link=Link(normalise=True)), "mos.gm_id")[0]
    assert gm.result is not None
    assert gm.result.curve("gm/Id").x_unit == "A"  # Id/(W/L) is normalised by the bench


def test_normalised_resistance_per_square(two_pdks: Workspace) -> None:
    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    (run,) = run_all(two_pdks, sel, Comparison(link=Link(normalise=True)), "res.z_vs_f")
    assert run.result is not None
    assert run.result.scalars["R_lowf"].value == pytest.approx(100.0, rel=1e-6)  # rsh
    assert run.result.scalars["R_lowf"].unit == "ohm/sq"
    assert run.dut is not None
    diode = SimpleNamespace(
        device=SimpleNamespace(name="d", device_class="diode", params={}), params={}, scale=1.0
    )
    assert unit_size(diode) is None  # type: ignore[arg-type]
    assert "not normalised" in normalise(run.result, diode).notes[-1]  # type: ignore[arg-type]


# --- VER-CMP-04: counterparts and corners ------------------------------------------------------
def _dev(name: str, cls: str = "mos", types: tuple[str, ...] = ()) -> SimpleNamespace:
    return SimpleNamespace(name=name, device_class=cls, model_types=list(types))


def test_counterpart_ranking_by_polarity_supply_and_name() -> None:
    assert name_tokens("sky130_fd_pr__nfet_01v8") == {"sky130", "fd", "pr", "nmos", "01v8"}
    assert device_polarity(_dev("sky130_fd_pr__pfet_01v8")) == -1
    assert device_polarity(_dev("sg13_lv_nmos", types=("psp103va",))) == 1
    assert device_polarity(_dev("x", types=("pmos/54",))) == -1
    src = _dev("sky130_fd_pr__nfet_01v8")
    pool = ["sg13_lv_nmos", "sg13_hv_nmos", "sg13_lv_pmos", "nmoscl_2"]
    ranked = sorted(pool, key=lambda n: -match_score(src, _dev(n)))
    assert ranked[0] == "sg13_lv_nmos" and ranked[-1] == "sg13_lv_pmos"


def test_counterpart_of_another_pdk_and_of_a_version(two_pdks: Workspace) -> None:
    key = two_pdks.folders["pdk_um"].libraries_with("rpoly_01v8")[0]
    found, note = find_counterpart(two_pdks, "pdk_um", key, "rpoly_01v8", "pdk_m")
    assert found == ("res.lib", "rpoly_lv") and "matched" in note
    two_pdks.set_version("pdk_m", "pdk_um")  # as versions, only the same name counts
    try:
        found, note = find_counterpart(two_pdks, "pdk_um", key, "rpoly_01v8", "pdk_m")
        assert found is None and note == "pdk_m: rpoly_01v8 is not in this version"
    finally:
        two_pdks.set_version("pdk_m", None)
    two_pdks.matches[("pdk_um", "rpoly_01v8", "pdk_m")] = ("res.lib", "rpoly_lv")
    assert find_counterpart(two_pdks, "pdk_um", key, "rpoly_01v8", "pdk_m") == (
        ("res.lib", "rpoly_lv"),
        "",
    )
    two_pdks.matches.clear()


def test_corner_mapping() -> None:
    assert [corner_kind(c) for c in ("tt", "mos_tt", "typical", "hbt_wcs", "ff_mm", "x")] == [
        "tt", "tt", "tt", "ss", "ff", "",
    ]  # fmt: skip
    entry = SimpleNamespace(sections=["mos_tt", "mos_ff", "mos_ss"], corners=[])
    s = SimpleNamespace(entry=entry, corner="mos_tt")
    assert map_corner("mos_ff", s) == ("mos_ff", "")  # type: ignore[arg-type]
    assert map_corner("ff", s) == ("mos_ff", "corner mos_ff for ff")  # type: ignore[arg-type]
    assert map_corner("ff", s, exact=True) == (None, "no corner ff")  # type: ignore[arg-type]
    assert map_corner("odd", s)[0] == "mos_tt"  # type: ignore[arg-type]


# --- VER-CMP-05: report and CLI ----------------------------------------------------------------
def test_comparison_report_is_self_contained(two_pdks: Workspace) -> None:
    sel = _sel(two_pdks, "pdk_um", "rpoly_01v8", l=20.0, w=2.0)
    cmp = Comparison([Subject(), Subject(folder="pdk_m")], delta="relative")
    html = compare_report(two_pdks, sel, cmp, ["res.r_vs_v", "res.z_vs_f"])
    assert check_self_contained(html) == []
    for text in ("rpoly_01v8", "rpoly_lv", "pdk_m", "Effects", "R_lowf", "corner typ for tt"):
        assert text in html, text
    assert html.count("<svg") >= 2


def test_cli_compare(two_pdks: Workspace, tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    um, m = (str(f.root) for f in two_pdks.folders.values())
    out = tmp_path / "cmp.html"
    code = main(
        ["compare", f"{um}:rpoly_01v8", m, "-p", "l=20", "-p", "w=2", "-q", "-o", str(out),
         "-b", "res.z_vs_f", "--normalise"]
    )  # fmt: skip
    assert code == 0 and "2 devices" in capsys.readouterr().out
    html = out.read_text(encoding="utf-8")
    assert check_self_contained(html) == [] and "ohm/sq" in html
    assert main(["compare", m, "-o", str(out)]) == 2  # the first subject needs a device
    assert main(["compare", f"{um}:rpoly_01v8", "-o", str(out)]) == 2  # nothing to compare
    assert main(["compare", f"{um}:nope", m, "-o", str(out)]) == 2
