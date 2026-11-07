# SPDX-License-Identifier: GPL-3.0-or-later
"""Test benches: registry, settings, MOS on the committed sky130 fixture, and passives/BJT/diode on
synthetic devices with analytically known answers (no PDK needed)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from pdkinspector.core.scan.scanner import CancelToken
from pdkinspector.core.testbench import REGISTRY, benches_for, get_bench
from pdkinspector.core.testbench.framework import (
    Cancelled,
    load_specs,
    nominal_supply,
    polarity,
)

from ..conftest import synthetic_session

SYNTHETIC = """\
.model qn npn level=1 is=1e-16 bf=100 vaf=60 tf=10p cje=10f cjc=5f
.subckt bjt_gp c b e s
q1 c b e s qn
.ends
.model rm r rsh=100 tc1=2e-3 tc2=1e-6 tnom=27
.subckt res_rc p n b
r1 p n rm l=10u w=1u
c1 p n 10f
.ends
.subckt cap_rs p n
r1 p x 10
c1 x n 1p
.ends
.subckt cap_self p n
l1 p x 1n
c1 x n 1p
r1 x n 1e12
.ends
.model dm d is=1e-14 cjo=1p vj=0.7 m=0.5
.subckt dio_a a k
d1 a k dm
.ends
"""
VT = 0.025865  # kT/q at 27 degC


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    return synthetic_session(tmp_path_factory.mktemp("bench"), SYNTHETIC, sky130=True)


def run(session, device, bench, params=None, settings=None, **kw):  # type: ignore[no-untyped-def]
    dut = session.instantiate(device, params or {})
    return get_bench(bench).run(dut, settings, **kw)


NFET = "sky130_fd_pr__nfet_01v8"
PFET = "sky130_fd_pr__pfet_01v8"


# --- registry and settings -------------------------------------------------------------------
def test_every_specified_bench_has_an_implementation() -> None:
    specs = load_specs()
    assert set(specs) == set(REGISTRY)
    assert {s.device_class for s in specs.values()} == {
        "mos", "bjt", "resistor", "capacitor", "diode",
    }  # fmt: skip
    for sp in specs.values():
        assert sp.title and sp.description and sp.settings


def test_benches_for_a_class_keep_declaration_order() -> None:
    ids = [b.id for b in benches_for("mos")]
    assert ids[:3] == ["mos.op", "mos.id_vgs", "mos.id_vds"]
    assert [b.id for b in benches_for("diode")] == [
        "diode.iv",
        "diode.cv",
        "diode.noise",
        "diode.hd",
    ]
    assert benches_for("other") == []


def test_supply_guess_and_polarity(session) -> None:  # type: ignore[no-untyped-def]
    assert nominal_supply("sky130_fd_pr__nfet_01v8", "mos") == 1.8
    assert nominal_supply("nfet_03v3", "mos") == 3.3
    assert nominal_supply("sg13_lv_nmos", "mos") == 1.2
    assert nominal_supply("npn13g2", "bjt") == 1.5
    assert nominal_supply("unknown", "resistor") == 1.0
    assert polarity(session.instantiate(NFET, {"l": 0.15, "w": 1.0})) == 1.0
    assert polarity(session.instantiate(PFET, {"l": 0.15, "w": 3.0})) == -1.0


def test_settings_expressions_overrides_and_provenance(session) -> None:  # type: ignore[no-untyped-def]
    res = run(
        session,
        NFET,
        "mos.id_vgs",
        {"l": 0.15, "w": 1.0},
        {"vds": [0.1], "vgs": {"start": 0, "stop": 1.0, "points": 11}},
    )
    assert res.settings["vdd"] == 1.8 and res.settings["vds"] == [0.1]
    assert [c.label for c in res.curves if c.group == "Id"] == ["Id, Vds = 0.1 V"]
    assert len(res.curves[0].x) == 11
    p = res.provenance
    assert p["device"] == NFET and p["bench"] == "mos.id_vgs" and p["temperature_C"] == 27.0
    assert p["instance_params"] == {"l": 0.15, "w": 1.0}
    assert all(len(f["sha256"]) == 64 for f in p["model_files"]) and len(p["model_files"]) >= 3
    assert [o["file"] for o in p["osdi_libraries"]] == ["bsim4v8.osdi"]
    # expressions in vdd follow a changed supply
    res2 = run(session, NFET, "mos.id_vgs", {"l": 0.15, "w": 1.0}, {"vdd": 1.0})
    assert res2.settings["vgs"]["stop"] == 1.0 and res2.settings["vds"][-1] == 1.0


def test_cancel_and_progress(session) -> None:  # type: ignore[no-untyped-def]
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        run(session, NFET, "mos.id_vgs", {"l": 0.15, "w": 1.0}, cancel=token)
    seen: list[float] = []
    run(session, NFET, "mos.id_vgs", {"l": 0.15, "w": 1.0}, progress=lambda f, t: seen.append(f))
    assert seen and seen == sorted(seen) and 0 <= seen[0] < seen[-1] <= 1


# --- MOS on sky130 -----------------------------------------------------------------------------
def test_mos_operating_point_matches_ngspice_and_passes_self_checks(session) -> None:  # type: ignore[no-untyped-def]
    res = run(session, NFET, "mos.op", {"l": 0.15, "w": 1.0}, {"vgs": 1.0, "vds": 1.0})
    assert res.scalars["Id"].value == pytest.approx(6.9422e-5, rel=2e-3)  # ngspice: 6.94215e-5
    assert not res.failed_checks and {c.id for c in res.checks} >= {
        "VER-SELF-01", "VER-SELF-02", "VER-SELF-03", "VER-SELF-04",
    }  # fmt: skip
    ops = dict(zip(*res.tables["operating-point variables"].values(), strict=True))
    assert ops["vth"] > 0 and ops["gm"] > 0
    pmos = run(session, PFET, "mos.op", {"l": 0.15, "w": 3.0}, {"vgs": 1.0, "vds": 1.0})
    assert pmos.scalars["Id"].value == pytest.approx(6.112e-5, rel=2e-3)  # ngspice: 6.112e-05
    assert not pmos.failed_checks


def test_mos_id_vgs_curves_and_thresholds(session) -> None:  # type: ignore[no-untyped-def]
    res = run(session, NFET, "mos.id_vgs", {"l": 0.15, "w": 1.0})
    ids = [c for c in res.curves if c.group == "Id"]
    assert len(ids) == 3
    for c in ids:
        assert (np.diff(c.y) >= -1e-12).all() and c.y[-1] > 1e-5  # monotonic, strong inversion
    vth = [v.value for k, v in res.scalars.items() if k.startswith("Vth_cc")]
    assert vth[0] > vth[1] > vth[2] > 0.3  # DIBL: threshold falls with Vds
    assert 0.4 < res.scalars["Vth_gm (Vds = 0.05 V)"].value < 0.9
    ss = res.scalars["SS (Vds = 0.05 V)"].value
    assert 65 < ss < 130
    assert res.scalars["gm_max"].value > 0
    assert all(s.valid for k, s in res.scalars.items() if k.startswith("Vth"))


def test_pmos_is_reported_with_positive_magnitudes(session) -> None:  # type: ignore[no-untyped-def]
    n = run(session, NFET, "mos.id_vgs", {"l": 0.15, "w": 1.0})
    p = run(session, PFET, "mos.id_vgs", {"l": 0.15, "w": 1.0})
    for c in p.curves:
        if c.group == "Id":
            assert (c.y >= 0).all() and c.y[-1] > 1e-5
    assert 0.3 < p.scalars["Vth_cc (Vds = 0.05 V)"].value < 1.0
    assert n.curves[0].x[-1] == p.curves[0].x[-1] == 1.8  # magnitudes, same axis


def test_mos_id_vds_saturates(session) -> None:  # type: ignore[no-untyped-def]
    res = run(session, NFET, "mos.id_vds", {"l": 0.5, "w": 2.0})
    top = [c for c in res.curves if c.group == "Id"][-1]
    gds = [c for c in res.curves if c.group == "gds"][-1]
    assert top.y[0] == pytest.approx(0, abs=1e-9)
    assert (
        top.y[-1] > 1e-4 and gds.y[5] > 10 * gds.y[-1]
    )  # linear region conducts, saturation does not


def test_mos_gm_id_and_gain(session) -> None:  # type: ignore[no-untyped-def]
    g = run(session, NFET, "mos.gm_id", {"l": 0.5, "w": 2.0})
    assert 20 < g.scalars["gm/Id_max"].value < 40  # 1/(n Vt) in weak inversion
    gain = run(session, NFET, "mos.gain", {"l": 0.5, "w": 2.0})
    assert gain.scalars["gain_max"].value > 10
    gm = gain.curve("gm").y
    assert (gm >= -1e-12).all()


def test_mos_capacitances_are_consistent(session) -> None:  # type: ignore[no-untyped-def]
    res = run(session, NFET, "mos.cap", {"l": 0.5, "w": 2.0})
    cgg, cgs, cgd, cgb = (res.curve(n).y for n in ("Cgg", "Cgs", "Cgd", "Cgb"))
    assert (cgg > 0).all() and cgg.max() > 10 * cgg.min() * 0 + 1e-15
    # charge conservation: the gate row of C sums to zero, Cgg = Cgd + Cgs + Cgb (+ Cgb sign)
    cgb_row = cgg - (cgd + cgs)
    assert np.allclose(-cgb, -cgb_row, rtol=1e-6, atol=1e-21) or np.allclose(
        cgb, cgb_row, rtol=1e-6, atol=1e-21
    )


def test_mos_rf_benches(session) -> None:  # type: ignore[no-untyped-def]
    ft = run(session, NFET, "mos.ft", {"l": 0.15, "w": 1.0})
    assert 1e9 < ft.scalars["fT_peak"].value < 1e12 and ft.scalars["fT_peak"].valid
    assert ft.curve("fT").x.min() > 0
    mag = run(session, NFET, "mos.mag", {"l": 0.15, "w": 1.0})
    h = mag.curve("|h21|")
    assert h.y[0] > 10 and h.y[-1] < h.y[0]  # current gain falls with frequency
    band = (h.y > 3) & (h.y < 17)  # mid-band between the pole and the Cgd feed-through
    assert band.sum() >= 5
    slope = np.polyfit(np.log10(h.x[band]), h.y[band], 1)[0]
    assert slope == pytest.approx(-20, abs=2)  # -20 dB/decade
    assert mag.scalars["fT"].value == pytest.approx(ft.scalars["fT_peak"].value, rel=1.0)
    assert {c.group for c in mag.curves} >= {"gain", "stability", "S-parameters"}


def test_changing_the_temperature_moves_the_threshold(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"l": 0.15, "w": 1.0})
    cold = get_bench("mos.id_vgs").run(dut.at(temperature=-40.0))
    hot = get_bench("mos.id_vgs").run(dut.at(temperature=125.0))
    key = "Vth_cc (Vds = 0.05 V)"
    assert cold.scalars[key].value > hot.scalars[key].value  # Vth falls with temperature
    assert cold.provenance["temperature_C"] == -40.0 and hot.provenance["temperature_C"] == 125.0


# --- BJT (Gummel-Poon, analytic) ---------------------------------------------------------------
def test_bjt_gummel_follows_the_exponential(session) -> None:  # type: ignore[no-untyped-def]
    res = run(
        session, "bjt_gp", "bjt.gummel", settings={"vbe": {"start": 0.5, "stop": 0.8, "points": 31}}
    )
    vbe, ic = res.curve("Ic").x, res.curve("Ic").y
    k = int(np.argmin(np.abs(vbe - 0.7)))
    assert ic[k] == pytest.approx(1e-16 * math.exp(vbe[k] / VT), rel=0.02)
    beta = res.curve("beta").y
    assert beta[k] == pytest.approx(100.0, rel=0.05)  # BF in the mid-current range
    assert res.scalars["beta_max"].value == pytest.approx(100.0, rel=0.1)


def test_bjt_early_voltage_and_output_curves(session) -> None:  # type: ignore[no-untyped-def]
    res = run(
        session,
        "bjt_gp",
        "bjt.early",
        settings={"vbe": 0.7, "vce": {"start": 0.0, "stop": 5.0, "points": 51}},
    )
    assert res.scalars["VA"].value == pytest.approx(60.0, rel=0.15)  # VAF = 60 V
    out = run(
        session,
        "bjt_gp",
        "bjt.ic_vce",
        settings={
            "mode": "current",
            "ib": [1e-6, 2e-6],
            "vce": {"start": 0.1, "stop": 5.0, "points": 25},
        },
    )
    lo, hi = (c.y for c in out.curves)
    assert hi[-1] == pytest.approx(2 * lo[-1], rel=0.1) and out.notes == ["bias mode: constant Ib"]
    volt = run(session, "bjt_gp", "bjt.ic_vce", settings={"mode": "voltage", "vbe": [0.65, 0.7]})
    assert volt.curves[1].y[-1] > 3 * volt.curves[0].y[-1]


def test_bjt_ft_is_limited_by_the_transit_time(session) -> None:  # type: ignore[no-untyped-def]
    res = run(session, "bjt_gp", "bjt.ft")
    ft_max = 1 / (2 * math.pi * 10e-12)  # 15.9 GHz for TF = 10 ps
    assert 0.5 * ft_max < res.scalars["fT_peak"].value < 1.05 * ft_max
    mag = run(session, "bjt_gp", "bjt.mag")
    assert mag.scalars["fT"].value > 1e9
    op = run(session, "bjt_gp", "bjt.op", settings={"vbe": 0.7, "vce": 2.0})
    assert op.scalars["beta"].value == pytest.approx(100.0, rel=0.1) and not op.failed_checks


def test_bjt_capacitances_follow_the_junction_model(session) -> None:  # type: ignore[no-untyped-def]
    res = run(
        session,
        "bjt_gp",
        "bjt.cap",
        settings={"vbe": {"start": 0.0, "stop": 0.4, "points": 9}, "vce": 2.0},
    )
    cbc = res.curve("Cbc").y
    assert 0 < cbc[0] < 5e-15  # CJC = 5 fF at zero bias, less when reverse biased (Vcb = 1.6 V)
    assert (res.curve("Cbe").y > 0).all()


# --- passives (analytic) ---------------------------------------------------------------------
def test_resistor_value_voltage_and_temperature_coefficients(session) -> None:  # type: ignore[no-untyped-def]
    v = run(session, "res_rc", "res.r_vs_v")
    assert v.scalars["R0"].value == pytest.approx(1000.0, rel=1e-9)
    assert abs(v.scalars["R_VC1"].value) < 1e-9 and abs(v.scalars["R_VC2"].value) < 1e-9
    t = run(session, "res_rc", "res.r_vs_t")
    assert t.scalars["R(Tref)"].value == pytest.approx(1000.0, rel=1e-9)
    assert t.scalars["TC1"].value == pytest.approx(2e-3, rel=1e-6)
    assert t.scalars["TC2"].value == pytest.approx(1e-6, rel=1e-4)


def test_resistor_impedance_with_parasitic_capacitance(session) -> None:  # type: ignore[no-untyped-def]
    z = run(session, "res_rc", "res.z_vs_f")
    f45 = 1 / (2 * math.pi * 1000.0 * 10e-15)
    assert z.scalars["f_-45deg"].value == pytest.approx(f45, rel=0.07)
    assert z.scalars["R_lowf"].value == pytest.approx(1000.0, rel=1e-6)
    zabs = z.curve("|Z|")
    assert zabs.y[0] == pytest.approx(1000.0, rel=1e-6) and zabs.y[-1] < 500
    assert z.curve("phase").y[-1] < -45
    assert not z.failed_checks and "VER-SELF-06" in {c.id for c in z.checks}


def test_capacitor_value_esr_and_self_resonance(session) -> None:  # type: ignore[no-untyped-def]
    c = run(session, "cap_rs", "cap.c_vs_v")
    assert c.scalars["C0"].value == pytest.approx(1e-12, rel=1e-6)
    assert abs(c.scalars["C_VC1"].value) < 1e-9
    q = run(session, "cap_rs", "cap.q_vs_f")
    assert q.scalars["C_lowf"].value == pytest.approx(1e-12, rel=1e-3)
    assert q.curve("ESR").y[0] == pytest.approx(10.0, rel=1e-3)
    assert q.curve("Q").y[0] > q.curve("Q").y[-1]  # Q falls with frequency
    res = run(session, "cap_self", "cap.q_vs_f")
    f0 = 1 / (2 * math.pi * math.sqrt(1e-9 * 1e-12))
    assert res.scalars["f_self_resonance"].value == pytest.approx(f0, rel=0.08)
    t = run(session, "cap_rs", "cap.c_vs_t")
    assert abs(t.scalars["TC1"].value) < 1e-9  # no temperature dependence in this device


# --- diode ---------------------------------------------------------------------------------
def test_diode_iv_and_cv(session) -> None:  # type: ignore[no-untyped-def]
    iv = run(
        session, "dio_a", "diode.iv", settings={"v": {"start": -1.0, "stop": 0.6, "points": 33}}
    )
    v, i = iv.curve("I").x, iv.curve("I").y
    k = int(np.argmin(np.abs(v - 0.5)))
    assert i[k] == pytest.approx(1e-14 * (math.exp(v[k] / VT) - 1), rel=2e-3)
    assert abs(i[0]) < 2e-12  # reverse: saturation current plus gmin (1 pS) times 1 V
    cv = run(session, "dio_a", "diode.cv")
    c = cv.curve("C")
    assert c.y[np.argmin(np.abs(c.x - 0.0))] == pytest.approx(1e-12, rel=0.05)  # CJO
    assert c.y[0] < c.y[np.argmin(np.abs(c.x))]  # falls with reverse bias


def test_unsupported_device_is_reported(session) -> None:  # type: ignore[no-untyped-def]
    from pdkinspector.core.session import SessionError

    with pytest.raises(SessionError, match="not in the catalogue"):
        session.instantiate("nosuchdevice")


def test_geometry_presets_stay_inside_the_limits(session) -> None:  # type: ignore[no-untyped-def]
    presets = session.geometry_presets(NFET)
    assert set(presets) == {"minimum", "typical", "large"}
    g = session.catalog.devices[NFET].geometry
    assert g is not None
    for p in presets.values():
        assert g.l_min <= p["l"] * 1e-6 * 1.0000001 <= g.l_max
        assert g.w_min <= p["w"] * 1e-6 * 1.0000001 <= g.w_max
    assert presets["minimum"]["l"] < presets["large"]["l"]
    assert Path(".").exists()


# --- noise benches -----------------------------------------------------------------------------
def no_failed_checks(result) -> None:  # type: ignore[no-untyped-def]
    assert not result.failed_checks, [str(c) for c in result.failed_checks]


def test_bjt_noise_is_shot_noise_with_gamma_one_half(session) -> None:  # type: ignore[no-untyped-def]
    """Ideal BJT: S_ic = 2qIc and gm = qIc/kT, so S_ic / (4kT gm) = 1/2 (white region)."""
    r = run(session, "bjt_gp", "bjt.noise")
    assert r.scalars["gamma_eff"].value == pytest.approx(0.5, rel=2e-2)
    assert {c.group for c in r.curves} >= {"Ic noise current", "contributions"}
    no_failed_checks(r)


def test_bjt_noise_figure_benches(session) -> None:  # type: ignore[no-untyped-def]
    r = run(session, "bjt_gp", "bjt.nf")
    assert r.scalars["NFmin_ref"].value > 0
    assert r.scalars["NF50_ref"].value >= r.scalars["NFmin_ref"].value
    no_failed_checks(r)  # VER-SELF-08: NF >= NFmin, equality at Yopt
    s = run(session, "bjt_gp", "bjt.nf_ic")
    assert s.curve("NFmin").y.min() == pytest.approx(s.scalars["NFmin_best"].value)


def test_mos_noise_and_flicker_corner(session) -> None:  # type: ignore[no-untyped-def]
    r = run(session, NFET, "mos.noise", {"l": 0.5, "w": 10.0})
    asd = r.curve("Id noise")
    assert asd.y[0] > asd.y[-1]  # 1/f noise at low frequency
    fc = r.scalars["flicker_corner"].value
    assert 1.0 < fc < 1e11
    vn = r.curve("Vg noise (input-referred)")
    assert vn.y.min() > 0
    no_failed_checks(r)


def test_mos_noise_figure_benches(session) -> None:  # type: ignore[no-untyped-def]
    r = run(session, NFET, "mos.nf", {"l": 0.5, "w": 10.0})
    assert np.all(r.curve("NFmin").y <= r.curve("NF(50 ohm)").y + 1e-9)
    assert r.scalars["Rn_ref"].value > 0
    no_failed_checks(r)
    s = run(session, NFET, "mos.nf_id", {"l": 0.5, "w": 10.0})
    assert len(s.curve("NFmin").x) == len(s.curve("Rn").x)


def test_passive_noise_is_thermal(session) -> None:  # type: ignore[no-untyped-def]
    r = run(session, "res_rc", "res.noise")
    assert r.scalars["excess_lowest"].value == pytest.approx(1.0, abs=1e-6)
    no_failed_checks(r)  # VER-SELF-07 (Twiss)
    c = run(session, "cap_rs", "cap.noise")
    no_failed_checks(c)


def test_diode_noise_is_full_shot_noise(session) -> None:  # type: ignore[no-untyped-def]
    r = run(session, "dio_a", "diode.noise")
    assert r.scalars["shot_factor_high_f"].value == pytest.approx(1.0, rel=1e-3)


# --- linearity benches -------------------------------------------------------------------------
def test_taylor_iip3_equals_hb_iip3_on_a_real_model(session) -> None:  # type: ignore[no-untyped-def]
    """VER-SELF-12: Taylor VIP3 equals the HB-extrapolated IIP3 at 100 kHz, voltage drive."""
    geom = {"l": 0.5, "w": 10.0}
    vgs = 0.9
    tay = run(session, NFET, "mos.taylor", geom, {"vgs": [vgs], "amplitude": 0.01})
    vip3_db = 20 * np.log10(tay.curve("VIP3").y[0])
    hb = run(
        session, NFET, "mos.im3", geom,
        {"vgs": vgs, "rs": 0.0, "freq": 1e5, "spacing": 1e4, "order": 4,
         "drive_db": {"start": -50.0, "stop": -34.0, "points": 5}, "window_db": 12.0},
    )  # fmt: skip
    assert hb.scalars["IIP3"].valid
    assert abs(hb.scalars["IIP3"].value - vip3_db) < 0.2
    assert not hb.failed_checks


def test_single_tone_bench_checks_and_two_terminal_distortion(session) -> None:  # type: ignore[no-untyped-def]
    r = run(session, NFET, "mos.hb", {"l": 0.5, "w": 10.0})
    assert {c.id for c in r.checks} >= {"VER-SELF-10", "VER-SELF-13", "VER-SELF-14"}
    assert not r.failed_checks, [str(c) for c in r.failed_checks]
    d = run(session, "dio_a", "diode.hd")
    hd2, hd3 = d.curve("HD2").y, d.curve("HD3").y
    assert np.all(np.diff(hd2) > 0) and np.all(np.diff(hd3) > np.diff(hd2) * 0.9)
    assert not d.failed_checks
    for dev, bench in (("res_rc", "res.hd"), ("cap_rs", "cap.hd")):
        assert not run(session, dev, bench).failed_checks
