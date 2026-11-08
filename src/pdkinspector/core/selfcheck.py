# SPDX-License-Identifier: GPL-3.0-or-later
"""Internal consistency checks (method D, VER-SELF-01…06).

They need no reference simulator and run at runtime: a failing check puts a warning on the plot.
Each function returns a :class:`~.results.Check`; ``limit`` is the pass criterion of the item.

* VER-SELF-01 KCL: the terminal currents of the device sum to zero.
* VER-SELF-02 charge conservation: rows and columns of the admittance matrix (conductance and
  capacitance) of all terminals sum to zero.
* VER-SELF-03 AC at low frequency equals the DC derivative.
* VER-SELF-04 scaling: ``m = 2`` doubles currents and admittances.
* VER-SELF-05 MOS symmetry: swapping drain and source reverses the drain current.
* VER-SELF-06 passives: reciprocity ``Y12 = Y21`` and passivity ``eig(Y + Y^H) >= 0``.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from .analysis.ac import port_admittance
from .analysis.op import solve_op
from .results import Check
from .session import DeviceUnderTest


def _all_roles(dut: DeviceUnderTest) -> list[str]:
    return [r for r in dut.roles if r not in dut.OPEN_ROLES]


def terminal_currents(dut: DeviceUnderTest, bias: dict[str, float]) -> dict[str, float]:
    """DC terminal currents *into* the device at every role (ideal voltage sources)."""
    ckt, sources = dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    return {r: -float(op.x[system.branch(s)]) for r, s in sources.items()}


def check_kcl(dut: DeviceUnderTest, bias: dict[str, float], limit: float = 1e-9) -> Check:
    """VER-SELF-01: sum of terminal currents relative to the largest one."""
    cur = terminal_currents(dut, bias)
    big = max(abs(c) for c in cur.values()) or 1.0
    value = abs(sum(cur.values())) / big
    msg = "terminal currents sum to zero"
    if value > limit:
        from .circuit.circuit import GROUND

        ckt, sources = dut.circuit(bias)
        own = {s.lower() for s in sources.values()}
        grounded = [
            el.name
            for el in ckt.elements.values()
            if GROUND in el.nodes and not el.name.lower().startswith("v_") and el.name not in own
        ]
        if grounded:
            msg += (
                f" ({', '.join(grounded[:3])} inside the device connects to ground, e.g. a "
                "substrate terminal the instance line leaves out: that current is not counted)"
            )
    return Check("VER-SELF-01", value <= limit, value, limit, msg)


def admittance_matrix(
    dut: DeviceUnderTest, bias: dict[str, float], freq: float, roles: Sequence[str] | None = None
) -> tuple[np.ndarray, list[str]]:
    """Y at ``freq`` over ``roles`` (default: every driven terminal)."""
    roles = list(roles or _all_roles(dut))
    ckt, sources = dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    Y = port_admittance(system, op.x, [freq], [sources[r] for r in roles])[0]
    return Y, roles


def check_charge_conservation(
    dut: DeviceUnderTest, bias: dict[str, float], freq: float = 1e6, limit: float = 1e-6
) -> Check:
    """VER-SELF-02: rows and columns of Y (all terminals) sum to zero, relative to max |Y|."""
    Y, _ = admittance_matrix(dut, bias, freq)
    big = float(np.abs(Y).max()) or 1.0
    value = max(float(np.abs(Y.sum(axis=0)).max()), float(np.abs(Y.sum(axis=1)).max())) / big
    return Check("VER-SELF-02", value <= limit, value, limit, "rows/columns of Y sum to zero")


def check_ac_vs_dc(
    dut: DeviceUnderTest,
    bias: dict[str, float],
    out_role: str,
    in_role: str,
    step: float = 1e-3,
    limit: float = 1e-4,
) -> Check:
    """VER-SELF-03: ``Re Y_out,in`` at 1 Hz equals ``dI_out/dV_in`` from DC central differences
    (Richardson-extrapolated with two step sizes)."""
    Y, _ = admittance_matrix(dut, bias, 1.0, [in_role, out_role])
    y_ac = float(Y[1, 0].real)

    def deriv(h: float) -> float:
        lo = terminal_currents(dut, {**bias, in_role: bias.get(in_role, 0.0) - h})[out_role]
        hi = terminal_currents(dut, {**bias, in_role: bias.get(in_role, 0.0) + h})[out_role]
        return (hi - lo) / (2 * h)

    d1, d2 = deriv(step), deriv(step / 2)
    dc = (4 * d2 - d1) / 3  # Richardson
    scale = max(abs(dc), abs(y_ac), 1e-30)
    value = abs(y_ac - dc) / scale
    return Check(
        "VER-SELF-03", value <= limit, value, limit, f"low-f Y({out_role},{in_role}) vs. DC"
    )


def _noise_matrix(dut: DeviceUnderTest, bias: dict[str, float], freq: float) -> np.ndarray:
    from .analysis.noise import port_noise_currents

    roles = _all_roles(dut)
    ckt, sources = dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    pn = port_noise_currents(system, op.x, [freq], [sources[r] for r in roles])
    return np.asarray(pn.CY[0])


def check_scaling_m(
    dut: DeviceUnderTest, bias: dict[str, float], limit: float = 1e-6, noise_freq: float = 1e6
) -> Check:
    """VER-SELF-04: ``m = 2`` doubles the terminal currents and the noise PSDs."""
    d1, d2 = dut.at(params={"m": 1.0}), dut.at(params={"m": 2.0})
    one = terminal_currents(d1, bias)
    two = terminal_currents(d2, bias)
    big = max(abs(v) for v in one.values()) or 1.0
    value = max(abs(two[r] - 2 * one[r]) for r in one) / (2 * big)
    n1, n2 = _noise_matrix(d1, bias, noise_freq), _noise_matrix(d2, bias, noise_freq)
    nbig = float(np.abs(n2).max())
    if nbig > 0:
        value = max(value, float(np.abs(n2 - 2 * n1).max()) / nbig)
    msg = "m = 2 doubles the currents and noise PSDs"
    if value > limit:
        msg += " (fails if the library does not pass m to every element of the device)"
    return Check("VER-SELF-04", value <= limit, value, limit, msg)


def check_mos_symmetry(
    dut: DeviceUnderTest, vg: float, vx: float, polarity: float = 1.0, limit: float = 1e-3
) -> Check:
    """VER-SELF-05: ``Id(Vd, Vg, Vs, Vb) = -Id(Vs, Vg, Vd, Vb)``: applying the drain and source
    voltages the other way round reverses the drain current. Only meaningful for symmetric
    devices (equal ``ad``/``as`` and parasitics); an asymmetric layout fails by design."""
    p = polarity
    a = terminal_currents(dut, {"d": p * vx, "g": p * vg, "s": 0.0, "b": 0.0})
    b = terminal_currents(dut, {"d": 0.0, "g": p * vg, "s": p * vx, "b": 0.0})
    big = max(abs(a["d"]), abs(b["d"]), 1e-30)
    value = abs(a["d"] + b["d"]) / big
    return Check(
        "VER-SELF-05", value <= limit, value, limit, "drain/source exchange reverses the current"
    )


def check_passive(
    dut: DeviceUnderTest,
    bias: dict[str, float],
    freqs: Sequence[float] = (1e3, 1e6, 1e9),
    limit: float = 1e-6,
) -> Check:
    """VER-SELF-06: reciprocity ``Y12 = Y21`` (relative to max |Y|) and passivity: the smallest
    eigenvalue of ``Y + Y^H`` is not below ``-limit * max|Y|``."""
    worst = 0.0
    for f in freqs:
        Y, _ = admittance_matrix(dut, bias, f)
        big = float(np.abs(Y).max()) or 1.0
        recip = float(np.abs(Y - Y.T).max()) / big
        eig = float(np.linalg.eigvalsh(Y + Y.conj().T).min()) / big
        worst = max(worst, recip, max(-eig, 0.0))
    msg = "reciprocal and passive"
    if worst > limit and any(v != 0 for v in bias.values()):
        msg += " (a voltage-dependent device is not reciprocal under bias)"
    return Check("VER-SELF-06", worst <= limit, worst, limit, msg)


def standard_checks(
    dut: DeviceUnderTest,
    bias: dict[str, float],
    *,
    pair: tuple[str, str] | None = None,
    active: bool = True,
) -> list[Check]:
    """The checks that run with a bench: KCL, charge conservation, AC vs. DC for ``pair``
    (output role, input role) and ``m`` scaling for active devices; reciprocity/passivity for
    passives. A check that cannot run (e.g. no convergence) is reported as failed."""
    out: list[Check] = []

    def attempt(fn, *args, **kw):  # type: ignore[no-untyped-def]
        try:
            out.append(fn(*args, **kw))
        except Exception as exc:
            out.append(Check(getattr(fn, "__name__", "check"), False, float("nan"), 0.0, str(exc)))

    attempt(check_kcl, dut, bias)
    attempt(check_charge_conservation, dut, bias)
    if active:
        if pair is not None:
            attempt(check_ac_vs_dc, dut, bias, *pair)
        attempt(check_scaling_m, dut, bias)
    else:
        attempt(check_passive, dut, bias)
    return out


def check_twiss(
    dut: DeviceUnderTest,
    bias: dict[str, float],
    freq: float = 1e8,
    limit: float = 1e-3,
) -> Check:
    """VER-SELF-07: for a passive device at temperature T the short-circuit noise correlation is
    ``C_Y = 2kT (Y + Y^H)`` (one-sided). Relative deviation from the largest entry. Excess noise
    (flicker, shot noise of a biased junction) shows up as a deviation by design."""
    from .analysis.noise import K_BOLTZMANN, port_noise_currents

    roles = _all_roles(dut)
    ckt, sources = dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    pn = port_noise_currents(system, op.x, [freq], [sources[r] for r in roles])
    Y = pn.Y[0]
    expect = 2 * K_BOLTZMANN * (dut.temperature + 273.15) * (Y + Y.conj().T)
    big = float(np.abs(expect).max()) or 1.0
    value = float(np.abs(pn.CY[0] - expect).max()) / big
    msg = "noise equals the thermal noise of Y"
    if value > limit:
        total = float(np.abs(np.diagonal(pn.CY[0])).max())
        if total == 0.0:
            msg += ": the device has no noise sources (noiseless model or behavioural elements)"
        else:
            ratio = total / float(np.abs(np.diagonal(expect)).max() or 1.0)
            why = (
                "excess noise, e.g. flicker or shot noise"
                if ratio > 1
                else "part of the device is noiseless, e.g. behavioural resistors"
            )
            msg += f": {ratio:.3g} x the thermal noise ({why})"
    return Check("VER-SELF-07", value <= limit, value, limit, msg)


def check_nf_consistency(par, limit_db: float = 0.01) -> Check:  # type: ignore[no-untyped-def]
    """VER-SELF-08: NF(Ys) >= NFmin on a grid of source admittances, equality at Yopt, and the
    brute-force minimum over the grid is not below NFmin."""
    worst = 0.0
    gs = np.logspace(-4, -1, 31)
    bs = np.linspace(-0.05, 0.05, 41)
    ys = (gs[:, None] + 1j * bs[None, :]).ravel()
    for k in range(len(par.freqs)):
        sel = type(par)(
            par.freqs[k : k + 1],
            par.Rn[k : k + 1],
            par.Yopt[k : k + 1],
            par.Fmin[k : k + 1],
            par.Gu[k : k + 1],
            par.Ycor[k : k + 1],
            par.CA[k : k + 1],
        )
        nf_grid = sel.nf_db(ys)
        below = float(np.max(par.nfmin_db[k] - nf_grid))  # > 0 would violate NF >= NFmin
        at_opt = float(abs(sel.nf_db(par.Yopt[k : k + 1])[0] - par.nfmin_db[k]))
        worst = max(worst, below, at_opt)
    return Check(
        "VER-SELF-08",
        worst <= limit_db,
        worst,
        limit_db,
        "NF(Ys) >= NFmin with equality at Yopt (dB)",
    )
