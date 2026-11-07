# SPDX-License-Identifier: GPL-3.0-or-later
"""Two-port (and N-port) parameter conversions and gain metrics.

All functions accept arrays of shape (..., 2, 2) (or (..., N, N) where meaningful) and
broadcast over leading dimensions, e.g. frequency.

References: Pozar, *Microwave Engineering*, 4th ed., Table 4.2 (conversions);
S. J. Mason, "Power gain in feedback amplifier", IRE Trans. Circuit Theory, 1954 (U);
J. M. Rollett, "Stability and power-gain invariants of linear twoports", IRE Trans. Circuit
Theory, 1962 (K, MAG/MSG).
"""

from __future__ import annotations

from typing import Any

import numpy as np
import numpy.typing as npt

Array = npt.NDArray[Any]


def _c(M: npt.ArrayLike) -> Array:
    return np.asarray(M, dtype=complex)


def _det2(M: Array) -> Array:
    return M[..., 0, 0] * M[..., 1, 1] - M[..., 0, 1] * M[..., 1, 0]


def _build(a: Array, b: Array, c: Array, d: Array) -> Array:
    out = np.empty((*np.shape(a), 2, 2), dtype=complex)
    out[..., 0, 0] = a
    out[..., 0, 1] = b
    out[..., 1, 0] = c
    out[..., 1, 1] = d
    return out


# --- Y <-> Z ------------------------------------------------------------------------------------
def y2z(Y: npt.ArrayLike) -> Array:
    return np.linalg.inv(_c(Y))


def z2y(Z: npt.ArrayLike) -> Array:
    return np.linalg.inv(_c(Z))


# --- Y <-> H (hybrid) ---------------------------------------------------------------------------
def y2h(Y: npt.ArrayLike) -> Array:
    Y = _c(Y)
    y11 = Y[..., 0, 0]
    return _build(1 / y11, -Y[..., 0, 1] / y11, Y[..., 1, 0] / y11, _det2(Y) / y11)


def h2y(H: npt.ArrayLike) -> Array:
    H = _c(H)
    h11 = H[..., 0, 0]
    return _build(1 / h11, -H[..., 0, 1] / h11, H[..., 1, 0] / h11, _det2(H) / h11)


# --- Y <-> ABCD (chain) -------------------------------------------------------------------------
def y2abcd(Y: npt.ArrayLike) -> Array:
    Y = _c(Y)
    y21 = Y[..., 1, 0]
    return _build(-Y[..., 1, 1] / y21, -1 / y21, -_det2(Y) / y21, -Y[..., 0, 0] / y21)


def abcd2y(T: npt.ArrayLike) -> Array:
    T = _c(T)
    b = T[..., 0, 1]
    return _build(T[..., 1, 1] / b, -_det2(T) / b, -1 / b, T[..., 0, 0] / b)


# --- Y <-> S (real reference impedances) ---------------------------------------------------------
def _sqrt_z0(z0: float | npt.ArrayLike, n: int) -> Array:
    z = np.broadcast_to(np.asarray(z0, dtype=float), (n,))
    if np.any(z <= 0):
        raise ValueError("reference impedances must be real and positive")
    return np.sqrt(z)


def y2s(Y: npt.ArrayLike, z0: float | npt.ArrayLike = 50.0) -> Array:
    """S = (I - y)(I + y)^-1 with the normalized admittance y = sqrt(z0) Y sqrt(z0)."""
    Y = _c(Y)
    n = Y.shape[-1]
    r = _sqrt_z0(z0, n)
    y = Y * r[:, None] * r[None, :]
    eye = np.eye(n)
    return (eye - y) @ np.linalg.inv(eye + y)


def s2y(S: npt.ArrayLike, z0: float | npt.ArrayLike = 50.0) -> Array:
    S = _c(S)
    n = S.shape[-1]
    r = _sqrt_z0(z0, n)
    eye = np.eye(n)
    y = (eye - S) @ np.linalg.inv(eye + S)
    return y / (r[:, None] * r[None, :])


def z2s(Z: npt.ArrayLike, z0: float | npt.ArrayLike = 50.0) -> Array:
    return y2s(z2y(Z), z0)


def s2z(S: npt.ArrayLike, z0: float | npt.ArrayLike = 50.0) -> Array:
    return y2z(s2y(S, z0))


# --- metrics ------------------------------------------------------------------------------------
def h21(Y: npt.ArrayLike) -> Array:
    """Short-circuit current gain h21 = y21 / y11."""
    Y = _c(Y)
    return Y[..., 1, 0] / Y[..., 0, 0]


def mason_u(Y: npt.ArrayLike) -> Array:
    """Mason's unilateral power gain U (invariant under lossless reciprocal embedding)."""
    Y = _c(Y)
    num = np.abs(Y[..., 1, 0] - Y[..., 0, 1]) ** 2
    den = 4 * (Y[..., 0, 0].real * Y[..., 1, 1].real - Y[..., 0, 1].real * Y[..., 1, 0].real)
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.asarray(num / den)  # inf for a unilateral two-port


def rollett_k(Y: npt.ArrayLike) -> Array:
    """Rollett stability factor K (from Y parameters)."""
    Y = _c(Y)
    p = Y[..., 0, 1] * Y[..., 1, 0]
    return np.asarray((2 * Y[..., 0, 0].real * Y[..., 1, 1].real - p.real) / np.abs(p))


def max_gain(Y: npt.ArrayLike) -> tuple[Array, Array]:
    """Maximum available gain where K >= 1, maximum stable gain |y21/y12| elsewhere.

    Returns (gain, is_mag) where ``is_mag`` marks the unconditionally stable points.
    """
    Y = _c(Y)
    k = rollett_k(Y)
    msg = np.abs(Y[..., 1, 0] / Y[..., 0, 1])
    stable = k >= 1.0
    root = np.sqrt(np.maximum(k * k - 1.0, 0.0))
    mag = msg * (k - root)
    return np.where(stable, mag, msg), stable


def db(x: npt.ArrayLike, power: bool = True) -> Array:
    """10 log10 for power quantities, 20 log10 for amplitude quantities."""
    a = np.abs(np.asarray(x))
    return np.asarray((10.0 if power else 20.0) * np.log10(a))
