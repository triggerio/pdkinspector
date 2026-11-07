# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-UNIT-2P-01..03: two-port parameters and gain metrics."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pdkinspector.core import twoport as tp
from pdkinspector.core.analysis.ac import port_admittance
from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.circuit.circuit import Circuit

REL = 1e-10


def two_port_bench(build) -> np.ndarray:  # type: ignore[no-untyped-def]
    c = Circuit()
    c.vsource("p1", "1", "0")
    c.vsource("p2", "2", "0")
    build(c)
    s = c.compile()
    op = solve_op(s)
    return port_admittance(s, op.x, [1e6], ["p1", "p2"])[0]


def test_series_impedance() -> None:
    """VER-UNIT-2P-01: series element Z: Y = [[1, -1], [-1, 1]] / Z, ABCD = [[1, Z], [0, 1]]."""
    z = 75.0
    Y = two_port_bench(lambda c: c.resistor("r", "1", "2", z))
    np.testing.assert_allclose(Y, np.array([[1, -1], [-1, 1]]) / z, rtol=REL)
    np.testing.assert_allclose(tp.y2abcd(Y), [[1, z], [0, 1]], rtol=REL, atol=1e-15)


def test_shunt_admittance_abcd() -> None:
    """Shunt element Y between the through line and ground: ABCD = [[1, 0], [Y, 1]].

    A shunt element alone has singular Y parameters; it is tested in cascade with a series R.
    """
    r_series, r_shunt = 10.0, 200.0

    def build(c: Circuit) -> None:
        c.resistor("rs", "1", "x", r_series)
        c.resistor("rp", "x", "0", r_shunt)
        c.vcvs("buf", "2b", "0", "x", "0", 1.0)  # unused helper node keeps topology simple
        c.resistor("rt", "x", "2", 1e-3)

    Y = two_port_bench(build)
    T = tp.y2abcd(Y)
    expect = (
        np.array([[1, r_series], [0, 1]])
        @ np.array([[1, 0], [1 / r_shunt, 1]])
        @ np.array([[1, 1e-3], [0, 1]])
    )
    np.testing.assert_allclose(T, expect, rtol=1e-9, atol=1e-12)


def test_pi_and_t_networks() -> None:
    ya, yb, yc = 1 / 100.0, 1 / 50.0, 1 / 200.0  # pi: shunt a at port 1, series b, shunt c

    def pi(c: Circuit) -> None:
        c.resistor("ra", "1", "0", 1 / ya)
        c.resistor("rb", "1", "2", 1 / yb)
        c.resistor("rc", "2", "0", 1 / yc)

    np.testing.assert_allclose(two_port_bench(pi), [[ya + yb, -yb], [-yb, yc + yb]], rtol=REL)
    za, zb, zc = 10.0, 40.0, 20.0  # T: series a, shunt b, series c

    def tee(c: Circuit) -> None:
        c.resistor("ra", "1", "m", za)
        c.resistor("rb", "m", "0", zb)
        c.resistor("rc", "m", "2", zc)

    Z = tp.y2z(two_port_bench(tee))
    np.testing.assert_allclose(Z, [[za + zb, zb], [zb, zc + zb]], rtol=REL)


complex_entry = st.complex_numbers(
    min_magnitude=0.05, max_magnitude=20.0, allow_nan=False, allow_infinity=False
)


@settings(max_examples=200, deadline=None)
@given(st.lists(complex_entry, min_size=4, max_size=4), st.floats(10.0, 200.0))
def test_conversion_roundtrips(entries: list[complex], z0: float) -> None:
    """VER-UNIT-2P-02: Y -> Z/S/H/ABCD -> Y is the identity to rounding."""
    Y = np.array(entries, dtype=complex).reshape(2, 2) * 1e-2
    # stay away from singular conversions
    if (
        abs(np.linalg.det(Y)) < 1e-6
        or abs(Y[0, 0]) < 1e-3
        or abs(Y[1, 0]) < 1e-3
        or np.linalg.cond(np.eye(2) + Y * z0) > 1e6
    ):
        return
    scale = np.max(np.abs(Y))
    for back in (
        tp.z2y(tp.y2z(Y)),
        tp.h2y(tp.y2h(Y)),
        tp.abcd2y(tp.y2abcd(Y)),
        tp.s2y(tp.y2s(Y, z0), z0),
        tp.z2y(tp.s2z(tp.z2s(tp.y2z(Y), z0), z0)),
    ):
        assert np.max(np.abs(back - Y)) <= 1e-8 * scale


