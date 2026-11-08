# SPDX-License-Identifier: GPL-3.0-or-later
"""Resistor, capacitor and diode test benches (SPEC 4.5).

Roles: resistor/capacitor ``p n b``, diode ``a k``. The first terminal is driven, the second one and
the bulk are at 0 V (``vb`` for the bulk). One-port quantities therefore include the parasitics to
the grounded second terminal and bulk.
"""

from __future__ import annotations

import numpy as np

from ..analysis.op import solve_op
from ..metrics.dc import poly_coefficients
from ..metrics.rf import quality_factor
from ..results import BenchResult, Curve
from ..selfcheck import standard_checks
from .framework import (
    Context,
    FloatArray,
    TestBench,
    ac_y,
    ac_y_at_points,
    register,
    sweep_currents,
)


def _bias(ctx: Context, drive_role: str, v: float, vb: float = 0.0) -> dict[str, float]:
    other = {"p": "n", "n": "p", "a": "k", "k": "a"}[drive_role]
    return {drive_role: v, other: 0.0, "b": vb}


def _current_at(ctx: Context, drive_role: str, v: float, vb: float = 0.0) -> float:
    ckt, sources = ctx.dut.circuit(_bias(ctx, drive_role, v, vb))
    system = ckt.compile()
    op = solve_op(system)
    return -float(op.x[system.branch(sources[drive_role])])


#: largest deviation of the quadratic fit (relative to the largest value) for valid coefficients
_FIT_TOLERANCE = 0.02


def _coeff_note(
    result: BenchResult, kind: str, x: FloatArray, y: FloatArray, x0: float, unit: str
) -> None:
    try:
        r0, c1, c2 = poly_coefficients(x, y, x0)
    except (ValueError, np.linalg.LinAlgError):
        return
    # a quadratic cannot describe e.g. the tanh-shaped C(V) of a MOS capacitor: then the
    # coefficients are flagged and the reference value is the simulated one, not the fit's
    fit = r0 * (1 + c1 * (x - x0) + c2 * (x - x0) ** 2)
    dev = float(np.max(np.abs(fit - y)) / max(float(np.max(np.abs(y))), 1e-300))
    valid = dev <= _FIT_TOLERANCE
    order = np.argsort(x)
    if not valid and x[order[0]] <= x0 <= x[order[-1]]:
        r0 = float(np.interp(x0, x[order], y[order]))
    why = "" if valid else f" (quadratic fit deviates {100 * dev:.0f} % over the sweep)"
    sym = "V" if unit == "V" else "T"
    result.add_scalar(f"{kind}0", r0, "", f"value at the reference point ({sym} = {x0:g})")
    result.add_scalar(
        f"{kind}C1" if sym == "T" else f"{kind}1",
        c1,
        f"1/{unit}",
        "linear coefficient" + why,
        valid,
    )
    result.add_scalar(
        f"{kind}C2" if sym == "T" else f"{kind}2",
        c2,
        f"1/{unit}^2",
        "quadratic coefficient" + why,
        valid,
    )


@register
class ResVsV(TestBench):
    id = "res.r_vs_v"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        v = ctx.values("v")
        cur, _, _, _ = sweep_currents(
            ctx, "p", v, _bias(ctx, "p", 0.0, ctx.settings["vb"]), roles=["p"]
        )
        i = cur["p"]
        ok = (v != 0) & (i != 0)
        r = v[ok] / i[ok]
        result.curves.append(Curve("R", v[ok], r, "V", "R", "V", "ohm", group="R"))
        result.curves.append(Curve("I", v, i, "V", "I", "V", "A", group="I"))
        _coeff_note(result, "R", v[ok], r, 0.0, "V")
        _rename_voltage_coefficients(result, "R")


def _rename_voltage_coefficients(result: BenchResult, kind: str) -> None:
    for old, new in ((f"{kind}1", f"{kind}_VC1"), (f"{kind}2", f"{kind}_VC2")):
        if old in result.scalars:
            sc = result.scalars.pop(old)
            sc.name = new
            result.scalars[new] = sc


@register
class ResVsT(TestBench):
    id = "res.r_vs_t"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        temps = ctx.values("temperature")
        v = float(ctx.settings["v"])
        rs = []
        for k, t in enumerate(temps):
            ctx.report(k / len(temps), f"T = {t:.0f} C")
            dut = ctx.dut.at(temperature=float(t))
            sub = Context(dut, ctx.settings, ctx.vdd, ctx.pol, ctx.cancel, None)
            rs.append(v / _current_at(sub, "p", v))
        r = np.asarray(rs)
        result.curves.append(Curve("R", temps, r, "T", "R", "degC", "ohm", group="R"))
        _coeff_note(result, "R", temps, r, float(ctx.settings["tref"]), "K")
        for old, new in (("RC1", "TC1"), ("RC2", "TC2"), ("R0", "R(Tref)")):
            if old in result.scalars:
                sc = result.scalars.pop(old)
                sc.name = new
                result.scalars[new] = sc


