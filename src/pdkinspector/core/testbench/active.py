# SPDX-License-Identifier: GPL-3.0-or-later
"""MOSFET and BJT/HBT test benches (SPEC 4.5).

Roles: MOS ``d g s b``, BJT ``c b e s`` (thermal node ``t`` left open). Source/emitter at 0 V,
other terminals driven with ``pol`` times the magnitudes of the settings.
"""

from __future__ import annotations

import numpy as np

from .. import twoport
from ..analysis.op import solve_op
from ..metrics.dc import (
    derivative,
    early_voltage,
    gm_over_id,
    vth_constant_current,
    vth_max_gm,
)
from ..metrics.rf import unity_gain_frequency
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


def _family(label: str, value: float, unit: str = "V") -> str:
    return f"{label} = {value:.3g} {unit}"


def _frequency_curves(
    result: BenchResult, f: FloatArray, Y: np.ndarray, z0: float, group_prefix: str = ""
) -> None:
    h21 = np.abs(twoport.h21(Y))
    u = twoport.mason_u(Y)
    gain, _ = twoport.max_gain(Y)
    k = twoport.rollett_k(Y)

    def add(label: str, y: FloatArray, unit: str, group: str) -> None:
        result.curves.append(
            Curve(label, f, y, "f", label, "Hz", unit, log_x=True, group=group or label)
        )

    add("|h21|", twoport.db(h21, power=False), "dB", "gain")
    u_db = twoport.db(np.where(u > 0, u, np.nan), power=True)
    add("U", np.where(np.isfinite(u_db), u_db, np.nan), "dB", "gain")
    add("MAG/MSG", twoport.db(np.maximum(gain, 1e-300), power=False), "dB", "gain")
    add("K", k, "", "stability")
    s = twoport.y2s(Y, z0)
    add("|S21|", twoport.db(np.abs(s[:, 1, 0]), power=False), "dB", "S-parameters")
    add("|S11|", twoport.db(np.abs(s[:, 0, 0]), power=False), "dB", "S-parameters")
    add("|S22|", twoport.db(np.abs(s[:, 1, 1]), power=False), "dB", "S-parameters")
    for i, j in ((0, 0), (0, 1), (1, 0), (1, 1)):
        for part, fn in (("Re", np.real), ("Im", np.imag)):
            add(f"{part} Y{i + 1}{j + 1}", np.asarray(fn(Y[:, i, j])), "S", "Y-parameters")


def _rf_points(
    ctx: Context,
    result: BenchResult,
    f: FloatArray,
    Y: np.ndarray,
    current: FloatArray,
    x_label: str,
    xs: FloatArray,
) -> None:
    """fT / fmax along a sweep from Y[point, f, 2, 2] and the bias current."""
    method = str(ctx.settings.get("method", "extrapolate"))
    ft, fmax, ft_ok, fmax_ok = [], [], [], []
    for p in range(Y.shape[0]):
        e1 = unity_gain_frequency(f, twoport.h21(Y[p]), power=False, method=method)
        e2 = unity_gain_frequency(f, twoport.mason_u(Y[p]), power=True, method=method)
        ft.append(e1.value)
        fmax.append(e2.value)
        ft_ok.append(e1.valid)
        fmax_ok.append(e2.valid)
    ft_a, fmax_a = np.asarray(ft), np.asarray(fmax)
    cur = np.abs(current)
    for label, vals in (("fT", ft_a), ("fmax", fmax_a)):
        ok = np.isfinite(vals) & (cur > 0)
        result.curves.append(
            Curve(
                label,
                cur[ok],
                vals[ok],
                "Id" if ctx.dut.device.device_class == "mos" else "Ic",
                label,
                "A",
                "Hz",
                log_x=True,
                group="fT, fmax",
            )
        )
    if np.isfinite(ft_a).any():
        k = int(np.nanargmax(ft_a))
        result.add_scalar("fT_peak", ft_a[k], "Hz", "peak fT of the sweep", valid=bool(ft_ok[k]))
        result.add_scalar("current_at_fT_peak", cur[k], "A", "bias current at peak fT")
        result.add_scalar(f"{x_label}_at_fT_peak", xs[k], "V", f"{x_label} at peak fT")
    if np.isfinite(fmax_a).any():
        k = int(np.nanargmax(fmax_a))
        result.add_scalar("fmax_peak", fmax_a[k], "Hz", "peak fmax", valid=bool(fmax_ok[k]))
    bad = [i for i, ok in enumerate(ft_ok) if not ok]
    if bad:
        result.notes.append(
            f"fT: at {len(bad)} of {len(ft_ok)} bias points no frequency with a "
            "-20 dB/decade slope was found (value is a best estimate, plotted nevertheless)"
        )


