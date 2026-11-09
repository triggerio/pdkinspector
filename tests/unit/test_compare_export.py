# SPDX-License-Identifier: GPL-3.0-or-later
"""Phase 9: comparison (overlay, difference, pins, model variants) and export (reference
netlist, self-contained HTML report)."""

from __future__ import annotations

import numpy as np
import pytest

from pdkinspector.core.compare import (
    Comparison,
    Pinboard,
    Run,
    Subject,
    alternative_models,
    difference,
    max_difference,
    overlay,
    parameter_sweep,
    preset_sweep,
    run_all,
    single_workspace,
    temperature_sweep,
)
from pdkinspector.core.export.reference import (
    SUPPORTED_BENCHES,
    ReferenceExportError,
    plan_bench,
    reference_netlist,
)
from pdkinspector.core.export.report import (
    STANDARD_BENCHES,
    check_self_contained,
    device_report,
    strip_svg,
)
from pdkinspector.core.results import BenchResult, Curve
from pdkinspector.core.testbench import get_bench

from ..conftest import synthetic_session
from .test_testbench import NFET, SYNTHETIC


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    return synthetic_session(tmp_path_factory.mktemp("cmp"), SYNTHETIC, sky130=True)


QUICK = {"vgs": {"start": 0.0, "stop": 1.8, "points": 10}, "vds": [1.8]}
PARAMS = {"w": 1.0, "l": 0.15}


# --- comparison ----------------------------------------------------------------------------
def runs_of(session, cmp: Comparison, params=PARAMS) -> list[Run]:  # type: ignore[no-untyped-def]
    ws, sel = single_workspace(session, NFET, params)
    return run_all(ws, sel, cmp, "mos.id_vgs", QUICK)


def test_temperature_overlay_and_difference(session) -> None:  # type: ignore[no-untyped-def]
    runs = runs_of(session, Comparison(sweep=temperature_sweep([-40.0, 27.0, 125.0])))
    res = [r.result for r in runs if r.result is not None]
    assert [r.provenance["temperature_C"] for r in res] == [-40.0, 27.0, 125.0]
    ov = overlay(res, [r.label for r in runs])
    ids = [c for c in ov.curves if c.y_label == "Id"]
    assert len(ids) == 3
    assert {c.family.split(",")[0] for c in ids} == {"-40 °C", "27 °C", "125 °C"}
    assert ov.provenance["overlay"] == ["-40 °C", "27 °C", "125 °C"]
    # hotter is leakier at low Vgs and slower at high Vgs: the difference changes sign
    d = difference(res[2], res[1], labels=("125", "27"))
    dc = next(c for c in d.curves if c.label.startswith("Id"))
    assert dc.y[0] > 0 > dc.y[-1]
    assert dc.group.startswith("Δ")
    rel = difference(res[2], res[1], relative=True)
    assert next(c for c in rel.curves if c.label.startswith("Id")).y_unit == "%"


def test_difference_of_identical_results_is_zero_and_checks_bench(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, PARAMS)
    a = get_bench("mos.id_vgs").run(dut, QUICK)
    assert all(v < 1e-9 for v in max_difference(a, a).values())
    b = get_bench("mos.id_vds").run(dut)
    with pytest.raises(ValueError):
        difference(a, b)
    with pytest.raises(ValueError):
        overlay([], [])


def test_interpolates_onto_the_first_grid() -> None:
    def res(xs, ys):  # type: ignore[no-untyped-def]
        r = BenchResult("x.y", "t")
        r.curves.append(Curve("c", np.asarray(xs, float), np.asarray(ys, float), "x", "y"))
        return r

    d = difference(res([0, 1, 2], [0, 1, 4]), res([0, 2], [0, 4]))
    assert np.allclose(d.curves[0].y, [0, 1 - 2, 0])  # b at x=1 is 2 by interpolation
    out = difference(res([0, 1, 3], [1, 1, 1]), res([0, 2], [1, 1]))
    assert np.isnan(out.curves[0].y[-1])  # outside the common range


def test_geometry_and_parameter_sweeps(session) -> None:  # type: ignore[no-untyped-def]
    g = runs_of(session, Comparison(sweep=preset_sweep()))
    assert [r.label for r in g] == ["minimum", "typical", "large"]
    presets = session.geometry_presets(NFET)
    assert [r.dut.params for r in g] == [presets[r.label] for r in g]  # type: ignore[union-attr]
    p = parameter_sweep("w", [1.0, 2.0])
    assert p[1].params == {"w": 2.0}
    runs = runs_of(session, Comparison(sweep=p), params={"l": 0.15})
    res = [r.result for r in runs if r.result is not None]
    i1 = next(c for c in res[0].curves if c.label.startswith("Id")).y[-1]
    i2 = next(c for c in res[1].curves if c.label.startswith("Id")).y[-1]
    assert i2 == pytest.approx(2 * i1, rel=0.05)  # twice the width, twice the current


