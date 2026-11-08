# SPDX-License-Identifier: GPL-3.0-or-later
"""DC operating point and DC sweeps (P2-2).

Newton-Raphson with damping of voltage updates and a backtracking line search on the row-scaled
residual. On failure: gmin stepping (shunt conductance on all voltage unknowns, relaxed to zero),
then source stepping. Convergence requires small updates *and* small residuals.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from ..circuit.system import Evaluation, System
from ..linalg import solve

FloatArray = npt.NDArray[np.float64]


class ConvergenceError(RuntimeError):
    pass


@dataclass
class Tolerances:
    reltol: float = 1e-9
    vntol: float = 1e-12  # V (and K, dimensionless implicit unknowns)
    abstol: float = 1e-15  # A
    vmax_step: float = 0.5  # V per Newton iteration on voltage unknowns
    max_iter: int = 200
    max_homotopy_steps: int = 300  # continuation steps (gmin / source stepping) before giving up


@dataclass
class OpResult:
    system: System
    x: FloatArray
    iterations: int
    method: str
    residual: FloatArray = field(repr=False, default_factory=lambda: np.zeros(0))

    def v(self, node: str) -> float:
        return float(self.x[self.system.index(node)])

    def i(self, element: str) -> float:
        """Branch current of a V source / inductor / VCVS (flowing from p through it to n)."""
        return float(self.x[self.system.branch(element)])

    def opvars(self) -> dict[str, dict[str, object]]:
        return self.system.opvars(self.x)


def _abs_tol(system: System, tol: Tolerances) -> FloatArray:
    return np.where(system.unknown_kind == "A", tol.abstol, tol.vntol)


def newton(
    system: System,
    x0: FloatArray,
    tol: Tolerances,
    source_scale: float = 1.0,
    gshunt: float = 0.0,
    limiting: bool = False,
) -> tuple[FloatArray, int, Evaluation]:
    """Damped Newton with line search. Raises :class:`ConvergenceError`."""
    x = np.array(x0, dtype=float)
    atol = _abs_tol(system, tol)
    vmask = system.unknown_kind == "V"
    ev = system.eval(x, "dc", source_scale, gshunt, limiting, init_lim=limiting, with_q=False)
    if limiting:
        system.accept_states()
    good = 0
    for it in range(1, tol.max_iter + 1):
        f, J = ev.f, ev.G
        if not (np.all(np.isfinite(f)) and np.all(np.isfinite(J))):
            raise ConvergenceError("non-finite residual or Jacobian")
        try:
            dx = np.asarray(-solve(J, f), dtype=float)
        except (np.linalg.LinAlgError, ValueError) as exc:
            raise ConvergenceError("singular Jacobian") from exc
        if not np.all(np.isfinite(dx)):
            raise ConvergenceError("non-finite Newton update")
        step = np.max(np.abs(dx[vmask]), initial=0.0)
        if step > tol.vmax_step:
            dx *= tol.vmax_step / step
        upd_tol = tol.reltol * np.abs(x) + atol
        converging = bool(np.all(np.abs(dx) <= 1e3 * upd_tol))
        row_scale = 1.0 / np.maximum(np.abs(J).max(axis=1), 1e-300)
        m0 = float(np.linalg.norm(f * row_scale))
        alpha = 1.0
        while True:
            xt = x + alpha * dx
            evt = system.eval(xt, "dc", source_scale, gshunt, limiting, with_q=False)
            ok = np.all(np.isfinite(evt.f))
            if ok and (
                converging
                or limiting
                or float(np.linalg.norm(evt.f * row_scale)) <= (1 - 1e-4 * alpha) * m0
                or alpha < 1e-3
            ):
                break
            alpha *= 0.5
            if alpha < 1e-6:
                raise ConvergenceError("line search failed")
        x, ev = xt, evt
        if limiting:
            system.accept_states()
        small = alpha == 1.0 and np.all(np.abs(dx) <= upd_tol) and not ev.limited
        if small:
            # residual check: |f| small against the size of the row's contributions
            contrib = np.abs(ev.G) @ np.abs(x) + np.abs(ev.f)
            res_ok = np.all(np.abs(ev.f) <= tol.reltol * contrib + 10 * atol_res(system, tol))
            good = good + 1 if res_ok else 0
            if good >= 2:
                return x, it, ev
        else:
            good = 0
    raise ConvergenceError(f"no convergence in {tol.max_iter} iterations")


def atol_res(system: System, tol: Tolerances) -> FloatArray:
    """Absolute residual tolerance per row: KCL rows in A, branch/implicit rows in V."""
    return np.where(np.isin(system.unknown_kind, ["A", "?"]), tol.vntol, tol.abstol)


def solve_op(
    system: System,
    x0: FloatArray | None = None,
    tol: Tolerances | None = None,
    limiting: bool = False,
) -> OpResult:
    """Operating point: Newton, then gmin stepping, then source stepping. Without the models'
    junction limiting (``$limit``) requested, a failed Newton is first retried with it (cheap;
    the sky130 11 V NPN driven by a base current converges only that way, the homotopies
    without limiting take half a minute to give up), and if the homotopies fail as well the
    whole chain is repeated with limiting."""
    try:
        return _solve_op(system, x0, tol, limiting)
    except ConvergenceError:
        if limiting:
            raise
    res = _solve_op(system, x0, tol, True)
    res.method += " with limiting"
    return res


def _solve_op(
    system: System, x0: FloatArray | None, tol: Tolerances | None, limiting: bool
) -> OpResult:
    tol = tol or Tolerances()
    x = np.zeros(system.n) if x0 is None else np.array(x0, dtype=float)
    try:
        xs, it, ev = newton(system, x, tol, limiting=limiting)
        return OpResult(system, xs, it, "newton", ev.f)
    except ConvergenceError:
        pass
    if not limiting:
        try:
            xs, it, ev = newton(system, x, tol, limiting=True)
            return OpResult(system, xs, it, "newton with limiting", ev.f)
        except ConvergenceError:
            pass
    # gmin stepping
    try:
        xs, it = _gmin_stepping(system, x, tol, limiting)
        xs, it2, ev = newton(system, xs, tol, limiting=limiting)
        return OpResult(system, xs, it + it2, "gmin stepping", ev.f)
    except ConvergenceError:
        pass
    # source stepping
    xs, it = _source_stepping(system, tol, limiting)
    xs, it2, ev = newton(system, xs, tol, limiting=limiting)
    return OpResult(system, xs, it + it2, "source stepping", ev.f)


def _gmin_stepping(
    system: System, x: FloatArray, tol: Tolerances, limiting: bool
) -> tuple[FloatArray, int]:
    total = 0
    g = 1e-2
    x, it, _ = newton(system, x, tol, gshunt=g, limiting=limiting)
    total += it
    factor = 10.0
    steps = 0
    while g > 1e-15:
        steps += 1
        if steps > tol.max_homotopy_steps:
            raise ConvergenceError("gmin stepping: too many steps")
        gn = g / factor
        try:
            xn, it, _ = newton(system, x, tol, gshunt=gn, limiting=limiting)
        except ConvergenceError:
            factor = np.sqrt(factor)
            if factor < 1.001:
                raise
            continue
        x, g = xn, gn
        total += it
        factor = min(factor * 2.0, 100.0)
    return x, total


def _source_stepping(system: System, tol: Tolerances, limiting: bool) -> tuple[FloatArray, int]:
    x = np.zeros(system.n)
    x, total, _ = newton(system, x, tol, source_scale=0.0, limiting=limiting)
    lam, dlam = 0.0, 0.1
    steps = 0
    while lam < 1.0:
        steps += 1
        if steps > tol.max_homotopy_steps:
            raise ConvergenceError("source stepping: too many steps")
        nxt = min(1.0, lam + dlam)
        try:
            xn, it, _ = newton(system, x, tol, source_scale=nxt, limiting=limiting)
        except ConvergenceError:
            dlam *= 0.25
            if dlam < 1e-7:
                raise
            continue
        x, lam = xn, nxt
        total += it
        dlam = min(0.5, 2.0 * dlam)
    return x, total


@dataclass
class SweepResult:
    values: FloatArray
    x: FloatArray  # [point, unknown]
    system: System

    def v(self, node: str) -> FloatArray:
        return np.asarray(self.x[:, self.system.index(node)])

    def i(self, element: str) -> FloatArray:
        return np.asarray(self.x[:, self.system.branch(element)])


def dc_sweep(
    system: System,
    source: str,
    values: Sequence[float] | FloatArray,
    tol: Tolerances | None = None,
    limiting: bool = False,
) -> SweepResult:
    """Sweep the DC value of ``source`` with continuation (linear extrapolation of the guess)."""
    tol = tol or Tolerances()
    vals = np.asarray(values, dtype=float)
    el = system.circuit[source]
    original = float(el.dc)  # type: ignore[attr-defined]
    out = np.zeros((len(vals), system.n))
    try:
        prev: list[tuple[float, FloatArray]] = []
        for k, v in enumerate(vals):
            guess = None
            if len(prev) == 2:
                (v0, x0), (v1, x1) = prev
                guess = x1 + (x1 - x0) * ((v - v1) / (v1 - v0)) if v1 != v0 else x1
            elif len(prev) == 1:
                guess = prev[0][1]
            out[k], needed = _sweep_point(system, source, prev, v, guess, tol, limiting)
            limiting = limiting or needed  # once a point needed $limit, keep it for the rest
            prev = [*prev[-1:], (v, out[k])]
    finally:
        system.set_dc(source, original)
    return SweepResult(vals, out, system)


def _sweep_point(
    system: System,
    source: str,
    prev: list[tuple[float, FloatArray]],
    v: float,
    guess: FloatArray | None,
    tol: Tolerances,
    limiting: bool,
) -> tuple[FloatArray, bool]:
    """Solution at ``v`` and whether it needed junction limiting that ``limiting`` did not ask
    for."""
    system.set_dc(source, v)
    if guess is not None:
        try:
            return newton(system, guess, tol, limiting=limiting)[0], False
        except ConvergenceError:
            pass
    if prev:
        # step halving from the last converged point
        v_last, x_last = prev[-1]
        steps = 2
        while steps <= 1024:
            try:
                x = x_last
                for s in range(1, steps + 1):
                    system.set_dc(source, v_last + (v - v_last) * s / steps)
                    x = newton(system, x, tol, limiting=limiting)[0]
                return x, False
            except ConvergenceError:
                steps *= 2
        system.set_dc(source, v)
    op = solve_op(system, tol=tol, limiting=limiting)
    return op.x, "with limiting" in op.method
