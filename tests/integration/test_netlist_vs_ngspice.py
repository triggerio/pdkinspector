# SPDX-License-Identifier: GPL-3.0-or-later
"""Netlist front-end against ngspice: VER-PARSE-03 (round trip), 04 (bins), 05 (corners) and the
DC comparison of the mapped OSDI circuits (risk R-3).

Golden data come from ``tools/refsim/ngspice_roundtrip.py`` and ``ngspice_bins_golden.py``.
Tests that need the full PDK libraries (copied to ``.pdk/`` by ``tools/refsim/fetch_pdks.py``) are
skipped when it is absent; the bin tests use the committed fixture in ``tests/fixtures/sky130``.
"""

from __future__ import annotations

import json
import math

import pytest

from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.netlist.elaborate import Elaborator
from pdkinspector.core.netlist.library import DeckLoader
from pdkinspector.core.netlist.modelmap import CircuitBuilder
from tools.refsim.ngspice_bins_golden import DEVICES
from tools.refsim.ngspice_roundtrip import elaborate
from tools.refsim.parse_cases import CASE_BY_NAME, PDK_DIR, Case, fixture_deck

from ..conftest import GOLDEN, OSDI_DIR

RT = json.loads((GOLDEN / "parse" / "roundtrip.json").read_text(encoding="utf-8"))["cases"]
BINS = json.loads((GOLDEN / "parse" / "bins.json").read_text(encoding="utf-8"))
needs_pdk = pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present")

# Gate tolerance (relative to the largest port current) by kind of comparison, VERIFICATION §4.
TIGHT = 1e-6  # same model code (PSP via the same OSDI), analytic and distilled-from-ngspice models
BSIM4 = 2e-3  # bsim4v8 (BSIM 4.8.3) vs ngspice's built-in BSIM4 v4.5; gate 2 %, target 0.1 %
VBIC = 1e-2  # OSDI VBIC 1.3 vs ngspice's built-in VBIC; gate 2 %, flag above 1 %


def tolerance(name: str) -> float:
    if name.startswith(("sky_n", "sky_p")) and "fet" in name:
        return BSIM4
    if name.startswith("gf_"):
        return BSIM4
    if "hbt" in name:
        return VBIC
    return TIGHT


def port_currents(name: str) -> dict[str, float]:
    return RT[name]["original"]  # type: ignore[no-any-return]


@pytest.mark.golden
def test_golden_set_covers_every_pdk() -> None:
    names = set(RT)
    assert {
        "sky_nfet_01v8",
        "gf_nfet_03v3",
        "ihp_lv_nmos",
        "ihp_hbt_npn13g2",
        "ihp5_lv_nmos",
    } <= names
    assert set(CASE_BY_NAME) == names


# --- VER-PARSE-03 -----------------------------------------------------------------------------
@pytest.mark.golden
@pytest.mark.parametrize("name", sorted(RT))
def test_ngspice_original_equals_ngspice_flat(name: str) -> None:
    """ngspice gives the same port currents for the hierarchical and the flat netlist."""
    a, b = RT[name]["original"], RT[name]["flat"]
    assert a and a.keys() == b.keys()
    scale = max(abs(v) for v in a.values())
    for k in a:
        assert abs(a[k] - b[k]) <= 1e-9 * scale + 1e-15, (k, a[k], b[k])


@pytest.mark.golden
@needs_pdk
@pytest.mark.parametrize("name", sorted(RT))
def test_flat_netlist_is_the_one_ngspice_verified(name: str) -> None:
    """Re-elaboration reproduces the committed flat netlist, so the proof above still applies."""
    text, ports = elaborate(CASE_BY_NAME[name])
    assert text == (GOLDEN / "parse" / "roundtrip" / f"{name}.cir").read_text(encoding="utf-8")
    assert ports == RT[name]["ports"]


# --- DC of the mapped circuits ----------------------------------------------------------------
_BUILDER = CircuitBuilder(OSDI_DIR)


def solve_case(case: Case) -> dict[str, float]:
    deck = DeckLoader().load(case.host_entry(), case.section, preamble=case.host_preamble())
    el = Elaborator(deck, temperature=case.temperature)
    flat = el.elaborate_subckt(case.subckt, case.params)
    built = _BUILDER.build(flat, temperature=case.temperature)
    assert not built.skipped
    ckt = built.circuit
    for p in flat.ports:
        ckt.vsource("v" + p, p, "0", case.bias.get(p, 0.0))
    op = solve_op(ckt.compile())
    return {"v" + p: op.i("v" + p) for p in flat.ports}


@pytest.mark.golden
@needs_pdk
@pytest.mark.parametrize("name", sorted(RT))
def test_dc_matches_ngspice(name: str) -> None:
    ours = solve_case(CASE_BY_NAME[name])
    ref = port_currents(name)
    scale = max(abs(v) for v in ref.values())
    worst = max(abs(ours[k] - ref[k]) for k in ref)
    assert worst <= tolerance(name) * scale + 1e-13, f"{worst / scale:.2e} relative"