def test_pinboard_keeps_curves_across_devices(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, PARAMS)
    a = get_bench("mos.id_vgs").run(dut, QUICK)
    pins = Pinboard()
    n = pins.pin(a, "sky130 W=1")
    assert n == len(a.curves) == len(pins)
    pinned = pins.for_bench("mos.id_vgs")
    assert all(c.label.startswith("sky130 W=1: ") for c in pinned)
    assert pins.for_bench("mos.mag") == []
    pins.clear()
    assert len(pins) == 0


def test_compared_curves_share_colour_and_differ_in_line_style() -> None:
    """Corresponding curves of the variants: one colour each; variants: one line style each."""
    from pdkinspector.core.plotstyle import curve_styles

    def res(scale: float) -> BenchResult:
        r = BenchResult("x.y", "t")
        for fam in ("Vds = 0.1 V", "Vds = 1.8 V"):
            r.curves.append(Curve(f"Id, {fam}", [0, 1], [0, scale], "x", "Id", family=fam))
        return r

    ov = overlay([res(1.0), res(2.0), res(3.0)], ["tt", "ff", "ss"])
    assert [c.variant for c in ov.curves] == ["tt", "tt", "ff", "ff", "ss", "ss"]
    assert ov.curves[2].base_label == "Id, Vds = 0.1 V"
    styles = curve_styles(ov.curves)
    assert [ci for ci, _ in styles] == [0, 1, 0, 1, 0, 1]
    dashes = [d for _, d in styles]
    assert dashes[0] == dashes[1] == () and dashes[2] == dashes[3] != () and dashes[4] != dashes[2]
    # without variants: a colour per curve, all solid (as before)
    assert curve_styles(res(1.0).curves) == [(0, ()), (1, ())]
    # a pin of the overlay keeps the base label, so it takes the colour of its match
    pins = Pinboard()
    pins.pin(ov, "old")
    pinned = pins.for_bench("x.y")
    assert pinned[0].variant == "old: tt" and pinned[0].base_label == "Id, Vds = 0.1 V"
    assert [ci for ci, _ in curve_styles([*res(1.0).curves, *pinned[:2]])] == [0, 1, 0, 1]


def test_curve_variant_survives_json(tmp_path) -> None:  # type: ignore[no-untyped-def]
    from pdkinspector.core.export.data import read_json, write_json

    r = BenchResult("x.y", "t")
    r.curves.append(Curve("tt: c", [0, 1], [0, 1], variant="tt"))
    write_json(r, tmp_path / "r.json")
    assert read_json(tmp_path / "r.json").curves[0].variant == "tt"


def test_no_alternative_model_for_bsim4(session) -> None:  # type: ignore[no-untyped-def]
    assert alternative_models(session.instantiate(NFET, PARAMS)) == []
    assert Subject().osdi_map == {} and Subject().kind() == "selection"


# --- reference netlist ---------------------------------------------------------------------
def test_reference_netlist_is_what_the_verification_runs(session) -> None:  # type: ignore[no-untyped-def]
    from tools.refsim.bench_cases import RefCase
    from tools.refsim.ngspice_bench import deck

    dut = session.instantiate(NFET, PARAMS)
    text = reference_netlist("mos.id_vgs", dut, QUICK)
    lines = text.splitlines()
    assert lines[0].startswith("bench ")
    assert lines[1].startswith("* pdkInspector")
    assert any(line.startswith(".control") for line in lines)
    assert any(line.startswith("dc v_g ") for line in lines)
    assert any("sha256" in line for line in lines)  # model files are identified
    case = RefCase("x", "mos.id_vgs", NFET, PARAMS, QUICK)
    verified = deck(case, dut, plan_bench("mos.id_vgs", dut, QUICK))
    body = [ln for ln in lines[1:] if not ln.startswith("*")]
    assert body == [ln for ln in verified.splitlines()[1:] if not ln.startswith("*")]


def test_reference_netlist_rejects_unsupported(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, PARAMS)
    with pytest.raises(ReferenceExportError):
        reference_netlist("mos.hb", dut)
    with pytest.raises(ReferenceExportError):
        reference_netlist("mos.id_vgs", dut, simulator="spectre")
    assert "mos.id_vgs" in SUPPORTED_BENCHES


