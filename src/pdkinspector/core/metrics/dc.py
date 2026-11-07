# SPDX-License-Identifier: GPL-3.0-or-later
"""DC metrics: threshold voltage (two methods), gm/Id, Early voltage, coefficients.

Definitions (SPEC 4.5):

* **Vth, constant current**: the gate voltage where ``Id = Icrit * W/L`` (default ``Icrit`` 100 nA),
  interpolated linearly in ``log Id`` between the two surrounding points.
* **Vth, maximum gm**: the tangent of the ``Id(Vgs)`` curve at its point of maximum gm is
  extrapolated to ``Id = 0``; ``Vth = Vg* - Id(Vg*)/gm_max - Vds/2``. Meant for ``Vds`` = 50 mV.
* **Early voltage**: ``Ic(Vce) = Ic0 (1 + Vce/VA)`` fitted over a window; ``VA = intercept/slope``.

All functions work with the physical signs of the sweep: PMOS curves (negative ``Vgs`` and ``Id``)
are handled by taking magnitudes where a magnitude is meant.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


def derivative(x: FloatArray, y: FloatArray) -> FloatArray:
    """dy/dx by central differences (second-order, non-uniform grids allowed)."""
    return np.asarray(np.gradient(np.asarray(y, float), np.asarray(x, float), edge_order=2))


def vth_constant_current(
    vgs: FloatArray, ids: FloatArray, icrit: float, w_over_l: float = 1.0
) -> float:
    """Gate-source voltage where ``|Id| = icrit * w_over_l``; NaN if the curve never crosses it.

    Works for NMOS (sweep upwards) and PMOS (sweep towards more negative ``Vgs``): the crossing is
    searched along increasing ``|Vgs|``."""
    target = icrit * w_over_l
    v = np.asarray(vgs, float)
    i = np.abs(np.asarray(ids, float))
    order = np.argsort(np.abs(v))
    v, i = v[order], i[order]
    ok = i > 0
    v, i = v[ok], i[ok]
    for k in range(len(v) - 1):
        if i[k] < target <= i[k + 1]:
            lo, hi = np.log(i[k]), np.log(i[k + 1])
            t = (np.log(target) - lo) / (hi - lo)
            return float(v[k] + t * (v[k + 1] - v[k]))
    return float("nan")


def vth_max_gm(vgs: FloatArray, ids: FloatArray, vds: float = 0.0) -> tuple[float, float]:
    """``(Vth, gm_max)`` by tangent extrapolation at the maximum-gm point.

    ``vds`` is the (signed) drain-source voltage; ``gm_max`` is a magnitude. NaN if the curve is
    flat."""
    v = np.asarray(vgs, float)
    i = np.asarray(ids, float)
    gm = derivative(v, i)
    k = int(np.argmax(np.abs(gm)))
    gmax = float(abs(gm[k]))
    if gmax <= 0:
        return float("nan"), 0.0
    return float(v[k] - i[k] / gm[k] - vds / 2.0), gmax


def gm_over_id(vgs: FloatArray, ids: FloatArray) -> tuple[FloatArray, FloatArray]:
    """``gm/Id`` and ``|Id|`` along the sweep (points with ``Id == 0`` give NaN)."""
    i = np.abs(np.asarray(ids, float))
    gm = np.abs(derivative(vgs, np.asarray(ids, float)))
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.where(i > 0, gm / i, np.nan)
    return ratio, i


def early_voltage(
    vce: FloatArray, ic: FloatArray, window: tuple[float, float] | None = None
) -> tuple[float, float]:
    """``(VA, Ic0)`` from a straight-line fit of ``Ic(Vce)`` over ``window`` (default: upper
    half of the sweep). ``VA`` is infinite for a flat curve."""
    v = np.asarray(vce, float)
    i = np.asarray(ic, float)
    if window is None:
        window = (v[0] + 0.5 * (v[-1] - v[0]), v[-1])
    m = (v >= window[0]) & (v <= window[1])
    if m.sum() < 2:
        raise ValueError("Early-voltage window contains fewer than two points")
    slope, intercept = np.polyfit(v[m], i[m], 1)
    span = float(v[m].max() - v[m].min())
    if abs(slope) * span <= 1e-9 * abs(intercept):  # flat: no Early effect
        return float("inf"), float(intercept)
    return float(intercept / slope), float(intercept)


def poly_coefficients(x: FloatArray, r: FloatArray, x0: float = 0.0) -> tuple[float, float, float]:
    """``R = R0 (1 + c1 (x-x0) + c2 (x-x0)^2)``: returns ``(R0, c1, c2)`` (TC1/TC2 or VC1/VC2)."""
    xs = np.asarray(x, float) - x0
    c2, c1, c0 = np.polyfit(xs, np.asarray(r, float), 2)
    if c0 == 0:
        raise ValueError("zero value at the reference point")
    return float(c0), float(c1 / c0), float(c2 / c0)
