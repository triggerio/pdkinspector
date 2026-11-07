# SPDX-License-Identifier: GPL-3.0-or-later
"""Metric definitions against analytic data (method A)."""

from __future__ import annotations

import numpy as np
import pytest

from pdkinspector.core.metrics.dc import (
    derivative,
    early_voltage,
    gm_over_id,
    poly_coefficients,
    vth_constant_current,
    vth_max_gm,
)
from pdkinspector.core.metrics.rf import quality_factor, unity_gain_frequency

VT = 0.025852  # thermal voltage near 300 K


def test_derivative_of_a_polynomial_is_exact() -> None:
    x = np.linspace(0, 2, 41)
    assert np.allclose(derivative(x, x**3), 3 * x**2, atol=1e-2)
    assert np.allclose(derivative(x, 2 * x + 1), 2.0)
    xn = np.sort(np.random.default_rng(1).uniform(0, 1, 50))  # non-uniform grid
    assert np.allclose(derivative(xn, xn**2), 2 * xn, atol=0.1)


def test_vth_constant_current_is_exact_for_an_exponential() -> None:
    vg = np.linspace(0, 1, 101)
    n, i0, vth = 1.3, 1e-9, 0.45
    i = i0 * np.exp((vg - vth) / (n * VT))
    icrit = 1e-7
    expect = vth + n * VT * np.log(icrit / i0)
    assert vth_constant_current(vg, i, icrit) == pytest.approx(expect, abs=1e-12)
    # W/L scales the criterion
    assert vth_constant_current(vg, i, icrit / 4, 4.0) == pytest.approx(expect, abs=1e-12)
    assert np.isnan(vth_constant_current(vg, i, 1e3))  # never reached


def test_vth_constant_current_pmos_uses_increasing_magnitude() -> None:
    vg = -np.linspace(0, 1, 101)
    i = -1e-9 * np.exp((-vg - 0.4) / (1.3 * VT))
    v = vth_constant_current(vg, i, 1e-7)
    assert v < 0 and abs(v) == pytest.approx(0.4 + 1.3 * VT * np.log(100), abs=1e-12)


def test_vth_max_gm_is_exact_in_the_linear_region() -> None:
    """Id = k (Vgs - Vth) Vds - k Vds^2/2: the tangent meets Id = 0 at Vth + Vds/2."""
    vg = np.linspace(0.3, 1.5, 241)
    k, vth, vds = 2e-3, 0.5, 0.05
    i = np.where(vg > vth + vds / 2, k * vds * (vg - vth - vds / 2), 0.0)
    got, gmax = vth_max_gm(vg, i, vds)
    assert got == pytest.approx(vth, abs=2e-3)
    assert gmax == pytest.approx(k * vds, rel=1e-6)


def test_gm_over_id_of_an_exponential() -> None:
    vg = np.linspace(0, 0.6, 601)
    n = 1.4
    i = 1e-9 * np.exp(vg / (n * VT))
    ratio, i_abs = gm_over_id(vg, i)
    assert np.allclose(ratio[2:-2], 1 / (n * VT), rtol=1e-3)
    assert np.allclose(i_abs, i)
    r0, _ = gm_over_id(np.array([0.0, 1.0, 2.0]), np.array([0.0, 0.0, 0.0]))
    assert np.isnan(r0).all()  # no current: undefined, not zero


def test_early_voltage_from_a_straight_line() -> None:
    vce = np.linspace(0, 5, 51)
    i = 1e-3 * (1 + vce / 80.0)
    va, ic0 = early_voltage(vce, i)
    assert va == pytest.approx(80.0, rel=1e-9) and ic0 == pytest.approx(1e-3, rel=1e-9)
    assert np.isinf(early_voltage(vce, np.full_like(vce, 1e-3))[0])
    with pytest.raises(ValueError):
        early_voltage(vce, i, window=(10, 11))