@register
class ResZ(TestBench):
    id = "res.z_vs_f"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        f = ctx.values("freq")
        Y = ac_y(ctx, _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings["vb"]), ["p"], f)[
            :, 0, 0
        ]
        z = 1.0 / Y
        result.curves += [
            Curve(
                "|Z|", f, np.abs(z), "f", "|Z|", "Hz", "ohm", log_x=True, log_y=True, group="|Z|"
            ),
            Curve(
                "phase",
                f,
                np.degrees(np.angle(z)),
                "f",
                "phase",
                "Hz",
                "deg",
                log_x=True,
                group="phase",
            ),
            Curve("Re Z", f, z.real, "f", "Re Z", "Hz", "ohm", log_x=True, group="Re/Im Z"),
            Curve("Im Z", f, z.imag, "f", "Im Z", "Hz", "ohm", log_x=True, group="Re/Im Z"),
            Curve(
                "Q = Im Z / Re Z", f, quality_factor(z), "f", "Q", "Hz", "", log_x=True, group="Q"
            ),
        ]
        result.add_scalar("R_lowf", float(z.real[0]), "ohm", "Re Z at the lowest frequency")
        result.checks += standard_checks(
            ctx.dut, _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings["vb"]), active=False
        )
        k = int(np.argmin(np.abs(np.angle(z) + np.pi / 4)))
        if abs(np.degrees(np.angle(z[k])) + 45) < 5:
            result.add_scalar(
                "f_-45deg", float(f[k]), "Hz", "frequency where the phase is -45 degrees"
            )


@register
class CapVsV(TestBench):
    id = "cap.c_vs_v"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        v = ctx.values("v")
        f = float(ctx.settings["freq"])
        Y, cur = ac_y_at_points(
            ctx, "p", v, _bias(ctx, "p", 0.0, ctx.settings["vb"]), ["p"], [f], "C(V)"
        )
        c = Y[:, 0, 0, 0].imag / (2 * np.pi * f)
        result.curves += [
            Curve("C", v, c, "V", "C", "V", "F", group="C"),
            Curve(
                "|I| leakage",
                v,
                np.abs(cur["p"]),
                "V",
                "|I|",
                "V",
                "A",
                log_y=True,
                group="leakage",
            ),
        ]
        _coeff_note(result, "C", v, c, 0.0, "V")
        _rename_voltage_coefficients(result, "C")
        result.notes.append(f"C = Im(Y)/w at f = {f:.3g} Hz")


@register
class CapVsT(TestBench):
    id = "cap.c_vs_t"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        temps = ctx.values("temperature")
        f = float(ctx.settings["freq"])
        cs = []
        for k, t in enumerate(temps):
            ctx.report(k / len(temps), f"T = {t:.0f} C")
            dut = ctx.dut.at(temperature=float(t))
            sub = Context(dut, ctx.settings, ctx.vdd, ctx.pol, ctx.cancel, None)
            y = ac_y(sub, _bias(sub, "p", float(ctx.settings["v"])), ["p"], [f])
            cs.append(y[0, 0, 0].imag / (2 * np.pi * f))
        c = np.asarray(cs)
        result.curves.append(Curve("C", temps, c, "T", "C", "degC", "F", group="C"))
        _coeff_note(result, "C", temps, c, float(ctx.settings["tref"]), "K")
        for old, new in (("CC1", "TC1"), ("CC2", "TC2"), ("C0", "C(Tref)")):
            if old in result.scalars:
                sc = result.scalars.pop(old)
                sc.name = new
                result.scalars[new] = sc


@register
class CapQ(TestBench):
    id = "cap.q_vs_f"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        f = ctx.values("freq")
        Y = ac_y(ctx, _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings["vb"]), ["p"], f)[
            :, 0, 0
        ]
        w = 2 * np.pi * f
        z = 1.0 / Y
        result.curves += [
            Curve(
                "Q",
                f,
                quality_factor(Y),
                "f",
                "Q = Im Y / Re Y",
                "Hz",
                "",
                log_x=True,
                log_y=True,
                group="Q",
            ),
            Curve("C_eff", f, Y.imag / w, "f", "C", "Hz", "F", log_x=True, group="C"),
            Curve("ESR", f, z.real, "f", "ESR", "Hz", "ohm", log_x=True, log_y=True, group="ESR"),
        ]
        result.add_scalar(
            "C_lowf", float(Y.imag[0] / w[0]), "F", "capacitance at the lowest frequency"
        )
        sign = np.sign(Y.imag)
        flips = np.where(np.diff(sign) != 0)[0]
        if len(flips):
            result.add_scalar(
                "f_self_resonance", float(f[flips[0]]), "Hz", "first sign change of Im Y"
            )


@register
class DiodeIv(TestBench):
    id = "diode.iv"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        v = ctx.values("v")
        cur, _, _, _ = sweep_currents(ctx, "a", v, {"a": 0.0, "k": 0.0}, roles=["a"])
        i = cur["a"]
        result.curves.append(Curve("I", v, i, "V", "I", "V", "A", group="I"))
        result.curves.append(
            Curve("|I|", v, np.abs(i), "V", "|I|", "V", "A", log_y=True, group="|I|")
        )


@register
class DiodeCv(TestBench):
    id = "diode.cv"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        v = ctx.values("v")
        f = float(ctx.settings["freq"])
        Y, _ = ac_y_at_points(ctx, "a", v, {"a": 0.0, "k": 0.0}, ["a"], [f], "C(V)")
        result.curves.append(
            Curve("C", v, Y[:, 0, 0, 0].imag / (2 * np.pi * f), "V", "C", "V", "F", group="C")
        )
