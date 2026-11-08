# SPDX-License-Identifier: GPL-3.0-or-later
"""Linearity test benches (FR-ANA-05..08, P7-4).

* ``*.taylor``: Taylor coefficients ``a1..a3`` of the output current versus the input voltage
  along a bias sweep, with HD2/HD3/IM3/VIP3/VIP2 (static, at a low frequency).
* ``*.hb``: single-tone harmonic balance power sweep: harmonics, gain compression, P1dB, AM-PM.
* ``*.im3``: two-tone harmonic balance: IM3/IM2, IIP3/OIP3/IIP2 by extrapolation with slope check.
* ``res.hd``, ``cap.hd``, ``diode.hd``: harmonic distortion of two-terminal devices.

Test set-up (FR-ANA-08, shown with every result): the input port is driven through the source
resistance ``rs`` (0 = ideal voltage source) and a bias tee (ideal: 1 H / 1 F), the output port is
an ideal AC short (``rl = 0``, output current) or the load ``rl`` behind a bias tee (output power).
Bias is fixed-voltage at both ports. Drive levels are available power in dBm if ``rs > 0``, else
peak voltage in dBV. Thermal nodes are frozen (isothermal), the correct assumption at RF.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from ..analysis.ac import linearize, port_admittance
from ..analysis.hb import Drive, HarmonicBalance, HbError, HbSolution, HbSpec
from ..analysis.op import solve_op
from ..analysis.taylor import taylor_coefficients
from ..circuit.circuit import Circuit
from ..circuit.system import System
from ..linalg import Factorization
from ..metrics.lin import compression_point, db20, extrapolated_intercept
from ..results import BenchResult, Check, Curve
from .active import _bjt_bias, _mos_bias
from .framework import ComplexArray, Context, FloatArray, TestBench, register
from .passive import _bias

L_CHOKE = 1.0  # H
C_BLOCK = 1e-6  # F (|Z| < 1 mohm above 100 MHz, 160 mohm at 1 MHz)
P_REF = 1e-3  # W (dBm)


# --- test rig ----------------------------------------------
@dataclass
class Rig:
    system: System
    x0: FloatArray
    drive: str  # tone source
    out: str  # unknown carrying the output (current through a source or the load voltage)
    rs: float
    rl: float
    in_node: str

    def drive_amplitude(self, level_db: float) -> float:
        """Peak EMF of the source for the level ``level_db`` (dBm available, or dBV peak)."""
        if self.rs > 0:
            return float(np.sqrt(8 * self.rs * P_REF * 10 ** (level_db / 10)))
        return float(10 ** (level_db / 20))

    def input_level_db(self, amplitude: float) -> float:
        if self.rs > 0:
            return float(10 * np.log10(amplitude**2 / (8 * self.rs) / P_REF))
        return float(20 * np.log10(amplitude))

    def output_level_db(self, phasor: complex) -> float:
        """dBm into ``rl`` (load) or dBA peak (short circuit)."""
        a = abs(phasor)
        if self.rl > 0:
            return float(10 * np.log10(max(a, 1e-30) ** 2 / (2 * self.rl) / P_REF))
        return float(20 * np.log10(max(a, 1e-30)))

    def output(self, sol: HbSolution, k: tuple[int, ...]) -> complex:
        v = sol.phasor(self.out, k)
        return v if self.rl > 0 else -v  # short: current delivered into the device

    @property
    def input_unit(self) -> str:
        return "dBm" if self.rs > 0 else "dBV"

    @property
    def output_unit(self) -> str:
        return "dBm" if self.rl > 0 else "dBA"


def build_rig(
    ctx: Context,
    bias: dict[str, float],
    in_role: str,
    out_role: str,
    rs: float,
    rl: float,
) -> Rig:
    ckt, src = ctx.dut.circuit(bias)
    in_src, out_src = src[in_role], src[out_role]
    in_node = ckt.elements[in_src.lower()].nodes[0]
    if rs > 0:
        # DC source behind a choke, tone source with series resistance behind a blocking capacitor
        _reroute(ckt, in_src, in_node, "in")
        ckt.vsource("vtone", "tone_e", "0", dc=0.0, ac=1.0)
        ckt.resistor("rs_tone", "tone_e", "tone_c", rs, noisy=False)
        ckt.capacitor("c_tone", "tone_c", in_node, C_BLOCK)
        drive = "vtone"
    else:
        drive = in_src
        ckt.elements[in_src.lower()].ac = 1.0  # type: ignore[attr-defined]
    if rl > 0:
        out_node = ckt.elements[out_src.lower()].nodes[0]
        _reroute(ckt, out_src, out_node, "out")
        ckt.capacitor("c_load", out_node, "load", C_BLOCK)
        ckt.resistor("rl_load", "load", "0", rl, noisy=False)
        out = "load"
    else:
        out = f"i({out_src})"
    system = ckt.compile()
    x0 = solve_op(system).x
    return Rig(system, x0, drive, out, rs, rl, in_node)


def _reroute(ckt: Circuit, source: str, node: str, tag: str) -> None:
    """Move a bias source behind an ideal choke: ``source -> bias_<tag> -L- node``."""
    el = ckt.elements[source.lower()]
    el.nodes = (f"bias_{tag}", "0")
    ckt.inductor(f"l_bias_{tag}", f"bias_{tag}", node, L_CHOKE)


def isothermal_ac(system: System, x0: FloatArray, freq: float, drive: str) -> ComplexArray:
    """AC solution for 1 V/A at ``drive`` with the thermal unknowns held at their DC value, the
    convention of the benches' harmonic balance (a thermal pole at tens of MHz still leaves
    0.1 % at 1 GHz: HICUM demo card)."""
    A = linearize(system, x0).matrix(freq)
    B = system.ac_excitation({drive: 1.0})
    for k in np.nonzero(system.unknown_kind == "K")[0]:
        A[k, :] = 0.0
        A[k, k] = 1.0
        B[k] = 0.0
    return np.asarray(-Factorization(A).solve(B))


def small_signal_ratio(rig: Rig, freq: float) -> complex:
    """AC transfer (output over source EMF) at the bias point, for the VER-SELF-10 check."""
    v = isothermal_ac(rig.system, rig.x0, freq, rig.drive)[rig.system.index(rig.out)]
    return complex(v if rig.rl > 0 else -v)


def self_check_hb_vs_ac(rig: Rig, hb: HarmonicBalance, freq: float) -> Check:
    """VER-SELF-10: HB at a tiny drive equals the AC gain (relative, 1e-3)."""
    a = 1e-4 if rig.rs == 0 else rig.drive_amplitude(-80.0)
    (sol,) = hb.solve([Drive(rig.drive, 0, a)])
    ratio = rig.output(sol, (1,)) / a
    ref = small_signal_ratio(rig, freq)
    err = abs(ratio - ref) / max(abs(ref), 1e-30)
    return Check("VER-SELF-10", err <= 1e-3, float(err), 1e-3, "HB at small signal equals AC gain")


def self_check_power_balance(hb: HarmonicBalance, sol: HbSolution, limit: float = 1e-4) -> Check:
    """VER-SELF-14: the residual power of the HB solution on a grid twice as fine.

    ``sum_i <x_i(t) r_i(t)>`` (r: residual of the equations including ``dq/dt``) is the power
    balance of the circuit (sources, losses, stored energy); it is zero for the exact periodic
    solution, so on a finer time grid it measures aliasing and truncation error. Normalised by the
    sum of the magnitudes of the terms.
    """
    spec = hb.spec
    fine = HarmonicBalance(
        sol.system,
        HbSpec(spec.tones, spec.harmonics, spec.truncation, 2 * spec.oversample),
        sol.x0,
    )
    u = fine.pack(sol.x0, sol.A)
    Phi, _ = fine.residual(u, sol.drives, sol.scale)
    p = float(np.sum(sol.x0 * Phi[0].real)) + 0.5 * float(
        np.sum(np.real(sol.A[1:] * np.conj(Phi[1:])))
    )
    terms = fine.term_magnitudes(u, sol.drives, sol.scale)  # [harmonic, unknown]
    norm = float(np.sum(np.abs(sol.x0) * terms[0])) + 0.5 * float(
        np.sum(np.abs(sol.A[1:]) * terms[1:])
    )
    value = abs(p) / norm if norm > 0 else 0.0
    return Check("VER-SELF-14", value <= limit, value, limit, "power balance on a finer grid")


# --- settings helpers --------------------------------------
def _setup_notes(ctx: Context, result: BenchResult, rig: Rig, extra: str = "") -> None:
    s = ctx.settings
    load = f"load {rig.rl:g} ohm" if rig.rl else "output AC short"
    result.notes.append(
        f"set-up: Rs = {rig.rs:g} ohm, {load} "
        f", f = {s.get('freq', 0):.4g} Hz, harmonics {s.get('nharm', '')}, bias fixed-voltage, "
        f"thermal nodes frozen{extra}"
    )


def _levels(ctx: Context) -> FloatArray:
    return ctx.values("drive_db")


def _hb_engine(
    ctx: Context, rig: Rig, tones: tuple[float, ...], orders: tuple[int, ...], diamond: bool
) -> HarmonicBalance:
    spec = HbSpec(
        tones, orders, "diamond" if diamond else "box", int(ctx.settings.get("oversample", 2))
    )
    return HarmonicBalance(rig.system, spec, rig.x0)


def _add(
    result: BenchResult,
    label: str,
    x: FloatArray,
    y: Sequence[float] | FloatArray,
    xl: str,
    xu: str,
    yl: str,
    yu: str,
    group: str,
    log_x: bool = False,
    log_y: bool = False,
) -> None:
    result.curves.append(
        Curve(label, x, np.asarray(y, dtype=float), xl, yl, xu, yu, log_x, log_y, group)
    )


# --- Taylor ------------------------------------------------
def _taylor_sweep(
    ctx: Context,
    result: BenchResult,
    sweep_values: FloatArray,
    bias_of: Callable[[float], dict[str, float]],
    in_role: str,
    out_role: str,
    x_label: str,
    cur_role: str,
) -> None:
    s = ctx.settings
    f = float(s["freq"])
    h = float(s["h"])
    amp = float(s["amplitude"])
    a1, a2, a3, idc, vip3, vip2 = [], [], [], [], [], []
    n = len(sweep_values)
    # every point is solved from the previous solution (the circuit is rebuilt identically, so
    # the unknowns line up): from zero, hard devices need gmin stepping at every point
    last: list[FloatArray] = []

    def solve(bias: dict[str, float]):  # type: ignore[no-untyped-def]
        ckt, src = ctx.dut.circuit(bias)
        system = ckt.compile()
        guess = last[-1] if last and len(last[-1]) == system.n else None
        op = solve_op(system, guess)
        last[:] = [op.x]
        return system, src, op

    for k, v in enumerate(sweep_values):
        ctx.report(k / n, "Taylor coefficients")

        def y_of_v(vv: float, base: float = float(v)) -> ComplexArray:
            system, src, op = solve(bias_of(base + vv))
            y = port_admittance(system, op.x, [f], [src[in_role], src[out_role]])
            return np.array([y[0, 1, 0]])

        t = taylor_coefficients(y_of_v, 0.0, h)
        a1.append(t.a1[0] * ctx.pol)
        a2.append(t.a2[0])
        a3.append(t.a3[0] * ctx.pol)
        system, src, op = solve(bias_of(float(v)))
        idc.append(abs(float(op.x[system.branch(src[cur_role])])))
        vip3.append(float(t.vip3()[0]))
        vip2.append(float(t.vip2()[0]))
    xs = np.asarray(sweep_values, dtype=float)
    idc_a = np.asarray(idc)
    a1a, a2a, a3a = np.asarray(a1), np.asarray(a2), np.asarray(a3)
    # a_n use the polarity of the device so that a1 > 0 (magnitudes versus the drive magnitude)
    for lab, arr in (("a1 (gm)", a1a), ("a2", a2a), ("a3", a3a)):
        _add(
            result,
            f"|{lab}|",
            xs,
            np.abs(arr),
            x_label,
            "V",
            f"|{lab}|",
            "A/V^n",
            "Taylor coefficients",
            log_y=True,
        )
    for lab, arr in (("a2", a2a), ("a3", a3a)):
        _add(
            result,
            f"{lab} (signed)",
            xs,
            arr.real,
            x_label,
            "V",
            lab,
            "A/V^n",
            "signed coefficients",
        )
    _add(result, "VIP3", xs, vip3, x_label, "V", "VIP3 (peak)", "V", "VIP3", log_y=True)
    _add(result, "VIP2", xs, vip2, x_label, "V", "VIP2 (peak)", "V", "VIP2", log_y=True)
    hd2 = np.abs(a2a) * amp / (2 * np.abs(a1a))
    hd3 = np.abs(a3a) * amp**2 / (4 * np.abs(a1a))
    _add(result, f"HD2 at {amp:g} V", xs, db20(hd2), x_label, "V", "HD", "dBc", "HD2/HD3")
    _add(result, f"HD3 at {amp:g} V", xs, db20(hd3), x_label, "V", "HD", "dBc", "HD2/HD3")
    _add(result, f"IM3 at 2x{amp:g} V", xs, db20(3 * hd3), x_label, "V", "IM3", "dBc", "HD2/HD3")
    _add(
        result,
        "VIP3 vs current",
        idc_a,
        vip3,
        "I",
        "A",
        "VIP3 (peak)",
        "V",
        "VIP3 vs current",
        log_x=True,
        log_y=True,
    )
    k3 = int(np.nanargmax(vip3))
    result.add_scalar("VIP3_max", vip3[k3], "V", "largest VIP3 of the sweep (sweet spot)")
    result.add_scalar(f"{x_label}_at_VIP3_max", xs[k3], "V", f"{x_label} at the VIP3 maximum")
    sign = np.sign(a3a.real)
    flips = np.nonzero(np.diff(sign) != 0)[0]
    if len(flips):
        i0 = int(flips[0])
        t0 = -a3a.real[i0] / (a3a.real[i0 + 1] - a3a.real[i0])
        result.add_scalar(
            "a3_zero",
            float(xs[i0] + t0 * (xs[i0 + 1] - xs[i0])),
            "V",
            "first zero crossing of a3 (IM3 sweet spot)",
        )
    result.notes.append(f"Taylor at f = {f:.3g} Hz, step h = {h:g} V (Richardson), isothermal")


@register
class MosTaylor(TestBench):
    id = "mos.taylor"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _taylor_sweep(
            ctx, result, ctx.values("vgs"),
            lambda v: _mos_bias(ctx, v, s["vds"], s["vbs"]), "g", "d", "Vgs", "d",
        )  # fmt: skip


@register
class BjtTaylor(TestBench):
    id = "bjt.taylor"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _taylor_sweep(
            ctx, result, ctx.values("vbe"),
            lambda v: _bjt_bias(ctx, v, s["vce"], s["vbs"]), "b", "c", "Vbe", "c",
        )  # fmt: skip


# --- single tone -------------------------------------------
def _single_tone(ctx: Context, result: BenchResult, rig: Rig) -> None:
    s = ctx.settings
    f = float(s["freq"])
    nh = int(s["nharm"])
    hb = _hb_engine(ctx, rig, (f,), (nh,), False)
    levels = _levels(ctx)
    amps = np.array([rig.drive_amplitude(lv) for lv in levels])
    sols: list[HbSolution] = []
    guess = None
    for k, a in enumerate(amps):
        ctx.report(k / len(amps), "harmonic balance")
        try:
            (sol,) = hb.solve([Drive(rig.drive, 0, float(a))], guess=guess)
        except HbError:
            result.notes.append(f"harmonic balance did not converge above {levels[k - 1]:.3g}")
            break
        guess = sol
        sols.append(sol)
    amps = amps[: len(sols)]
    n_show = min(nh, 3)
    out = {h: np.array([rig.output(sl, (h,)) for sl in sols]) for h in range(1, n_show + 1)}
    pin = np.array([rig.input_level_db(a) for a in amps])
    xl, xu = f"Pin ({rig.input_unit})", rig.input_unit
    names = {1: "fundamental", 2: "2nd harmonic", 3: "3rd harmonic"}
    for h, arr in out.items():
        _add(
            result,
            names[h],
            pin,
            [rig.output_level_db(c) for c in arr],
            xl,
            xu,
            "output",
            rig.output_unit,
            "output spectrum",
        )
    fund = np.array([rig.output_level_db(c) for c in out[1]])
    gain_db = db20(np.abs(out[1]) / amps)
    _add(result, "transfer |I1|/Vs", pin, gain_db, xl, xu, "gain", "dB", "gain compression")
    phase = np.degrees(np.unwrap(np.angle(out[1])))
    _add(result, "AM-PM", pin, phase - phase[0], xl, xu, "phase shift", "deg", "AM-PM")
    for h in (2, 3):
        if h in out:
            _add(
                result,
                f"HD{h}",
                pin,
                db20(np.abs(out[h]) / np.abs(out[1])),
                xl,
                xu,
                "HD",
                "dBc",
                "harmonic distortion",
            )
    p_in, p_out, found = compression_point(pin, fund, 1.0)
    result.add_scalar(
        "P1dB_in", p_in, rig.input_unit, "input level at 1 dB gain compression", valid=found
    )
    result.add_scalar(
        "P1dB_out", p_out, rig.output_unit, "output level at 1 dB gain compression", valid=found
    )
    result.add_scalar("gain_small_signal", float(gain_db[0]), "dB", "|I1/Vs| at the lowest level")
    if not found:
        result.notes.append("no 1 dB compression within the swept range")
    _setup_notes(ctx, result, rig)
    result.checks.append(self_check_hb_vs_ac(rig, hb, f))
    result.checks.append(self_check_power_balance(hb, sols[-1]))
    if bool(s.get("convergence_check", True)):
        result.checks.append(_truncation_check(ctx, rig, sols[-1], amps[-1], f, nh))


def _truncation_check(
    ctx: Context, rig: Rig, sol: HbSolution, amp: float, f: float, nh: int
) -> Check:
    """VER-SELF-13: doubling the harmonics and oversampling changes the components by < 0.02 dB
    (> -80 dBc) or < 0.1 dB (> -120 dBc)."""
    big = HarmonicBalance(rig.system, HbSpec((f,), (2 * nh,), "box", 4), rig.x0)
    (ref,) = big.solve([Drive(rig.drive, 0, float(amp))], guess=None)
    f1 = abs(rig.output(sol, (1,)))
    worst = 0.0
    for h in range(1, max(3, nh - 3) + 1):  # the top harmonics are the truncation edge
        a, b = abs(rig.output(sol, (h,))), abs(rig.output(ref, (h,)))
        rel_dbc = 20 * np.log10(max(b, 1e-30) / f1)
        if rel_dbc < -120:
            continue
        lim = 0.02 if rel_dbc > -80 else 0.1
        worst = max(worst, abs(20 * np.log10(max(a, 1e-30) / max(b, 1e-30))) / lim)
    msg = "doubling nharm/oversampling changes < 0.02 dB (> -80 dBc)"
    if worst > 1.0:
        msg += ": too few harmonics for this drive, raise nharm or lower the top level"
    return Check("VER-SELF-13", worst <= 1.0, float(worst), 1.0, msg)


# --- two tone ----------------------------------------------
def _two_tone(ctx: Context, result: BenchResult, rig: Rig) -> None:
    s = ctx.settings
    f1 = float(s["freq"])
    f2 = f1 + float(s["spacing"])
    order = int(s["order"])
    hb = _hb_engine(ctx, rig, (f1, f2), (order, order), True)
    levels = _levels(ctx)
    amps = np.array([rig.drive_amplitude(lv) for lv in levels])
    keys = {"fund": (1, 0), "im3": (2, -1), "im2_diff": (1, -1), "im2_sum": (1, 1)}
    rows: dict[str, list[complex]] = {k: [] for k in keys}
    guess = None
    for i, a in enumerate(amps):
        ctx.report(i / len(amps), "two-tone harmonic balance")
        (sol,) = hb.solve(
            [Drive(rig.drive, 0, float(a)), Drive(rig.drive, 1, float(a))], guess=guess
        )
        guess = sol
        for name, k in keys.items():
            rows[name].append(rig.output(sol, k))
    pin = np.array([rig.input_level_db(a) for a in amps])
    xl, xu = f"Pin per tone ({rig.input_unit})", rig.input_unit
    lv = {k: np.array([rig.output_level_db(c) for c in v]) for k, v in rows.items()}
    labels = {
        "fund": "fundamental",
        "im3": "IM3 (2f1-f2)",
        "im2_diff": "IM2 (f2-f1)",
        "im2_sum": "IM2 (f1+f2)",
    }
    for key, lab in labels.items():
        _add(result, lab, pin, lv[key], xl, xu, "output", rig.output_unit, "output spectrum")
    _add(
        result,
        "IM3 relative",
        pin,
        lv["im3"] - lv["fund"],
        xl,
        xu,
        "IM3",
        "dBc",
        "IM3 / IM2 relative",
    )
    _add(
        result,
        "IM2 relative",
        pin,
        lv["im2_sum"] - lv["fund"],
        xl,
        xu,
        "IM2",
        "dBc",
        "IM3 / IM2 relative",
    )
    window = float(s.get("window_db", 10.0))
    ic3 = extrapolated_intercept(pin, lv["fund"], lv["im3"], 3, window)
    ic2 = extrapolated_intercept(pin, lv["fund"], lv["im2_sum"], 2, window)
    for tag, ic, n in (("3", ic3, 3), ("2", ic2, 2)):
        result.add_scalar(
            f"IIP{tag}",
            ic.input_db,
            rig.input_unit,
            f"input intercept (per tone), order {n}",
            valid=ic.valid,
        )
        result.add_scalar(
            f"OIP{tag}",
            ic.output_db,
            rig.output_unit,
            f"output intercept, order {n}",
            valid=ic.valid,
        )
        result.add_scalar(
            f"slope_IM{tag}",
            ic.slope_product,
            "dB/dB",
            f"measured IM{tag} slope in the window (ideal {n})",
        )
        if not ic.valid:
            result.notes.append(
                f"IP{tag}: slopes {ic.slope_fund:.2f} / {ic.slope_product:.2f} dB/dB in the "
                f"extraction window deviate from 1 / {n}; value is an estimate"
            )
    result.checks.append(
        Check(
            "VER-SELF-11",
            ic3.valid,
            abs(ic3.slope_product - 3),
            0.1,
            f"IM3 slope {ic3.slope_product:.3f} (ideal 3), fundamental {ic3.slope_fund:.3f}",
        )
    )
    _setup_notes(ctx, result, rig, f", tones {f1:.6g} / {f2:.6g} Hz, diamond order {order}")


class _Hb(TestBench):
    """Common set-up of the HB benches: ports, rig, and the settings that describe it."""

    in_role = ""
    out_role = ""

    def bias(self, ctx: Context) -> dict[str, float]:
        raise NotImplementedError

    def rig(self, ctx: Context) -> Rig:
        s = ctx.settings
        return build_rig(
            ctx, self.bias(ctx), self.in_role, self.out_role, float(s["rs"]), float(s["rl"])
        )


def _mos_hb(kind: str):  # type: ignore[no-untyped-def]
    class MosHb(_Hb):
        id = f"mos.{kind}"
        in_role, out_role = "g", "d"

        def bias(self, ctx: Context) -> dict[str, float]:
            s = ctx.settings
            return _mos_bias(ctx, s["vgs"], s["vds"], s["vbs"])

        def execute(self, ctx: Context, result: BenchResult) -> None:
            (_single_tone if kind == "hb" else _two_tone)(ctx, result, self.rig(ctx))

    MosHb.__name__ = f"Mos{kind.title()}"
    return register(MosHb)


def _bjt_hb(kind: str):  # type: ignore[no-untyped-def]
    class BjtHb(_Hb):
        id = f"bjt.{kind}"
        in_role, out_role = "b", "c"

        def bias(self, ctx: Context) -> dict[str, float]:
            s = ctx.settings
            return _bjt_bias(ctx, s["vbe"], s["vce"], s["vbs"])

        def execute(self, ctx: Context, result: BenchResult) -> None:
            (_single_tone if kind == "hb" else _two_tone)(ctx, result, self.rig(ctx))

    BjtHb.__name__ = f"Bjt{kind.title()}"
    return register(BjtHb)


MosHbBench = _mos_hb("hb")
MosIm3Bench = _mos_hb("im3")
BjtHbBench = _bjt_hb("hb")
BjtIm3Bench = _bjt_hb("im3")


# --- two-terminal devices ---
def _hd_two_terminal(ctx: Context, result: BenchResult, role: str, bias: dict[str, float]) -> None:
    s = ctx.settings
    ckt, src = ctx.dut.circuit(bias)
    ckt.elements[src[role].lower()].ac = 1.0  # type: ignore[attr-defined]
    system = ckt.compile()
    x0 = solve_op(system).x
    f = float(s["freq"])
    nh = int(s["nharm"])
    hb = HarmonicBalance(system, HbSpec((f,), (nh,), "box", 2), x0)
    levels = ctx.values("drive_db")
    amps = 10 ** (levels / 20)
    sols = []
    guess = None
    for k, a in enumerate(amps):
        ctx.report(k / len(amps), "harmonic balance")
        try:
            (sol,) = hb.solve([Drive(src[role], 0, float(a))], guess=guess)
        except HbError:
            result.notes.append(f"harmonic balance did not converge above {levels[k - 1]:.3g} dBV")
            break
        guess = sol
        sols.append(sol)
    levels, amps = levels[: len(sols)], amps[: len(sols)]
    name = f"i({src[role]})"
    cur = {
        h: np.array([abs(sl.phasor(name, (h,))) for sl in sols]) for h in range(1, min(nh, 3) + 1)
    }
    xl = "V (peak)"
    for h in (2, 3):
        if h in cur:
            _add(
                result,
                f"HD{h}",
                levels,
                db20(cur[h] / cur[1]),
                xl.replace("V", "Vin dBV"),
                "dBV",
                "HD",
                "dBc",
                "harmonic distortion",
            )
    _add(
        result,
        "fundamental",
        levels,
        db20(cur[1]),
        "Vin dBV",
        "dBV",
        "|I1|",
        "dBA",
        "fundamental current",
    )
    result.notes.append(f"drive: ideal voltage source, f = {f:.4g} Hz, {nh} harmonics, bias {bias}")
    result.checks.append(self_check_hb_vs_ac_two_terminal(system, x0, hb, src[role], f))


def self_check_hb_vs_ac_two_terminal(
    system: System, x0: FloatArray, hb: HarmonicBalance, source: str, f: float
) -> Check:
    a = 1e-4
    (sol,) = hb.solve([Drive(source, 0, a)])
    ref = -isothermal_ac(system, x0, f, source)[system.branch(source)]
    got = -sol.phasor(f"i({source})", (1,)) / a
    err = abs(got - ref) / max(abs(ref), 1e-30)
    return Check(
        "VER-SELF-10", err <= 1e-3, float(err), 1e-3, "HB at small signal equals AC admittance"
    )


@register
class ResHd(TestBench):
    id = "res.hd"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        _hd_two_terminal(
            ctx, result, "p", _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings["vb"])
        )


@register
class CapHd(TestBench):
    id = "cap.hd"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        _hd_two_terminal(
            ctx, result, "p", _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings["vb"])
        )


@register
class DiodeHd(TestBench):
    id = "diode.hd"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        _hd_two_terminal(ctx, result, "a", {"a": float(ctx.settings["v"]), "k": 0.0})