def test_s_parameters_of_matched_and_open() -> None:
    z0 = 50.0
    # 50-ohm series resistor between two 50-ohm ports: S11 = S22 = 1/3, S21 = 2/3
    Y = np.array([[1, -1], [-1, 1]]) / 50.0
    np.testing.assert_allclose(tp.y2s(Y, z0), [[1 / 3, 2 / 3], [2 / 3, 1 / 3]], rtol=1e-12)


def unilateral_y(f: np.ndarray, gm: float, cgs: float, rg: float, go: float) -> np.ndarray:
    w = 2 * np.pi * f
    d = 1 + 1j * w * rg * cgs
    Y = np.zeros((len(f), 2, 2), dtype=complex)
    Y[:, 0, 0] = 1j * w * cgs / d
    Y[:, 1, 0] = gm / d
    Y[:, 1, 1] = go
    return Y


def test_ideal_unilateral_transistor() -> None:
    """VER-UNIT-2P-03: VCCS with Cgs, Rg, go: fT = gm/(2πCgs), fmax = fT / (2 sqrt(Rg go))."""
    gm, cgs, rg, go = 50e-3, 100e-15, 20.0, 2e-3

    def build(c: Circuit) -> None:
        c.resistor("rg", "1", "gi", rg)
        c.capacitor("cgs", "gi", "0", cgs)
        c.vccs("gm", "2", "0", "gi", "0", gm)
        c.resistor("ro", "2", "0", 1 / go)

    c = Circuit()
    c.vsource("p1", "1", "0")
    c.vsource("p2", "2", "0")
    build(c)
    s = c.compile()
    op = solve_op(s)
    ft = gm / (2 * np.pi * cgs)
    fmax = ft / (2 * np.sqrt(rg * go))
    f = np.array([1e8, 1e9, ft, fmax])
    Y = port_admittance(s, op.x, f, ["p1", "p2"])
    np.testing.assert_allclose(Y, unilateral_y(f, gm, cgs, rg, go), rtol=1e-9, atol=1e-18)
    assert abs(tp.h21(Y[2])) == pytest.approx(1.0, rel=1e-9)
    assert tp.mason_u(Y[3]) == pytest.approx(1.0, rel=1e-9)
    # U of a unilateral device: |y21|^2 / (4 Re y11 Re y22)
    u = tp.mason_u(Y[0])
    assert u == pytest.approx(
        abs(Y[0, 1, 0]) ** 2 / (4 * Y[0, 0, 0].real * Y[0, 1, 1].real), rel=1e-12
    )


def test_rollett_k_and_mag() -> None:
    # passive reciprocal attenuator (pi of resistors): K > 1 and MAG = loss^-1 < 1
    Y = np.array([[1 / 100 + 1 / 50, -1 / 50], [-1 / 50, 1 / 100 + 1 / 50]], dtype=complex)
    k = tp.rollett_k(Y)
    gain, is_mag = tp.max_gain(Y)
    assert k > 1 and bool(is_mag)
    assert 0 < gain < 1
    # MSG for a potentially unstable device
    Y2 = np.array([[1e-3 + 1e-2j, -1e-4j], [5e-2, 1e-3]], dtype=complex)
    g2, m2 = tp.max_gain(Y2)
    if not m2:
        assert g2 == pytest.approx(abs(Y2[1, 0] / Y2[0, 1]))
