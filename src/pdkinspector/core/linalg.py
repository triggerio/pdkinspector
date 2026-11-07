# SPDX-License-Identifier: GPL-3.0-or-later
"""Dense linear solves for circuit matrices.

Circuit Jacobians mix conductances from ~1e-12 S (gmin) to ~1e3 S (shorted parasitics), and the
small-signal quantities of interest are often small differences of large numbers (e.g. a terminal
admittance of a device in cut-off after eliminating its series resistances). Plain LU then loses
several digits. :func:`solve` therefore equilibrates rows and columns with powers of two (exact
scaling) and applies iterative refinement.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt
import scipy.linalg as sla

Array = npt.NDArray[Any]


def _pow2(x: npt.NDArray[np.float64]) -> npt.NDArray[np.float64]:
    out = np.ones_like(x)
    nz = x > 0
    out[nz] = np.exp2(-np.round(np.log2(x[nz])))
    return out


class Factorization:
    """Equilibrated LU factorization of a square matrix with refined solves."""

    def __init__(self, A: Array, refine: int = 2) -> None:
        A = np.asarray(A)
        if A.ndim != 2 or A.shape[0] != A.shape[1]:
            raise ValueError("square matrix required")
        absA = np.abs(A)
        r = _pow2(absA.max(axis=1))
        c = _pow2((absA * r[:, None]).max(axis=0))
        self.A = A
        self.r = r
        self.c = c
        self.refine = refine
        self.lu = sla.lu_factor(A * r[:, None] * c[None, :], check_finite=True)

    def solve(self, B: Array) -> Array:
        B = np.asarray(B)
        vec = B.ndim == 1
        Bm = B[:, None] if vec else B
        rr = self.r[:, None]
        cc = self.c[:, None]
        X = cc * sla.lu_solve(self.lu, rr * Bm, check_finite=False)
        for _ in range(self.refine):
            R = Bm - self.A @ X
            X = X + cc * sla.lu_solve(self.lu, rr * R, check_finite=False)
        return X[:, 0] if vec else X


def solve(A: Array, B: Array, refine: int = 2) -> Array:
    return Factorization(A, refine).solve(B)