# --- MOSFET --------------------------------------------------------------------------------------
def _mos_bias(ctx: Context, vgs: float, vds: float, vbs: float) -> dict[str, float]:
    p = ctx.pol
    return {"d": p * vds, "g": p * vgs, "s": 0.0, "b": p * vbs}


@register
class MosOp(TestBench):
    id = "mos.op"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        bias = _mos_bias(ctx, s["vgs"], s["vds"], s["vbs"])
        ckt, sources = ctx.dut.circuit(bias)
        system = ckt.compile()
        op = solve_op(system)
        cur = {r: -float(op.x[system.branch(src)]) for r, src in sources.items()}
        result.tables["terminal currents"] = {
            "terminal": list(cur),
            "current [A]": [ctx.pol * c if r == "d" else c for r, c in cur.items()],
        }
        names, values = [], []
        for elem, ops in system.opvars(op.x).items():
            for k, v in ops.items():
                if isinstance(v, float):
                    names.append(f"{elem}.{k}" if len(system.osdi) > 1 else k)
                    values.append(v)
        result.tables["operating-point variables"] = {"name": names, "value": values}
        result.add_scalar("Id", abs(cur["d"]), "A", "drain current")
        result.notes.append(f"solved in {op.iterations} iterations ({op.method})")
        result.checks += standard_checks(ctx.dut, bias, pair=("d", "g"))


@register
class MosIdVgs(TestBench):
    id = "mos.id_vgs"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vg = ctx.values("vgs")
        vds_list = ctx.values("vds")
        wl = ctx.dut.w_over_l()
        sweeps: dict[float, FloatArray] = {}
        for k, vds in enumerate(vds_list):
            ctx.report(k / (len(vds_list) + 1), _family("Vds", vds))
            cur, _, _, _ = sweep_currents(
                ctx, "g", ctx.pol * vg, _mos_bias(ctx, 0.0, vds, s["vbs"]), roles=["d"]
            )
            sweeps[float(vds)] = ctx.pol * cur["d"]
        for vds, idd in sweeps.items():
            fam = _family("Vds", vds)
            gm = derivative(vg, idd)
            result.curves.append(
                Curve(f"Id, {fam}", vg, idd, "Vgs", "Id", "V", "A", group="Id", family=fam)
            )
            result.curves.append(
                Curve(f"gm, {fam}", vg, gm, "Vgs", "gm", "V", "S", group="gm", family=fam)
            )
            vth = vth_constant_current(vg, idd, float(s["icrit"]), wl)
            result.add_scalar(
                f"Vth_cc ({fam})",
                vth,
                "V",
                f"constant-current Vth, Id = {s['icrit']:.3g} A * W/L ({wl:.3g})",
                valid=bool(np.isfinite(vth)),
            )
        # maximum-gm method at the (small) Vds of the definition
        vds_t = float(s["vds_vth"])
        if vds_t not in sweeps:
            cur, _, _, _ = sweep_currents(
                ctx, "g", ctx.pol * vg, _mos_bias(ctx, 0.0, vds_t, s["vbs"]), roles=["d"]
            )
            sweeps[vds_t] = ctx.pol * cur["d"]
        vth_g, gmax = vth_max_gm(vg, sweeps[vds_t], vds_t)
        result.add_scalar(
            f"Vth_gm (Vds = {vds_t:.3g} V)",
            vth_g,
            "V",
            "maximum-gm tangent extrapolation",
            valid=bool(np.isfinite(vth_g)),
        )
        result.add_scalar("gm_max", gmax, "S", f"maximum gm at Vds = {vds_t:.3g} V")
        for vds, idd in sweeps.items():
            if vds in set(map(float, vds_list)):
                ratio_ok = np.abs(idd) > 0
                if ratio_ok.any():
                    ss = _subthreshold_swing(vg, idd)
                    if np.isfinite(ss):
                        result.add_scalar(
                            f"SS ({_family('Vds', vds)})", ss, "mV/dec", "subthreshold swing"
                        )
        ctx.report(1.0, "done")