# --- HTML report ---------------------------------------------------------------------------
def test_report_is_self_contained_and_complete(session) -> None:  # type: ignore[no-untyped-def]
    """VER-EXP-03: no external references; settings, versions and model hashes are in the page."""
    dut = session.instantiate(NFET, PARAMS)
    html = device_report(dut, ["mos.op", "mos.id_vgs"], {"mos.id_vgs": QUICK})
    assert check_self_contained(html) == []
    assert html.count("<svg") >= 2
    assert "pdkInspector" in html and "Effects" in html
    assert "Drain-induced barrier lowering" in html
    for f in dut.provenance()["model_files"]:  # type: ignore[attr-defined]
        assert f["sha256"] in html
    for lib in dut.provenance()["osdi_libraries"]:  # type: ignore[attr-defined]
        assert lib["sha256"] in html
    assert "vds" in html and "settings" in html


def test_report_survives_a_failing_bench(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, PARAMS)
    html = device_report(dut, ["mos.op", "no.such.bench"])
    assert "no.such.bench" in html and "failed" in html
    assert "mos.op" in html


def test_check_self_contained_finds_problems() -> None:
    bad = '<img src="http://x.org/a.png"><script>1</script><link href="style.css">'
    assert len(check_self_contained(bad)) >= 3
    assert check_self_contained('<a href="#top">x</a><svg width="1"></svg>') == []


def test_strip_svg_removes_namespaces_and_metadata() -> None:
    raw = (
        '<?xml version="1.0"?><!DOCTYPE svg PUBLIC "-//W3C//DTD" "http://www.w3.org/x.dtd">'
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
        '<metadata><rdf>http://purl.org</rdf></metadata><use xlink:href="#a"/>'
        '<use xlink:href="http://x.org/b.svg#c"/></svg>'
    )
    out = strip_svg(raw)
    assert "http" not in out and "xlink" not in out and out.startswith("<svg")
    # page-local references stay: matplotlib draws every glyph and tick mark through them
    assert '<use href="#a"/>' in out


def test_report_plots_keep_their_text(session) -> None:  # type: ignore[no-untyped-def]
    """Every <use> in a report plot points at a glyph/marker defined in the same page."""
    import re

    dut = session.instantiate(NFET, PARAMS)
    html = device_report(dut, ["mos.id_vgs"], {"mos.id_vgs": QUICK})
    refs = re.findall(r"<use\b[^>]*>", html)
    assert refs and all('href="#' in u for u in refs)
    ids = set(re.findall(r'\sid="([^"]+)"', html))
    assert {r for r in re.findall(r'href="#([^"]+)"', html)} <= ids
    # labels are real text (open defect D-1): axis and tick labels can be found in the page
    texts = re.findall(r"<text\b[^>]*>([^<]*)</text>", html)
    assert any("Vgs" in t for t in texts), texts
    assert sum(1 for t in texts if t.strip()) > 10
    html2 = device_report(dut, ["mos.id_vgs"], {"mos.id_vgs": {**QUICK, "vds": [0.1, 1.8]}})
    legend = re.findall(r"<text\b[^>]*>([^<]*)</text>", html2)
    assert any("Vds" in t and "0.1" in t for t in legend), legend


def test_standard_benches_exist_for_every_class() -> None:
    from pdkinspector.core.testbench import REGISTRY

    for cls, ids in STANDARD_BENCHES.items():
        assert ids and all(i in REGISTRY for i in ids), cls


def test_vacask_hb_reference_deck(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, PARAMS)
    text = reference_netlist("mos.im3", dut, simulator="vacask", level_db=-40.0)
    lines = text.splitlines()
    assert lines[0] == dut.device.name  # VACASK: first line is the title
    assert any(line.startswith("// pdkInspector") for line in lines)
    assert any('type="sine"' in line and "freq=1000000000.0" in line for line in lines)
    assert any("freq=1001000000.0" in line for line in lines)  # second tone, series chain
    hb = next(line for line in lines if line.strip().startswith("analysis hb1 hb"))
    assert 'truncate="diamond"' in hb and "immax=5" in hb
    assert 'load "bsim4v8.osdi"' in text  # file names only, the user places the OSDI files
    single = reference_netlist("mos.hb", dut, simulator="vacask")
    assert 'truncate="box"' in single
    with pytest.raises(ReferenceExportError):
        reference_netlist("mos.id_vgs", dut, simulator="vacask")
