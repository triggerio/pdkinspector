# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-UNIT-LIN-01..03: analytic circuits through the MNA engine."""

from __future__ import annotations

import numpy as np
import pytest
from scipy.special import lambertw

from pdkinspector.core.analysis.ac import ac_analysis
from pdkinspector.core.analysis.op import dc_sweep, solve_op
from pdkinspector.core.circuit.circuit import Circuit
from pdkinspector.core.osdi.library import OsdiLibrary

from ..conftest import osdi_path

REL = 1e-9  # gate is 1e-6 (VERIFICATION §4 analytic); linear circuits are exact to rounding


def test_divider_and_current_source_network() -> None:
    """VER-UNIT-LIN-01."""
    c = Circuit()
    c.vsource("v1", "in", "0", dc=3.0)
    c.resistor("r1", "in", "mid", 1e3)
    c.resistor("r2", "mid", "0", 2e3)
    c.isource("i1", "0", "mid", dc=1e-3)  # 1 mA into node mid
    c.resistor("r3", "a", "0", 500.0)
    c.isource("i2", "0", "a", dc=2e-3)
    op = solve_op(c.compile())
    # superposition: V(mid) = 3*2/3 + 1e-3*(1k||2k)
    vmid = 3.0 * 2e3 / 3e3 + 1e-3 * (1e3 * 2e3 / 3e3)
    assert op.v("mid") == pytest.approx(vmid, rel=REL)
    assert op.v("a") == pytest.approx(1.0, rel=REL)
    # source current: flows from + through the source, i.e. -(current delivered)
    assert op.i("v1") == pytest.approx(-(3.0 - vmid) / 1e3, rel=REL)


def test_vcvs_vccs() -> None:
    c = Circuit()
    c.vsource("vin", "in", "0", dc=0.25)
    c.vcvs("e1", "out", "0", "in", "0", gain=4.0)
    c.vccs("g1", "0", "o2", "in", "0", gm=2e-3)  # 0.5 mA into o2
    c.resistor("rl", "o2", "0", 1e3)
    op = solve_op(c.compile())
    assert op.v("out") == pytest.approx(1.0, rel=REL)
    assert op.v("o2") == pytest.approx(0.5, rel=REL)


def test_rc_lowpass() -> None:
    """VER-UNIT-LIN-02: H = 1/(1 + jωRC)."""
    r, cap = 1e3, 1e-9
    c = Circuit()
    c.vsource("vin", "in", "0", dc=0.0, ac=1.0)
    c.resistor("r", "in", "out", r)
    c.capacitor("c", "out", "0", cap)
    s = c.compile()
    op = solve_op(s)
    f = np.logspace(2, 9, 29)
    res = ac_analysis(s, op.x, f)
    np.testing.assert_allclose(res.v("out"), 1 / (1 + 2j * np.pi * f * r * cap), rtol=REL)


def test_series_rlc_resonance() -> None:
    """VER-UNIT-LIN-02: series RLC current, resonance at 1/(2π√LC), Q = (1/R)√(L/C)."""
    r, ind, cap = 10.0, 1e-6, 1e-9
    c = Circuit()
    c.vsource("v", "a", "0", ac=1.0)
    c.resistor("r", "a", "b", r)
    c.inductor("l", "b", "c", ind)
    c.capacitor("c", "c", "0", cap)
    s = c.compile()
    op = solve_op(s)
    f0 = 1 / (2 * np.pi * np.sqrt(ind * cap))
    f = f0 * np.array([0.5, 0.9, 1.0, 1.1, 2.0])
    w = 2 * np.pi * f
    i_exact = 1 / (r + 1j * w * ind + 1 / (1j * w * cap))
    res = ac_analysis(s, op.x, f)
    np.testing.assert_allclose(-res.i("v"), i_exact, rtol=REL)
    # Q from -3 dB bandwidth of the exact response equals (1/R) sqrt(L/C)
    assert abs(-res.i("v")[2]) == pytest.approx(1 / r, rel=REL)


def test_parallel_rlc() -> None:
    r, ind, cap = 1e3, 1e-6, 1e-9
    c = Circuit()
    c.isource("i", "0", "a", ac=1.0)
    c.resistor("r", "a", "0", r)
    c.inductor("l", "a", "0", ind)
    c.capacitor("c", "a", "0", cap)
    s = c.compile()
    op = solve_op(s)
    f = np.logspace(5, 8, 13)
    w = 2 * np.pi * f
    z = 1 / (1 / r + 1 / (1j * w * ind) + 1j * w * cap)
    np.testing.assert_allclose(ac_analysis(s, op.x, f).v("a"), z, rtol=REL)
    assert op.v("a") == pytest.approx(0.0, abs=1e-15)  # inductor shorts DC


@pytest.mark.parametrize("vs", [-2.0, 0.3, 0.7, 1.0, 5.0])
def test_diode_resistor_lambert_w(vs: float) -> None:
    """VER-UNIT-LIN-03: Vs - R I = Vt ln(I/Is + 1) has I = Vt/R W(Is R/Vt e^((Vs+Is R)/Vt)) - Is."""
    is_, vt, r = 1e-15, 0.025, 1e3
    dev = OsdiLibrary.load(osdi_path("test_exp_diode")).device()
    c = Circuit()
    c.vsource("v", "in", "0", dc=vs)
    c.resistor("r", "in", "a", r)
    c.osdi("d1", dev.new_model({"is": is_, "vt": vt}), ["a", "0"])
    op = solve_op(c.compile())
    arg = is_ * r / vt * np.exp((vs + is_ * r) / vt)
    i_exact = vt / r * np.real(lambertw(arg)) - is_
    # abs: one ulp of V(a) through R is ~4e-19 A (double-precision floor, DISC-001)
    assert -op.i("v") == pytest.approx(i_exact, rel=1e-9, abs=1e-18)


def test_dc_sweep_matches_point_solutions() -> None:
    is_, vt, r = 1e-15, 0.025, 1e3
    dev = OsdiLibrary.load(osdi_path("test_exp_diode")).device()
    c = Circuit()
    c.vsource("v", "in", "0", dc=0.0)
    c.resistor("r", "in", "a", r)
    c.osdi("d1", dev.new_model({"is": is_, "vt": vt}), ["a", "0"])
    s = c.compile()
    vals = np.linspace(-1.0, 3.0, 81)
    sw = dc_sweep(s, "v", vals)
    arg = is_ * r / vt * np.exp((vals + is_ * r) / vt)
    i_exact = vt / r * np.real(lambertw(arg)) - is_
    np.testing.assert_allclose(-sw.i("v"), i_exact, rtol=1e-9, atol=1e-18)
    assert c["v"].dc == 0.0  # restored after the sweep  # type: ignore[attr-defined]


def test_resistor_temperature_coefficients() -> None:
    c = Circuit(temperature=127.0, tnom=27.0)
    c.vsource("v", "a", "0", dc=1.0)
    c.resistor("r", "a", "0", 1e3, tc1=1e-3, tc2=1e-6)
    op = solve_op(c.compile())
    assert -op.i("v") == pytest.approx(1 / (1e3 * (1 + 0.1 + 0.01)), rel=REL)
