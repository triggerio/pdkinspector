# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-UNIT-NL-01..04: harmonic balance against closed-form spectra of the test devices."""

from __future__ import annotations

import itertools

import numpy as np
import pytest
from scipy.special import iv

from pdkinspector.core.analysis.hb import Drive, HarmonicBalance, HbSpec
from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.circuit.circuit import Circuit
from pdkinspector.core.osdi.library import OsdiLibrary

from ..conftest import osdi_path


def one_port(device: str, params: dict[str, float], dc: float = 0.0):  # type: ignore[no-untyped-def]
    dev = OsdiLibrary.load(osdi_path(device)).device()
    c = Circuit()
    c.vsource("vs", "p", "0", dc=dc, ac=1.0)
    c.osdi("d1", dev.new_model(params), ["p", "0"])
    system = c.compile()
    return system, solve_op(system).x


def current(sol, k):  # type: ignore[no-untyped-def]
    """Phasor of the current delivered by the source into the device."""
    return -sol.phasor("i(vs)", k)


A1, A2, A3 = 2e-3, 5e-4, 3e-4


def test_polynomial_conductance_single_tone() -> None:
    """VER-UNIT-NL-01: DC a2A²/2, fundamental a1A + ¾a3A³, 2nd a2A²/2, 3rd a3A³/4."""
    system, x0 = one_port("test_poly_g", {"a1": A1, "a2": A2, "a3": A3})
    amp = 0.8
    spec = HbSpec((1e6,), (3,))
    (sol,) = HarmonicBalance(system, spec, x0).solve([Drive("vs", 0, amp)])
    assert current(sol, (0,)).real == pytest.approx(A2 * amp**2 / 2, rel=1e-8)
    assert current(sol, (1,)) == pytest.approx(A1 * amp + 0.75 * A3 * amp**3, rel=1e-8)
    assert current(sol, (2,)) == pytest.approx(A2 * amp**2 / 2, rel=1e-8)
    assert current(sol, (3,)) == pytest.approx(A3 * amp**3 / 4, rel=1e-8)


def test_polynomial_conductance_two_tone() -> None:
    """VER-UNIT-NL-02: IM3 ¾a3A³, fundamental a1A + 9/4 a3A³, IM2 a2A²."""
    system, x0 = one_port("test_poly_g", {"a1": A1, "a2": A2, "a3": A3})
    amp = 0.5
    spec = HbSpec((1.0e6, 1.1e6), (3, 3), truncation="diamond")
    drives = [Drive("vs", 0, amp), Drive("vs", 1, amp)]
    (sol,) = HarmonicBalance(system, spec, x0).solve(drives)
    assert abs(current(sol, (1, 0))) == pytest.approx(A1 * amp + 2.25 * A3 * amp**3, rel=1e-8)
    assert abs(current(sol, (0, 1))) == pytest.approx(A1 * amp + 2.25 * A3 * amp**3, rel=1e-8)
    assert abs(current(sol, (2, -1))) == pytest.approx(0.75 * A3 * amp**3, rel=1e-8)
    assert abs(current(sol, (1, -1))) == pytest.approx(A2 * amp**2, rel=1e-8)
    assert abs(current(sol, (1, 1))) == pytest.approx(A2 * amp**2, rel=1e-8)


def test_exponential_diode_harmonics_follow_bessel() -> None:
    """VER-UNIT-NL-03: n-th harmonic 2 Is e^(V0/Vt) I_n(A/Vt); infinite spectrum, K = 24."""
    is_, vt, v0, amp = 1e-15, 0.025, 0.55, 0.06
    system, x0 = one_port("test_exp_diode", {"is": is_, "vt": vt}, dc=v0)
    spec = HbSpec((1e6,), (24,), oversample=4)
    (sol,) = HarmonicBalance(system, spec, x0).solve([Drive("vs", 0, amp)], [1.0])
    x = amp / vt
    ref0 = is_ * (np.exp(v0 / vt) * iv(0, x) - 1.0)
    assert current(sol, (0,)).real == pytest.approx(ref0, rel=1e-7)
    for n in range(1, 8):
        ref = 2 * is_ * np.exp(v0 / vt) * iv(n, x)
        assert current(sol, (n,)) == pytest.approx(ref, rel=1e-6), n


def test_nonlinear_capacitor_harmonics() -> None:
    """VER-UNIT-NL-04: harmonic currents are jnω times the charge harmonics."""
    c1, c2, c3 = 1e-12, 4e-13, 2e-13
    system, x0 = one_port("test_poly_q", {"c1": c1, "c2": c2, "c3": c3})
    amp, f = 0.9, 2e8
    spec = HbSpec((f,), (3,))
    (sol,) = HarmonicBalance(system, spec, x0).solve([Drive("vs", 0, amp)])
    w = 2 * np.pi * f
    q = {1: c1 * amp + 0.75 * c3 * amp**3, 2: c2 * amp**2 / 2, 3: c3 * amp**3 / 4}
    for n, qn in q.items():
        assert current(sol, (n,)) == pytest.approx(1j * n * w * qn, rel=1e-8), n
    assert current(sol, (0,)).real == pytest.approx(0.0, abs=1e-18)


