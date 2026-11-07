# SPDX-License-Identifier: GPL-3.0-or-later
"""RF metrics: fT, fmax by extrapolation, quality factor.

* **fT**: frequency where ``|h21| = 1``, extrapolated at -20 dB/decade from the lowest frequency at
  which ``|h21| < 20 dB`` and the local slope is -20 +- 1 dB/decade. ``method="search"``: first
  crossing of 0 dB found by interpolation instead.
* **fmax**: the same for Mason's unilateral gain ``U`` (power gain, ``fmax = f sqrt(U(f))``).

A result is ``valid`` only if the conditions of the definition are met (a reference point with the
right slope exists); otherwise the value is a best effort and is flagged.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


@dataclass(frozen=True)
class Extrapolation:
    value: float  # NaN if no estimate
    valid: bool
    method: str
    f_ref: float = float("nan")  # frequency of the reference point
    slope_db_per_dec: float = float("nan")


def _slope_db_per_dec(f: FloatArray, level_db: FloatArray, k: int, half: int = 1) -> float:
    lo, hi = max(k - half, 0), min(k + half, len(f) - 1)
    if hi == lo:
        return float("nan")
    return float((level_db[hi] - level_db[lo]) / (np.log10(f[hi]) - np.log10(f[lo])))


def unity_gain_frequency(
    freq: FloatArray,
    gain: npt.ArrayLike,
    *,
    power: bool,
    method: str = "extrapolate",
    start_db: float = 20.0,
    slope_tol: float = 1.0,
) -> Extrapolation:
    """Frequency where ``gain`` reaches 1 (0 dB). ``power`` is True for U (a power ratio)."""
    f = np.asarray(freq, float)
    g = np.abs(np.asarray(gain))
    with np.errstate(divide="ignore", invalid="ignore"):
        level = (10.0 if power else 20.0) * np.log10(np.where(g > 0, g, np.nan))
    if method == "search":
        for k in range(len(f) - 1):
            if level[k] > 0 >= level[k + 1]:
                t = level[k] / (level[k] - level[k + 1])
                lf = np.log10(f[k]) + t * (np.log10(f[k + 1]) - np.log10(f[k]))
                return Extrapolation(float(10**lf), True, "search", float(f[k]))
        return Extrapolation(float("nan"), False, "search")
    for k in range(len(f)):
        if not np.isfinite(level[k]) or level[k] >= start_db:
            continue
        s = _slope_db_per_dec(f, level, k)
        if np.isfinite(s) and abs(s + 20.0) <= slope_tol:
            return Extrapolation(
                float(f[k] * 10 ** (level[k] / 20.0)), True, "extrapolate", float(f[k]), s
            )
    ok = np.where(np.isfinite(level) & (level > 0))[0]
    if len(ok):  # no point with the right slope: best effort, flagged
        k = int(ok[-1])
        return Extrapolation(
            float(f[k] * 10 ** (level[k] / 20.0)),
            False,
            "extrapolate",
            float(f[k]),
            _slope_db_per_dec(f, level, k),
        )
    return Extrapolation(float("nan"), False, "extrapolate")


def quality_factor(y_or_z: npt.ArrayLike) -> FloatArray:
    """``Im(a)/Re(a)`` of an admittance (capacitor: Q = B/G) or impedance (inductor: Q = X/R);
    ``Re = 0`` gives infinity."""
    a = np.asarray(y_or_z, complex)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.asarray(np.where(a.real != 0, a.imag / a.real, np.inf), dtype=float)
