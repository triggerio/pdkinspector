# SPDX-License-Identifier: GPL-3.0-or-later
"""Linearity metrics from power sweeps (FR-ANA-06/07, SPEC 5).

All inputs are in dB (20 log10 of peak amplitudes, or dBm); slopes are in dB/dB.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Intercept:
    """Result of an intercept-point extrapolation."""

    input_db: float  # input level of the intercept
    output_db: float  # output level of the intercept
    slope_fund: float  # measured slopes in the window (ideal 1 and n)
    slope_product: float
    valid: bool  # slopes within tolerance of the ideal ones
    points: int  # number of points in the window


def fit_slope(x: FloatArray, y: FloatArray) -> tuple[float, float]:
    """Least-squares line ``y = s x + c``; returns ``(s, c)``."""
    s, c = np.polyfit(x, y, 1)
    return float(s), float(c)


def extrapolated_intercept(
    x_db: FloatArray,
    fund_db: FloatArray,
    product_db: FloatArray,
    order: int = 3,
    window_db: float = 10.0,
    tolerance: float = 0.1,
) -> Intercept:
    """Intercept of the fundamental (slope 1) and an ``order``-th order product (slope ``order``).

    The window is the lowest ``window_db`` of the sweep; the lines are fitted with *fixed* ideal
    slopes through the mean of the window (a free fit is only used to report/check the slopes), so
    the extrapolation is well defined even for a short window. ``valid`` is false if a measured
    slope deviates by more than ``tolerance`` dB/dB from the ideal one.
    """
    x = np.asarray(x_db, dtype=float)
    f_all = np.asarray(fund_db, dtype=float)
    p_all = np.asarray(product_db, dtype=float)
    ok = np.isfinite(f_all) & np.isfinite(p_all) & np.isfinite(x)
    x, f, p = x[ok], f_all[ok], p_all[ok]
    sel = x <= x.min() + window_db
    if sel.sum() < 2:
        sel = np.zeros(len(x), dtype=bool)
        sel[: min(3, len(x))] = True
    xs, fs, ps = x[sel], f[sel], p[sel]
    s1, _ = fit_slope(xs, fs) if len(xs) > 1 else (1.0, 0.0)
    sn, _ = fit_slope(xs, ps) if len(xs) > 1 else (float(order), 0.0)
    c1 = float(np.mean(fs - xs))  # fundamental: y = x + c1
    cn = float(np.mean(ps - order * xs))  # product: y = n x + cn
    x_i = (c1 - cn) / (order - 1)
    valid = abs(s1 - 1.0) <= tolerance and abs(sn - order) <= tolerance
    return Intercept(float(x_i), float(x_i + c1), s1, sn, bool(valid), int(sel.sum()))


def compression_point(
    x_db: FloatArray, y_db: FloatArray, compression_db: float = 1.0, ref_points: int = 3
) -> tuple[float, float, bool]:
    """Input level at which the gain is ``compression_db`` below its small-signal value.

    The small-signal gain is the mean of ``y - x`` at the ``ref_points`` lowest levels. Returns
    ``(input_db, output_db, found)``; the crossing is interpolated linearly in the gain.
    """
    x = np.asarray(x_db, dtype=float)
    y = np.asarray(y_db, dtype=float)
    order = np.argsort(x)
    x, y = x[order], y[order]
    gain = y - x
    g0 = float(np.mean(gain[:ref_points]))
    drop = g0 - gain
    idx = np.nonzero(drop >= compression_db)[0]
    if len(idx) == 0:
        return float("nan"), float("nan"), False
    k = int(idx[0])
    if k == 0:
        return float(x[0]), float(y[0]), True
    t = (compression_db - drop[k - 1]) / (drop[k] - drop[k - 1])
    xi = x[k - 1] + t * (x[k] - x[k - 1])
    return float(xi), float(xi + g0 - compression_db), True


def db20(a: npt.ArrayLike) -> FloatArray:
    """20 log10 of an amplitude (floors at -400 dB)."""
    return np.asarray(20 * np.log10(np.maximum(np.abs(np.asarray(a)), 1e-20)))