def _subthreshold_swing(vg: FloatArray, idd: FloatArray) -> float:
    """Minimum of dVgs/dlog10(Id) over points with Id > 0 (mV/decade)."""
    i = np.abs(idd)
    ok = i > 0
    if ok.sum() < 3:
        return float("nan")
    d = derivative(np.log10(i[ok]), vg[ok])
    d = d[np.isfinite(d) & (d > 0)]
    return float(d.min() * 1e3) if len(d) else float("nan")


@register
class MosIdVds(TestBench):
    id = "mos.id_vds"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vd = ctx.values("vds")
        vg_list = ctx.values("vgs")
        for k, vgs in enumerate(vg_list):
            ctx.report(k / len(vg_list), _family("Vgs", vgs))
            cur, _, _, _ = sweep_currents(
                ctx, "d", ctx.pol * vd, _mos_bias(ctx, vgs, 0.0, s["vbs"]), roles=["d"]
            )
            idd = ctx.pol * cur["d"]
            fam = _family("Vgs", vgs)
            result.curves.append(
                Curve(f"Id, {fam}", vd, idd, "Vds", "Id", "V", "A", group="Id", family=fam)
            )
            result.curves.append(
                Curve(
                    f"gds, {fam}",
                    vd,
                    derivative(vd, idd),
                    "Vds",
                    "gds",
                    "V",
                    "S",
                    group="gds",
                    family=fam,
                )
            )


@register
class MosGmId(TestBench):
    id = "mos.gm_id"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vg = ctx.values("vgs")
        cur, _, _, _ = sweep_currents(
            ctx, "g", ctx.pol * vg, _mos_bias(ctx, 0.0, s["vds"], s["vbs"]), roles=["d"]
        )
        idd = ctx.pol * cur["d"]
        ratio, i_abs = gm_over_id(vg, idd)
        wl = ctx.dut.w_over_l()
        ok = np.isfinite(ratio) & (i_abs > 0)
        result.curves.append(
            Curve(
                "gm/Id",
                i_abs[ok] / wl,
                ratio[ok],
                "Id/(W/L)",
                "gm/Id",
                "A",
                "1/V",
                log_x=True,
                group="gm/Id",
            )
        )
        result.curves.append(
            Curve(
                "gm/Id vs Vgs", vg[ok], ratio[ok], "Vgs", "gm/Id", "V", "1/V", group="gm/Id (Vgs)"
            )
        )
        if ok.any():
            result.add_scalar(
                "gm/Id_max", float(np.nanmax(ratio[ok])), "1/V", "weak-inversion limit of gm/Id"
            )


@register
class MosGain(TestBench):
    id = "mos.gain"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vg = ctx.values("vgs")
        Y, cur = ac_y_at_points(
            ctx,
            "g",
            ctx.pol * vg,
            _mos_bias(ctx, 0.0, s["vds"], s["vbs"]),
            ["g", "d"],
            [float(s["freq"])],
            "gain",
        )
        gm = Y[:, 0, 1, 0].real
        gds = Y[:, 0, 1, 1].real
        idd = ctx.pol * cur["d"]
        with np.errstate(divide="ignore", invalid="ignore"):
            gain = np.where(gds > 0, gm / gds, np.nan)
        result.curves += [
            Curve("gm", vg, gm, "Vgs", "gm", "V", "S", group="gm"),
            Curve("gds", vg, gds, "Vgs", "gds", "V", "S", log_y=True, group="gds"),
            Curve("gm/gds", vg, gain, "Vgs", "gm/gds", "V", "", log_y=True, group="intrinsic gain"),
            Curve("Id", vg, idd, "Vgs", "Id", "V", "A", log_y=True, group="Id"),
        ]
        if np.isfinite(gain).any():
            result.add_scalar(
                "gain_max", float(np.nanmax(gain)), "", "maximum intrinsic gain gm/gds"
            )


