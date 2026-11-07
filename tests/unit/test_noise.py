# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-UNIT-NOISE-01..05 and VER-SELF-07/09: analytic noise results through the MNA engine."""

from __future__ import annotations

import numpy as np
import pytest

from pdkinspector.core.analysis.noise import (
    K_BOLTZMANN,
    T0,
    noise_parameters,
    output_noise,
    port_noise_currents,
)
from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.circuit.circuit import Circuit
from pdkinspector.core.osdi.library import OsdiLibrary

from ..conftest import osdi_path

KB = K_BOLTZMANN
Q = 1.602176634e-19


@pytest.mark.parametrize("temp", [-40.0, 27.0, 125.0])
def test_resistor_thermal_noise(temp: float) -> None:
    """VER-UNIT-NOISE-01: S_v = 4kTR at the circuit temperature."""
    r = 2.2e3
    c = Circuit(temperature=temp)
    c.resistor("r1", "a", "0", r)
    s = c.compile()
    op = solve_op(s)
    res = output_noise(s, op.x, [1e3, 1e6], "a")
    expect = 4 * KB * (temp + 273.15) * r
    np.testing.assert_allclose(res.total, expect, rtol=1e-9)
    assert res.sources[0].label == "r1.thermal"


def test_kt_over_c() -> None:
    """VER-UNIT-NOISE-02: integrated output noise of an RC low-pass is kT/C, independent of R."""
    for r in (1e2, 1e5):
        cap = 1e-12
        c = Circuit()
        c.resistor("r", "in", "out", r)
        c.vsource("vin", "in", "0", dc=0.0)
        c.capacitor("c", "out", "0", cap)
        s = c.compile()
        op = solve_op(s)
        fc = 1 / (2 * np.pi * r * cap)
        f = np.logspace(np.log10(fc) - 5, np.log10(fc) + 6, 4000)
        res = output_noise(s, op.x, f, "out")
        kt_c = KB * (27 + 273.15) / cap
        assert res.integrated() == pytest.approx(kt_c, rel=2e-3)


def test_diode_shot_noise_and_contributions() -> None:
    """VER-UNIT-NOISE-03: forward-biased diode, S_i = 2qI at high frequency of the flicker."""
    dev = OsdiLibrary.load(osdi_path("diode")).device()
    c = Circuit()
    c.vsource("vd", "a", "0", dc=0.6)
    c.osdi("d1", dev.new_model({}), ["a", "0"])
    s = c.compile()
    op = solve_op(s)
    i_d = -op.i("vd")
    res = output_noise(s, op.x, [1e9], "a")  # voltage source shorts the output: no noise
    assert res.total[0] == pytest.approx(0.0, abs=1e-30)
    pn = port_noise_currents(s, op.x, [1e6], ["vd"])
    shot = pn.CY[0, 0, 0].real
    assert shot == pytest.approx(2 * Q * i_d, rel=0.1)  # + series-resistance thermal noise


def attenuator(loss_db: float) -> tuple[Circuit, float]:
    """Matched 50 ohm pi attenuator; returns (circuit, loss as a ratio)."""
    L = 10 ** (loss_db / 10)
    z0 = 50.0
    k = np.sqrt(L)
    r_series = z0 * (L - 1) / (2 * k)
    r_shunt = z0 * (k + 1) / (k - 1)
    c = Circuit(temperature=T0 - 273.15)
    c.vsource("p1", "in", "0", dc=0.0, ac=1.0)
    c.vsource("p2", "out", "0", dc=0.0)
    c.resistor("rs", "in", "out", r_series)
    c.resistor("r1", "in", "0", r_shunt)
    c.resistor("r2", "out", "0", r_shunt)
    return c, L


def test_matched_attenuator_noise_figure() -> None:
    """VER-UNIT-NOISE-04 / VER-SELF-09: F = L at T0 for a matched resistive attenuator."""
    c, L = attenuator(6.0)
    s = c.compile()
    op = solve_op(s)
    f = np.array([1e6, 1e9])
    pn = port_noise_currents(s, op.x, f, ["p1", "p2"])
    par = noise_parameters(pn.Y, pn.CY, f)
    np.testing.assert_allclose(par.noise_factor(1 / 50.0), L, rtol=1e-6)
    # a passive device at T0 has NFmin <= its loss with the matched source and NFmin >= 1
    assert np.all(par.Fmin >= 1.0)
    assert np.all(par.Fmin <= L * (1 + 1e-9))


