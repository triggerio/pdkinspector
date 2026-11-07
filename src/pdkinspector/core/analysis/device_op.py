# SPDX-License-Identifier: GPL-3.0-or-later
"""Operating point of a single OSDI instance with ideal voltages on all connected terminals.

The internal unknowns (internal nodes, thermal nodes, branch flows) are solved with a damped
Newton iteration. This is the "device without circuit" evaluation used by the OSDI verification
(VER-OSDI-01...04) and by the Taylor analysis. Terminal small-signal admittances follow from the
Schur complement of the local Jacobian.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import numpy.typing as npt

from ..linalg import Factorization, solve
from ..osdi.instance import OsdiInstance
from ..osdi.library import OsdiError

FloatArray = npt.NDArray[np.float64]
ComplexArray = npt.NDArray[np.complex128]
AnyArray = npt.NDArray[Any]


class ConvergenceError(OsdiError):
    pass


@dataclass
class DeviceOperatingPoint:
    v_terminals: FloatArray
    x: FloatArray  # all local unknowns
    i_terminals: FloatArray  # current flowing into the device at each connected terminal
    q_terminals: FloatArray  # charge at each connected terminal
    G: FloatArray  # local resistive Jacobian
    C: FloatArray  # local reactive Jacobian
    iterations: int
    opvars: dict[str, float | int | str] = field(default_factory=dict)

    @property
    def nc(self) -> int:
        return len(self.v_terminals)

    def y_matrix(self, omega: float) -> AnyArray:
        """Terminal admittance matrix Y(jω) (internal unknowns eliminated)."""
        J = self.G + 1j * omega * self.C
        nc = self.nc
        if J.shape[0] == nc:
            return J.copy()
        Jtt, Jti = J[:nc, :nc], J[:nc, nc:]
        Jit, Jii = J[nc:, :nc], J[nc:, nc:]
        return Jtt - Jti @ solve(Jii, Jit)

    def dc_conductance(self) -> FloatArray:
        return self.y_matrix(0.0).real

    def capacitance(self) -> AnyArray:
        """Terminal capacitance matrix dQ/dV in the quasi-static limit (ω → 0)."""
        nc = self.nc
        if self.G.shape[0] == nc:
            return self.C.copy()
        # d/dω of Y at ω=0: C_tt - C_ti Gii^-1 Git - Gti Gii^-1 Cit + Gti Gii^-1 Cii Gii^-1 Git
        G, C = self.G, self.C
        Gii_inv_Git = Factorization(G[nc:, nc:]).solve(G[nc:, :nc])
        Gti_Gii_inv = Factorization(G[nc:, nc:].T).solve(G[:nc, nc:].T).T
        return (
            C[:nc, :nc]
            - C[:nc, nc:] @ Gii_inv_Git
            - Gti_Gii_inv @ C[nc:, :nc]
            + Gti_Gii_inv @ C[nc:, nc:] @ Gii_inv_Git
        )


def solve_device(
    inst: OsdiInstance,
    v_terminals: Sequence[float] | FloatArray,
    x0: FloatArray | None = None,
    max_iter: int = 300,
    vmax_step: float = 0.3,
    reltol: float = 1e-12,
    vabstol: float = 1e-15,
    with_opvars: bool = True,
) -> DeviceOperatingPoint:
    """Solve the internal unknowns of ``inst`` for the given terminal voltages.

    ``vmax_step`` limits the Newton update of electrical potentials (V) per iteration. On failure
    the terminal voltages are ramped from the initial guess (source stepping).
    """
    vt = np.asarray(v_terminals, dtype=float)
    nc = inst.num_connected
    if vt.shape != (nc,):
        raise ValueError(f"expected {nc} terminal voltages, got {vt.shape}")
    n = inst.n
    damp_mask = np.zeros(n, dtype=bool)
    for i, nm in enumerate(inst.unknown_names):
        if i >= nc and not inst.unknown_is_flow[i]:
            info = inst.device.nodes[inst.device.node_index(nm)]
            damp_mask[i] = info.units == "V"
    x = np.zeros(n) if x0 is None else np.array(x0, dtype=float)
    x[:nc] = vt
    try:
        x, it = _newton(inst, x, nc, damp_mask, max_iter, vmax_step, reltol, vabstol)
    except ConvergenceError:
        x, it = _source_stepping(inst, vt, nc, damp_mask, max_iter, vmax_step, reltol, vabstol)
    # DC quantities (currents, op-vars) from a DC evaluation ...
    inst.eval(x, inst.DC_FLAGS)
    f = inst.residual_resist()
    op: dict[str, float | int | str] = inst.opvars() if with_opvars else {}
    # ... small-signal Jacobians and charges from an AC evaluation at the same point.
    inst.eval(x, inst.AC_FLAGS)
    q = inst.residual_react()
    G = inst.jacobian_resist()
    C = inst.jacobian_react()
    return DeviceOperatingPoint(
        v_terminals=vt.copy(),
        x=x.copy(),
        i_terminals=f[:nc].copy(),
        q_terminals=q[:nc].copy(),
        G=G,
        C=C,
        iterations=it,
        opvars=op,
    )


def _source_stepping(
    inst: OsdiInstance,
    vt: FloatArray,
    nc: int,
    damp_mask: npt.NDArray[np.bool_],
    max_iter: int,
    vmax_step: float,
    reltol: float,
    vabstol: float,
) -> tuple[FloatArray, int]:
    """Continuation from the all-zero state (zero bias) to the target terminal voltages.

    Like a SPICE start: one Newton solve from x = 0 at zero bias, then the terminal voltages are
    ramped with adaptive step size, each step starting from the previous solution.
    """
    x = np.zeros(inst.n)
    x, it = _newton(inst, x, nc, damp_mask, max_iter, vmax_step, reltol, vabstol)
    lam, dlam = 0.0, 0.1
    while lam < 1.0:
        nxt = min(1.0, lam + dlam)
        xt = x.copy()
        xt[:nc] = vt * nxt
        try:
            xt, itk = _newton(inst, xt, nc, damp_mask, max_iter, vmax_step, reltol, vabstol)
        except ConvergenceError:
            dlam *= 0.25
            if dlam < 1e-6:
                raise
            continue
        it += itk
        x, lam = xt, nxt
        dlam = min(0.5, dlam * 2.0)
    return x, it


def _eval_internal(
    inst: OsdiInstance, x: FloatArray, nc: int
) -> tuple[FloatArray, FloatArray] | None:
    inst.eval(x, inst.DC_FLAGS)
    r = inst.residual_resist()[nc:]
    J = inst.jacobian_resist()[nc:, nc:]
    if not (np.all(np.isfinite(r)) and np.all(np.isfinite(J))):
        return None
    return r, J


def _merit(r: FloatArray, row_scale: FloatArray) -> float:
    return float(np.linalg.norm(r * row_scale))


def _newton(
    inst: OsdiInstance,
    x: FloatArray,
    nc: int,
    damp_mask: npt.NDArray[np.bool_],
    max_iter: int,
    vmax_step: float,
    reltol: float,
    vabstol: float,
) -> tuple[FloatArray, int]:
    """Damped Newton on the internal unknowns with backtracking line search.

    The merit function is the residual norm with rows scaled by their largest Jacobian entry,
    i.e. an estimate of the remaining update in unknown units; this makes rows with different
    units (currents, charges, implicit equations) comparable.
    """
    n = inst.n
    if n == nc:
        return x, 0
    x = x.copy()
    ev = _eval_internal(inst, x, nc)
    if ev is None:
        raise ConvergenceError(f"{inst.device.name}: non-finite residual/Jacobian at start")
    r, J = ev
    small_steps = 0
    for it in range(1, max_iter + 1):
        row_scale = 1.0 / np.maximum(np.abs(J).max(axis=1), 1e-300)
        try:
            dx = np.asarray(-solve(J, r), dtype=float)
        except (np.linalg.LinAlgError, ValueError) as exc:
            raise ConvergenceError(f"{inst.device.name}: singular internal Jacobian") from exc
        if not np.all(np.isfinite(dx)):
            raise ConvergenceError(f"{inst.device.name}: non-finite Newton update")
        step = np.max(np.abs(dx[damp_mask[nc:]]), initial=0.0)
        if step > vmax_step:
            dx *= vmax_step / step
        tol = reltol * np.maximum(np.abs(x[nc:]), 1e-3) + vabstol
        converging = bool(np.all(np.abs(dx) <= 1e3 * tol))
        m0 = _merit(r, row_scale)
        alpha = 1.0
        for _ in range(30):
            xt = x.copy()
            xt[nc:] += alpha * dx
            ev = _eval_internal(inst, xt, nc)
            if ev is not None and (
                converging or _merit(ev[0], row_scale) <= (1.0 - 1e-4 * alpha) * m0 or alpha < 1e-3
            ):
                break
            alpha *= 0.5
        else:
            raise ConvergenceError(f"{inst.device.name}: line search failed")
        if ev is None:
            raise ConvergenceError(f"{inst.device.name}: non-finite residual/Jacobian")
        x = xt
        r, J = ev
        tol = reltol * np.maximum(np.abs(x[nc:]), 1e-3) + vabstol
        if alpha == 1.0 and np.all(np.abs(dx) <= tol):
            small_steps += 1
            if small_steps >= 2:
                return x, it
        else:
            small_steps = 0
    raise ConvergenceError(f"{inst.device.name}: Newton did not converge in {max_iter} iterations")