@register
class MosCap(TestBench):
    id = "mos.cap"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vg = ctx.values("vgs")
        f = float(s["freq"])
        roles = [r for r in ("g", "d", "s", "b") if ctx.dut.has_role(r)]
        idx = {r: i for i, r in enumerate(roles)}
        Y, _ = ac_y_at_points(
            ctx,
            "g",
            ctx.pol * vg,
            _mos_bias(ctx, 0.0, s["vds"], s["vbs"]),
            roles,
            [f],
            "capacitances",
        )
        w = 2 * np.pi * f

        def c(i: str, j: str) -> FloatArray:
            y = Y[:, 0, idx[i], idx[j]].imag / w
            return np.asarray(y if i == j else -y)

        defs = [("Cgg", "g", "g"), ("Cgd", "g", "d"), ("Cgs", "g", "s"), ("Cdd", "d", "d")]
        if "b" in idx:
            defs += [("Cgb", "g", "b"), ("Cdb", "d", "b")]
        for name, i, j in defs:
            if i in idx and j in idx:
                result.curves.append(
                    Curve(name, vg, c(i, j), "Vgs", name, "V", "F", group="capacitances")
                )
        result.notes.append(f"C_ij = Im(Y_ij)/w at f = {f:.3g} Hz (series resistance neglected)")


def _two_port_roles(ctx: Context, a: str, b: str) -> list[str]:
    return [a, b]


@register
class MosFt(TestBench):
    id = "mos.ft"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vg = ctx.values("vgs")
        f = ctx.values("freq")
        Y, cur = ac_y_at_points(
            ctx,
            "g",
            ctx.pol * vg,
            _mos_bias(ctx, 0.0, s["vds"], s["vbs"]),
            ["g", "d"],
            f,
            "fT / fmax",
        )
        _rf_points(ctx, result, f, Y, ctx.pol * cur["d"], "Vgs", vg)


@register
class MosMag(TestBench):
    id = "mos.mag"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        f = ctx.values("freq")
        Y = ac_y(ctx, _mos_bias(ctx, s["vgs"], s["vds"], s["vbs"]), ["g", "d"], f)
        _frequency_curves(result, f, Y, float(s["z0"]))
        e1 = unity_gain_frequency(f, twoport.h21(Y), power=False)
        e2 = unity_gain_frequency(f, twoport.mason_u(Y), power=True)
        result.add_scalar("fT", e1.value, "Hz", "from |h21|", valid=e1.valid)
        result.add_scalar("fmax", e2.value, "Hz", "from Mason's U", valid=e2.valid)


# --- BJT -----------------------------------------------------------------------------------------
def _bjt_bias(ctx: Context, vbe: float, vce: float, vbs: float) -> dict[str, float]:
    p = ctx.pol
    return {"c": p * vce, "b": p * vbe, "e": 0.0, "s": p * vbs}


@register
class BjtOp(TestBench):
    id = "bjt.op"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        ckt, sources = ctx.dut.circuit(_bjt_bias(ctx, s["vbe"], s["vce"], s["vbs"]))
        system = ckt.compile()
        op = solve_op(system)
        cur = {r: -float(op.x[system.branch(src)]) for r, src in sources.items()}
        result.tables["terminal currents"] = {
            "terminal": list(cur),
            "current [A]": list(cur.values()),
        }
        names, values = [], []
        for elem, ops in system.opvars(op.x).items():
            for k, v in ops.items():
                if isinstance(v, float):
                    names.append(f"{elem}.{k}" if len(system.osdi) > 1 else k)
                    values.append(v)
        result.tables["operating-point variables"] = {"name": names, "value": values}
        ic, ib = ctx.pol * cur["c"], ctx.pol * cur["b"]
        result.add_scalar("Ic", ic, "A", "collector current")
        result.add_scalar("Ib", ib, "A", "base current")
        result.checks += standard_checks(
            ctx.dut, _bjt_bias(ctx, s["vbe"], s["vce"], s["vbs"]), pair=("c", "b")
        )
        if ib > 0:
            result.add_scalar("beta", ic / ib, "", "DC current gain")