def test_twiss_bosma_passive() -> None:
    """VER-SELF-07: C_Y = 4kT Re(Y) (one-sided) for a passive network at any temperature."""
    c, _ = attenuator(10.0)
    c.temperature = 100.0
    s = c.compile()
    op = solve_op(s)
    f = [1e3, 1e8]
    pn = port_noise_currents(s, op.x, f, ["p1", "p2"])
    for k in range(len(f)):
        herm = 0.5 * (pn.Y[k] + pn.Y[k].conj().T)
        np.testing.assert_allclose(pn.CY[k], 4 * KB * (100 + 273.15) * herm, rtol=1e-9, atol=1e-30)


def test_noisy_series_resistor_amplifier() -> None:
    """VER-UNIT-NOISE-05: R in front of an ideal transconductor: Rn = R T/T0, Fmin = 1, Yopt = 0.

    Input-referred noise is a series voltage source of 4kTR; no noise current, so the correlation
    admittance vanishes and F = 1 + Rn |Ys|² / Gs.
    """
    r, cin, gm = 100.0, 1e-12, 20e-3
    temp = 60.0
    c = Circuit(temperature=temp)
    c.vsource("p1", "in", "0", dc=0.0, ac=1.0)
    c.vsource("p2", "out", "0", dc=0.0)
    c.resistor("rs", "in", "x", r)
    c.capacitor("cx", "x", "0", cin)
    c.vccs("g1", "out", "0", "x", "0", gm=gm)
    s = c.compile()
    op = solve_op(s)
    f = np.logspace(6, 10, 5)
    pn = port_noise_currents(s, op.x, f, ["p1", "p2"])
    par = noise_parameters(pn.Y, pn.CY, f)
    np.testing.assert_allclose(par.Rn, r * (temp + 273.15) / T0, rtol=1e-9)
    np.testing.assert_allclose(par.Fmin, 1.0, atol=1e-9)
    np.testing.assert_allclose(np.abs(par.Yopt), 0.0, atol=1e-12)
    ys = 1 / 50.0 + 0.003j
    expect = 1 + par.Rn * abs(ys) ** 2 / ys.real
    np.testing.assert_allclose(par.noise_factor(ys), expect, rtol=1e-9)


def test_noise_parameters_with_correlation() -> None:
    """Closed form with a parallel noisy admittance and a series noisy resistor.

    Series Rs (thermal, temperature T0) then shunt Rp to ground at the amplifier input node:
    both noises are fully correlated through the same node; compare with F computed directly
    from the definition F = 1 + (noise added by the two-port)/(source noise).
    """
    rs, rp, gm = 30.0, 400.0, 15e-3
    c = Circuit(temperature=T0 - 273.15)
    c.vsource("p1", "in", "0", dc=0.0, ac=1.0)
    c.vsource("p2", "out", "0", dc=0.0)
    c.resistor("rs", "in", "x", rs)
    c.resistor("rp", "x", "0", rp)
    c.vccs("g1", "out", "0", "x", "0", gm=gm)
    s = c.compile()
    op = solve_op(s)
    f = np.array([1e6])
    pn = port_noise_currents(s, op.x, f, ["p1", "p2"])
    par = noise_parameters(pn.Y, pn.CY, f)
    for gsv in (1 / 50.0, 1 / 200.0):
        # direct: F = (total output noise)/(output noise caused by the source resistance)
        rsrc = 1.0 / gsv
        # add the source resistance explicitly to the circuit and use its own contribution
        c2 = Circuit(temperature=T0 - 273.15)
        c2.vsource("p2", "out", "0", dc=0.0)
        c2.resistor("rsrc", "in", "0", rsrc)
        c2.resistor("rs", "in", "x", rs)
        c2.resistor("rp", "x", "0", rp)
        c2.vccs("g1", "out", "0", "x", "0", gm=gm)
        s2 = c2.compile()
        op2 = solve_op(s2)
        pn2 = port_noise_currents(s2, op2.x, f, ["p2"])
        tot = pn2.CY[0, 0, 0].real
        src_part = next(
            pn2.contributions[0, k, 0] for k, e in enumerate(pn2.sources) if e.element == "rsrc"
        )
        F_direct = tot / src_part
        assert par.noise_factor(gsv)[0] == pytest.approx(F_direct, rel=1e-9)
