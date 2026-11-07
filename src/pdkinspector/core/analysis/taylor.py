# SPDX-License-Identifier: GPL-3.0-or-later
"""Weakly nonlinear (Taylor) analysis (P7-1, FR-ANA-05).

For a drive voltage ``v`` at one port (all other ports held at their DC voltage, i.e. AC-shorted;
internal nodes follow the drive) the output port current is expanded around the bias ``v0``:

    i(v0 + dv) = i0 + a1 dv + a2 dv^2 + a3 dv^3 + ...,     a_n = (1/n!) d^n i / dv^n.

The first derivative is the exact small-signal admittance ``Y_oi(v)`` of the linearised circuit
(complex at a given frequency: quasi-static in the amplitude, i.e. the reactive part is the
derivative of the charge at the same frequency). Higher coefficients come from central finite
differences of ``Y`` with Richardson extrapolation (``h`` and ``h/2``); only one differentiation
is taken numerically, which is why a3 reaches 1e-4 relative accuracy while the current itself
would not.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

ComplexArray = npt.NDArray[np.complex128]


@dataclass(frozen=True)
class TaylorCoefficients:
    """``a1, a2, a3`` (complex) per output, drive voltage ``v0`` and step used."""

    v0: float
    h: float
    a1: ComplexArray
    a2: ComplexArray
    a3: ComplexArray

    def hd2(self, amplitude: float) -> ComplexArray:
        """|2nd harmonic| / |fundamental| for a drive of peak ``amplitude``."""
        return np.asarray(np.abs(self.a2) * amplitude / (2 * np.abs(self.a1)))

    def hd3(self, amplitude: float) -> ComplexArray:
        return np.asarray(np.abs(self.a3) * amplitude**2 / (4 * np.abs(self.a1)))

    def im3(self, amplitude: float) -> ComplexArray:
        """IM3 / fundamental for two tones of equal peak ``amplitude`` each."""
        return np.asarray(3 * np.abs(self.a3) * amplitude**2 / (4 * np.abs(self.a1)))

    def vip3(self) -> ComplexArray:
        """Input-referred third-order intercept (peak voltage)."""
        with np.errstate(divide="ignore"):
            return np.asarray(np.sqrt(4 * np.abs(self.a1) / (3 * np.abs(self.a3))))

    def vip2(self) -> ComplexArray:
        with np.errstate(divide="ignore"):
            return np.asarray(np.abs(self.a1) / np.abs(self.a2))


YFunction = Callable[[float], ComplexArray]


def taylor_coefficients(y_of_v: YFunction, v0: float, h: float) -> TaylorCoefficients:
    """Coefficients from ``y_of_v(v)``: the admittance(s) ``dI_o/dv`` at drive voltage ``v``.

    ``y_of_v`` returns an array over outputs (or a scalar). Five evaluations
    (``v0``, ``v0 +- h``, ``v0 +- h/2``) and one Richardson step for each derivative.
    """

    def y(v: float) -> ComplexArray:
        return np.atleast_1d(np.asarray(y_of_v(v), dtype=complex))

    y0 = y(v0)
    yp, ym = y(v0 + h), y(v0 - h)
    yp2, ym2 = y(v0 + h / 2), y(v0 - h / 2)
    d1_h = (yp - ym) / (2 * h)
    d1_h2 = (yp2 - ym2) / h
    d1 = (4 * d1_h2 - d1_h) / 3
    d2_h = (yp - 2 * y0 + ym) / h**2
    d2_h2 = (yp2 - 2 * y0 + ym2) / (h / 2) ** 2
    d2 = (4 * d2_h2 - d2_h) / 3
    return TaylorCoefficients(v0, h, y0, d1 / 2.0, d2 / 6.0)