@register
class BjtGummel(TestBench):
    id = "bjt.gummel"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vbe = ctx.values("vbe")
        # Vce = Vbe + Vcb: the collector follows the base at constant Vcb through a second sweep
        # variable, so sweep Vbe with the collector set per point
        ic, ib = _sweep_with_tracking(ctx, vbe, lambda v: v + s["vcb"], s["vbs"])
        result.curves += [
            Curve("Ic", vbe, ic, "Vbe", "Ic", "V", "A", log_y=True, group="Gummel"),
            Curve("Ib", vbe, ib, "Vbe", "Ib", "V", "A", log_y=True, group="Gummel"),
        ]
        with np.errstate(divide="ignore", invalid="ignore"):
            beta = np.where(ib > 0, ic / ib, np.nan)
        result.curves.append(Curve("beta", vbe, beta, "Vbe", "Ic/Ib", "V", "", group="beta"))
        if np.isfinite(beta).any():
            result.add_scalar("beta_max", float(np.nanmax(beta)), "", "peak current gain")


def _sweep_with_tracking(
    ctx: Context, vbe: FloatArray, vce_of_vbe: object, vbs: float
) -> tuple[FloatArray, FloatArray]:
    """Ic, Ib along a Vbe sweep where Vce is a function of Vbe (continuation point by point)."""
    ckt, sources = ctx.dut.circuit(_bjt_bias(ctx, float(vbe[0]), 0.0, vbs))
    system = ckt.compile()
    from ..analysis.op import newton  # local import: only this bench needs the raw solver

    x = np.zeros(system.n)
    ic = np.zeros(len(vbe))
    ib = np.zeros(len(vbe))
    from ..analysis.op import Tolerances

    for k, v in enumerate(vbe):
        ctx.report(k / len(vbe), "Gummel sweep")
        system.set_dc(sources["b"], ctx.pol * float(v))
        system.set_dc(sources["c"], ctx.pol * float(vce_of_vbe(float(v))))  # type: ignore[operator]
        try:
            x, _, _ = newton(system, x, Tolerances())
        except Exception:
            x = solve_op(system).x
        ic[k] = ctx.pol * -x[system.branch(sources["c"])]
        ib[k] = ctx.pol * -x[system.branch(sources["b"])]
    return ic, ib


@register
class BjtBeta(TestBench):
    id = "bjt.beta"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vbe = ctx.values("vbe")
        cur, _, _, _ = sweep_currents(
            ctx, "b", ctx.pol * vbe, _bjt_bias(ctx, 0.0, s["vce"], s["vbs"]), roles=["c", "b"]
        )
        ic, ib = ctx.pol * cur["c"], ctx.pol * cur["b"]
        result.curves += [
            Curve("Ic", vbe, ic, "Vbe", "Ic", "V", "A", log_y=True, group="Ic, Ib"),
            Curve("Ib", vbe, ib, "Vbe", "Ib", "V", "A", log_y=True, group="Ic, Ib"),
        ]
        ok = (ib > 0) & (ic > 0)
        result.curves.append(
            Curve("beta", ic[ok], ic[ok] / ib[ok], "Ic", "Ic/Ib", "A", "", log_x=True, group="beta")
        )
        if ok.any():
            k = int(np.argmax(ic[ok] / ib[ok]))
            result.add_scalar("beta_max", float((ic[ok] / ib[ok])[k]), "", "peak current gain")
            result.add_scalar(
                "Ic_at_beta_max", float(ic[ok][k]), "A", "collector current at peak beta"
            )


@register
class BjtIcVce(TestBench):
    id = "bjt.ic_vce"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vce = ctx.values("vce")
        mode = str(s["mode"])
        if mode == "voltage":
            for vbe in ctx.values("vbe"):
                cur, _, _, _ = sweep_currents(
                    ctx, "c", ctx.pol * vce, _bjt_bias(ctx, vbe, 0.0, s["vbs"]), roles=["c"]
                )
                fam = _family("Vbe", vbe)
                result.curves.append(
                    Curve(
                        f"Ic, {fam}",
                        vce,
                        ctx.pol * cur["c"],
                        "Vce",
                        "Ic",
                        "V",
                        "A",
                        group="Ic",
                        family=fam,
                    )
                )
        else:
            from ..circuit.circuit import Circuit  # noqa: F401  (documentation of the dependency)

            for ib_val in ctx.values("ib"):
                ic = _sweep_const_ib(ctx, vce, float(ib_val), float(s["vbs"]))
                fam = _family("Ib", ib_val, "A")
                result.curves.append(
                    Curve(f"Ic, {fam}", vce, ic, "Vce", "Ic", "V", "A", group="Ic", family=fam)
                )
        result.notes.append(f"bias mode: constant {'Vbe' if mode == 'voltage' else 'Ib'}")