def test_power_continuation_reaches_large_drive() -> None:
    """The diode driven hard converges along a scale sweep (and the sweep is monotonic)."""
    system, x0 = one_port("test_exp_diode", {}, dc=0.4)  # 0.4 V + 0.3 V peak: ~mA
    spec = HbSpec((1e6,), (12,), oversample=4)
    sols = HarmonicBalance(system, spec, x0).solve(
        [Drive("vs", 0, 0.3)], [0.01, 0.1, 0.3, 0.6, 1.0]
    )
    dc = [current(s, (0,)).real for s in sols]
    assert all(b > a for a, b in itertools.pairwise(dc))  # rectification grows


def y_of_v_factory(device: str, params: dict[str, float]):  # type: ignore[no-untyped-def]
    from pdkinspector.core.analysis.ac import port_admittance

    system, _ = one_port(device, params)

    def y(v: float):  # type: ignore[no-untyped-def]
        system.set_dc("vs", v)
        x = solve_op(system).x
        return port_admittance(system, x, [1e3], ["vs"])[0, 0, 0]

    return y


def test_taylor_coefficients_polynomial_and_exponential() -> None:
    """VER-UNIT-NL-05: a1..a3 exact for the polynomial, Richardson error small for the diode."""
    from pdkinspector.core.analysis.taylor import taylor_coefficients

    y = y_of_v_factory("test_poly_g", {"a1": A1, "a2": A2, "a3": A3})
    t = taylor_coefficients(y, 0.3, 0.05)
    assert t.a1[0].real == pytest.approx(A1 + 2 * A2 * 0.3 + 3 * A3 * 0.09, rel=1e-9)
    assert t.a2[0].real == pytest.approx(A2 + 3 * A3 * 0.3, rel=1e-6)
    assert t.a3[0].real == pytest.approx(A3, rel=1e-6)
    is_, vt, v0 = 1e-15, 0.025, 0.5
    yd = y_of_v_factory("test_exp_diode", {"is": is_, "vt": vt})
    td = taylor_coefficients(yd, v0, 0.002)
    g = is_ * np.exp(v0 / vt) / vt
    assert td.a1[0].real == pytest.approx(g, rel=1e-6)
    assert td.a2[0].real == pytest.approx(g / (2 * vt), rel=1e-6)
    assert td.a3[0].real == pytest.approx(g / (6 * vt**2), rel=1e-4)


def test_taylor_iip3_matches_harmonic_balance() -> None:
    """VER-SELF-12 in miniature: HB-extrapolated IIP3 equals sqrt(4|a1|/(3|a3|))."""
    from pdkinspector.core.analysis.taylor import taylor_coefficients
    from pdkinspector.core.metrics.lin import db20, extrapolated_intercept

    y = y_of_v_factory("test_exp_diode", {})
    v0 = 0.45
    t = taylor_coefficients(y, v0, 0.004)
    system, x0 = one_port("test_exp_diode", {}, dc=v0)
    spec = HbSpec((1e5, 1.1e5), (4, 4), truncation="diamond")
    hb = HarmonicBalance(system, spec, x0)
    amps = np.array([2e-4, 4e-4, 8e-4, 1.6e-3, 3.2e-3])
    fund, im3 = [], []
    guess = None
    for a in amps:
        (sol,) = hb.solve([Drive("vs", 0, a), Drive("vs", 1, a)], guess=guess)
        fund.append(abs(current(sol, (1, 0))))
        im3.append(abs(current(sol, (2, -1))))
    ic = extrapolated_intercept(db20(amps), db20(fund), db20(im3), window_db=10.0, tolerance=0.1)
    assert ic.valid
    assert abs(ic.input_db - db20(t.vip3()[0])) < 0.2  # dB, VER-SELF-12 gate


def test_linear_start_and_amplitude_predictor_need_few_iterations() -> None:
    """Newton starts from the small-signal response (not from zero phasors) and a follow-up
    amplitude from the scaled previous solution: a strongly driven exponential converges in a
    handful of iterations (it took ~100 from DC for a BJT before, see docs/validation/phase7.md)."""
    system, x0 = one_port("test_exp_diode", {}, dc=0.55)
    hb = HarmonicBalance(system, HbSpec((1e6,), (7,)), x0)
    (a,) = hb.solve([Drive("vs", 0, 0.05)])
    (b,) = hb.solve([Drive("vs", 0, 0.08)], guess=a)
    assert a.iterations <= 8 and b.iterations <= 6
    guess = hb.linear_guess([Drive("vs", 0, 0.05)])
    assert abs(guess[1, system.index("p")]) == pytest.approx(0.05, rel=1e-6)  # source node
    assert not np.any(guess[2:])  # only the driven fundamental
    # the predicted and the cold-started solution agree
    (c,) = HarmonicBalance(system, HbSpec((1e6,), (7,)), x0).solve([Drive("vs", 0, 0.08)])
    assert current(b, (1,)) == pytest.approx(current(c, (1,)), rel=1e-6)