def test_polynomial_coefficients() -> None:
    t = np.linspace(-40, 125, 12)
    r = 1000 * (1 + 2e-3 * (t - 27) + 1.5e-6 * (t - 27) ** 2)
    r0, c1, c2 = poly_coefficients(t, r, 27.0)
    assert r0 == pytest.approx(1000.0, rel=1e-12)
    assert c1 == pytest.approx(2e-3, rel=1e-9) and c2 == pytest.approx(1.5e-6, rel=1e-7)


def _single_pole(f: np.ndarray, beta0: float, fb: float) -> np.ndarray:
    return beta0 / (1 + 1j * f / fb)


def test_ft_extrapolation_of_a_single_pole_gain() -> None:
    f = np.logspace(6, 12, 241)
    beta0, fb = 100.0, 1e8
    h21 = _single_pole(f, beta0, fb)
    ext = unity_gain_frequency(f, h21, power=False)
    assert ext.valid and ext.method == "extrapolate"
    assert ext.value == pytest.approx(beta0 * fb, rel=0.01)  # gain-bandwidth product
    assert ext.slope_db_per_dec == pytest.approx(-20.0, abs=1.0)
    assert ext.f_ref >= 9 * fb  # reference point in the -20 dB/dec region below 20 dB
    direct = unity_gain_frequency(f, h21, power=False, method="search")
    assert direct.value == pytest.approx(fb * np.sqrt(beta0**2 - 1), rel=1e-3)


def test_fmax_of_a_power_gain_with_minus_20_db_per_decade() -> None:
    f = np.logspace(8, 12, 161)
    u = (3e10 / f) ** 2  # power gain falling 20 dB/decade, U = 1 at 30 GHz
    ext = unity_gain_frequency(f, u, power=True)
    assert ext.valid and ext.value == pytest.approx(3e10, rel=1e-3)


def test_result_is_flagged_when_the_definition_cannot_be_met() -> None:
    f = np.logspace(6, 9, 61)
    flat = np.full_like(f, 50.0)  # never falls below 20 dB, never reaches 0 dB
    ext = unity_gain_frequency(f, flat, power=False)
    assert (not ext.valid and np.isnan(ext.value)) or not ext.valid
    shallow = 100.0 * (1e6 / f) ** 0.2  # slope -4 dB/dec: below 20 dB but wrong slope
    assert not unity_gain_frequency(f, shallow, power=False).valid
    assert np.isnan(unity_gain_frequency(f, flat, power=False, method="search").value)


def test_quality_factor() -> None:
    y = np.array([1e-3 + 1e-2j, 1e-3 + 0j, 1e-2 + 1e-3j])
    q = quality_factor(y)
    assert q[0] == pytest.approx(10.0) and q[2] == pytest.approx(0.1)
    assert q[1] == 0.0
    assert np.isinf(quality_factor(np.array([0.0 + 1j]))[0])


# --- linearity metrics ----------------------------------------------------------------------
def test_intercept_of_ideal_cubic() -> None:
    """VER-UNIT-NL-06: IIP3 = sqrt(4 a1 / (3 a3)) from lines with the right slopes."""
    from pdkinspector.core.metrics.lin import compression_point, db20, extrapolated_intercept

    a1, a3 = 2e-3, -5e-3
    amp = np.logspace(-3, -1, 21)
    fund = a1 * amp  # the 3/4 a3 A^3 correction is below 0.01 dB here
    im3 = 0.75 * abs(a3) * amp**3
    ic = extrapolated_intercept(db20(amp), db20(fund), db20(im3), window_db=10.0)
    assert ic.valid and abs(ic.slope_fund - 1) < 1e-9 and abs(ic.slope_product - 3) < 1e-9
    assert 10 ** (ic.input_db / 20) == pytest.approx(np.sqrt(4 * a1 / (3 * abs(a3))), rel=1e-9)
    a = np.logspace(-2, 0, 41)
    out = a1 * a + 0.75 * a3 * a**3
    x1, _, found = compression_point(db20(a), db20(out))
    assert found
    ref = np.sqrt(abs((10 ** (-1 / 20) - 1) * a1 / (0.75 * a3)))
    assert 10 ** (x1 / 20) == pytest.approx(ref, rel=0.02)