def _sweep_const_ib(ctx: Context, vce: FloatArray, ib: float, vbs: float) -> FloatArray:
    """Ic along a Vce sweep with the base driven by a current source (constant Ib)."""
    dut = ctx.dut
    ckt, sources = dut.circuit(_bjt_bias(ctx, 0.0, 0.0, vbs))
    # replace the base voltage source by a current source: rebuild without it
    base_port = dut.port("b")
    ckt.elements.pop(sources["b"].lower())
    ckt.isource("i_b", "0", base_port, dc=ctx.pol * ib)
    system = ckt.compile()
    from ..analysis.op import dc_sweep

    res = dc_sweep(system, sources["c"], ctx.pol * vce)
    return np.asarray(ctx.pol * -res.i(sources["c"]))


@register
class BjtEarly(TestBench):
    id = "bjt.early"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vce = ctx.values("vce")
        cur, _, _, _ = sweep_currents(
            ctx, "c", ctx.pol * vce, _bjt_bias(ctx, s["vbe"], 0.0, s["vbs"]), roles=["c"]
        )
        ic = ctx.pol * cur["c"]
        result.curves.append(
            Curve("Ic", vce, ic, "Vce", "Ic", "V", "A", group="Ic", family=_family("Vbe", s["vbe"]))
        )
        try:
            va, ic0 = early_voltage(vce, ic)
            result.add_scalar(
                "VA",
                va,
                "V",
                "Early voltage (line fit over the upper half of Vce)",
                valid=bool(np.isfinite(va) and va > 0),
            )
            result.add_scalar("Ic0", ic0, "A", "intercept of the fitted line at Vce = 0")
            result.curves.append(
                Curve(
                    "fit",
                    vce,
                    ic0 * (1 + vce / va) if np.isfinite(va) else vce * 0 + ic0,
                    "Vce",
                    "Ic",
                    "V",
                    "A",
                    group="Ic",
                )
            )
        except ValueError as exc:
            result.notes.append(str(exc))


@register
class BjtCap(TestBench):
    id = "bjt.cap"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vbe = ctx.values("vbe")
        f = float(s["freq"])
        roles = [r for r in ("b", "c", "e") if ctx.dut.has_role(r)]
        idx = {r: i for i, r in enumerate(roles)}
        Y, _ = ac_y_at_points(
            ctx,
            "b",
            ctx.pol * vbe,
            _bjt_bias(ctx, 0.0, s["vce"], s["vbs"]),
            roles,
            [f],
            "capacitances",
        )
        w = 2 * np.pi * f
        cbc = -Y[:, 0, idx["b"], idx["c"]].imag / w
        cbb = Y[:, 0, idx["b"], idx["b"]].imag / w
        result.curves += [
            Curve("Cbe+Cbc (Cbb)", vbe, cbb, "Vbe", "C", "V", "F", group="capacitances"),
            Curve("Cbc", vbe, cbc, "Vbe", "C", "V", "F", group="capacitances"),
            Curve("Cbe", vbe, cbb - cbc, "Vbe", "C", "V", "F", group="capacitances"),
        ]


@register
class BjtFt(TestBench):
    id = "bjt.ft"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        vbe = ctx.values("vbe")
        f = ctx.values("freq")
        Y, cur = ac_y_at_points(
            ctx,
            "b",
            ctx.pol * vbe,
            _bjt_bias(ctx, 0.0, s["vce"], s["vbs"]),
            ["b", "c"],
            f,
            "fT / fmax",
        )
        _rf_points(ctx, result, f, Y, ctx.pol * cur["c"], "Vbe", vbe)


@register
class BjtMag(TestBench):
    id = "bjt.mag"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        f = ctx.values("freq")
        Y = ac_y(ctx, _bjt_bias(ctx, s["vbe"], s["vce"], s["vbs"]), ["b", "c"], f)
        _frequency_curves(result, f, Y, float(s["z0"]))
        e1 = unity_gain_frequency(f, twoport.h21(Y), power=False)
        e2 = unity_gain_frequency(f, twoport.mason_u(Y), power=True)
        result.add_scalar("fT", e1.value, "Hz", "from |h21|", valid=e1.valid)
        result.add_scalar("fmax", e2.value, "Hz", "from Mason's U", valid=e2.valid)