# --- VER-PARSE-05: corners --------------------------------------------------------------------
CORNER_SETS = {
    "sky nfet": ("sky_nfet_01v8_ff", "sky_nfet_01v8", "sky_nfet_01v8_ss"),
    "sky pfet": ("sky_pfet_01v8_ff", "sky_pfet_01v8", "sky_pfet_01v8_ss"),
    "gf nfet": ("gf_nfet_03v3_ff", "gf_nfet_03v3", "gf_nfet_03v3_ss"),
    "gf pfet": ("gf_pfet_03v3_ff", "gf_pfet_03v3", "gf_pfet_03v3_ss"),
    "ihp nmos": ("ihp_lv_nmos_ff", "ihp_lv_nmos", "ihp_lv_nmos_ss"),
    "ihp pmos": ("ihp_lv_pmos_ff", "ihp_lv_pmos", "ihp_lv_pmos_ss"),
}


def drain_current(currents: dict[str, float]) -> float:
    return abs(currents["vd"])


@pytest.mark.golden
@pytest.mark.parametrize("label", sorted(CORNER_SETS))
def test_corner_ordering_in_ngspice(label: str) -> None:
    ff, tt, ss = (drain_current(port_currents(n)) for n in CORNER_SETS[label])
    assert ff > tt > ss, (ff, tt, ss)


@pytest.mark.golden
@needs_pdk
@pytest.mark.parametrize("label", sorted(CORNER_SETS))
def test_corner_selection_and_ordering(label: str) -> None:
    """Our section selection reproduces ngspice at every corner and keeps ff > tt > ss."""
    got = []
    for n in CORNER_SETS[label]:
        ours = solve_case(CASE_BY_NAME[n])
        ref = port_currents(n)
        scale = max(abs(v) for v in ref.values())
        assert abs(ours["vd"] - ref["vd"]) <= tolerance(n) * scale
        got.append(abs(ours["vd"]))
    assert got[0] > got[1] > got[2]


# --- VER-PARSE-04: bin selection --------------------------------------------------------------
def _bin_cases(dev: str) -> list[dict[str, object]]:
    return BINS["devices"][dev]  # type: ignore[no-any-return]


@pytest.mark.golden
@pytest.mark.parametrize("dev", sorted(DEVICES))
def test_bin_selection_matches_ngspice(dev: str) -> None:
    """Same bin as ngspice at the edges of every bin, +-0.5 nm and +-2 nm around them, in the
    interior, and with nf and m; same drain current within the different-model-code gate."""
    spec = DEVICES[dev]
    bias = spec["bias"]
    deck = fixture_deck(dev)
    el = Elaborator(deck)
    cases = _bin_cases(dev)
    n_found = n_none = 0
    worst = 0.0
    for case in cases:
        el.forget_reports()
        params = {"l": case["l"], "w": case["w"], "nf": case["nf"], "m": case["m"]}
        flat = el.elaborate_subckt(str(spec["subckt"]), params)  # type: ignore[arg-type]
        ref = case["ngspice"]
        model = flat.elements[0].model if flat.elements else None
        if ref is None:
            n_none += 1
            assert model is None, f"ngspice found no bin but we chose {model.name}: {case}"  # type: ignore[union-attr]
            continue
        n_found += 1
        assert model is not None, f"ngspice chose a bin, we found none: {case}"
        lim = {k: float(model.params[k]) for k in ("lmin", "lmax", "wmin", "wmax")}  # type: ignore[arg-type]
        for k, v in lim.items():
            assert math.isclose(v, ref[k], rel_tol=1e-9), (case, k, v, ref[k])  # type: ignore[index]
        built = _BUILDER.build(flat)
        ckt = built.circuit
        sign = bias["vs"]  # type: ignore[index]
        for port, v in (("d", bias["vd"]), ("g", bias["vg"]), ("s", sign), ("b", sign)):  # type: ignore[index]
            ckt.vsource("v" + port, port, "0", v)
        op = solve_op(ckt.compile())
        i_ours = abs(op.i("vd"))
        i_ref = abs(ref["id"])  # type: ignore[index]
        rel = abs(i_ours - i_ref) / max(abs(i_ref), 1e-12)
        worst = max(worst, rel)
        assert rel < 2e-3, (case, i_ours, i_ref)
    assert n_found > 100 and n_none >= 1
    print(f"{dev}: {n_found} bins agree with ngspice, {n_none} without bin, worst dI {worst:.2e}")


@pytest.mark.golden
def test_bins_golden_includes_the_ngspice_tolerance_cases() -> None:
    """The edge set must contain exact-edge cases (they pin the tie-break rule) and misses."""
    for dev in DEVICES:
        cases = _bin_cases(dev)
        assert any(c["ngspice"] is None for c in cases)
        ls = sorted({round(float(c["l"]), 9) for c in cases})  # type: ignore[arg-type]
        assert 0.15 in ls and 0.5 in ls
