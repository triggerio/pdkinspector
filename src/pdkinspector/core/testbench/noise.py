# SPDX-License-Identifier: GPL-3.0-or-later
"""Noise test benches (FR-ANA-04, P6-3): current noise and its sources, flicker corner,
two-port noise parameters (NFmin, Rn, Yopt) versus frequency and versus bias.

All densities are one-sided. Noise currents are the short-circuit currents at the driven ports
(the ports are ideal voltage sources); the input-referred voltage noise of an active device is
``sqrt(S_i,out) / |Y21|``.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from ..analysis.noise import (
    K_BOLTZMANN,
    KIND_FLICKER,
    NoiseParameters,
    PortNoise,
    noise_parameters,
    port_noise_currents,
)
from ..analysis.op import dc_sweep, solve_op
from ..results import BenchResult, Curve
from ..selfcheck import check_nf_consistency, check_twiss
from .active import _bjt_bias, _mos_bias
from .framework import Context, FloatArray, TestBench, register
from .passive import _bias

Q_E = 1.602176634e-19
MAX_SOURCES = 8  # contribution curves shown individually; the rest is lumped


def noise_at_points(
    ctx: Context,
    sweep_role: str,
    values: Sequence[float] | FloatArray,
    bias: dict[str, float],
    port_roles: Sequence[str],
    freqs: Sequence[float] | FloatArray,
    progress_label: str = "",
) -> tuple[list[PortNoise], dict[str, FloatArray]]:
    """Port noise along a DC sweep of ``sweep_role`` and the DC terminal currents (into the DUT)."""
    ckt, sources = ctx.dut.circuit(bias)
    system = ckt.compile()
    sweep = dc_sweep(system, sources[sweep_role], values)
    ports = [sources[r] for r in port_roles]
    out: list[PortNoise] = []
    n = len(values)
    for k in range(n):
        ctx.report(k / n, progress_label)
        system.set_dc(sources[sweep_role], float(values[k]))
        out.append(port_noise_currents(system, sweep.x[k], freqs, ports))
    currents = {r: -np.asarray(sweep.i(src)) for r, src in sources.items()}
    return out, currents


def noise_at_bias(
    ctx: Context, bias: dict[str, float], port_roles: Sequence[str], freqs: FloatArray
) -> PortNoise:
    ckt, sources = ctx.dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    return port_noise_currents(system, op.x, freqs, [sources[r] for r in port_roles])


def _flicker_corner(f: FloatArray, flicker: FloatArray, rest: FloatArray) -> float:
    """Frequency (log interpolation) above which the flicker part falls below the rest."""
    if not np.any(flicker > 0):
        return float("nan")
    ratio = np.where(rest > 0, flicker / np.maximum(rest, 1e-300), np.inf)
    above = ratio >= 1.0
    if not above.any():
        return float("nan")
    if above.all():
        return float("inf")
    k = int(np.nonzero(above)[0][-1])  # last index still dominated by flicker
    if k + 1 >= len(f):
        return float("inf")
    r0, r1 = np.log(ratio[k]), np.log(ratio[k + 1])
    t = r0 / (r0 - r1)
    return float(np.exp(np.log(f[k]) + t * (np.log(f[k + 1]) - np.log(f[k]))))


def _contribution_curves(
    result: BenchResult, pn: PortNoise, row: int, label: str, group: str, unit: str
) -> FloatArray:
    """Plot the per-source contribution to the short-circuit current PSD of port ``row``.

    Returns the flicker part (sum over flicker sources) for the corner computation."""
    f = pn.freqs
    by: dict[str, FloatArray] = {}
    flicker = np.zeros(len(f))
    for k, s in enumerate(pn.sources):
        c = pn.contributions[:, k, row]
        by[s.label] = by.get(s.label, 0.0) + c
        if s.kind == KIND_FLICKER:
            flicker = flicker + c
    ranked = sorted(by.items(), key=lambda kv: -float(np.sum(kv[1])))
    shown, rest = ranked[:MAX_SOURCES], ranked[MAX_SOURCES:]
    for name, c in shown:
        if np.any(c > 0):
            result.curves.append(
                Curve(
                    f"{label}: {name}",
                    f,
                    np.sqrt(c),
                    "f",
                    label,
                    "Hz",
                    unit,
                    log_x=True,
                    log_y=True,
                    group=group,
                    family=name,
                )
            )
    if rest:
        lump = np.sum([c for _, c in rest], axis=0)
        if np.any(lump > 0):
            result.curves.append(
                Curve(
                    f"{label}: other",
                    f,
                    np.sqrt(lump),
                    "f",
                    label,
                    "Hz",
                    unit,
                    log_x=True,
                    log_y=True,
                    group=group,
                    family="other",
                )
            )
    return flicker


def _add_asd(
    result: BenchResult, f: FloatArray, psd: FloatArray, label: str, unit: str, group: str
) -> None:
    result.curves.append(
        Curve(
            label,
            f,
            np.sqrt(np.maximum(psd, 0.0)),
            "f",
            label,
            "Hz",
            unit,
            log_x=True,
            log_y=True,
            group=group,
        )
    )


def _drive_noise(
    ctx: Context,
    result: BenchResult,
    bias: dict[str, float],
    in_role: str,
    out_role: str,
    out_name: str,
    in_name: str,
) -> None:
    """Output current noise, input-referred voltage noise, contributions, flicker corner."""
    f = ctx.values("freq")
    pn = noise_at_bias(ctx, bias, [in_role, out_role], f)
    s_out = pn.CY[:, 1, 1].real
    y21 = pn.Y[:, 1, 0]
    _add_asd(result, f, s_out, f"{out_name} noise", "A/sqrt(Hz)", f"{out_name} noise current")
    _add_asd(
        result,
        f,
        s_out / np.maximum(np.abs(y21) ** 2, 1e-300),
        f"{in_name} noise (input-referred)",
        "V/sqrt(Hz)",
        "input-referred voltage noise",
    )
    flicker = _contribution_curves(
        result, pn, 1, f"{out_name} noise", "contributions", "A/sqrt(Hz)"
    )
    corner = _flicker_corner(f, flicker, s_out - flicker)
    result.add_scalar(
        "flicker_corner",
        corner,
        "Hz",
        "frequency at which flicker and all other noise contribute equally",
        valid=bool(np.isfinite(corner)),
    )
    fw = float(ctx.settings.get("f_white", 1e6))
    kw = int(np.argmin(np.abs(np.log(f / fw))))
    kt4 = 4 * K_BOLTZMANN * (ctx.dut.temperature + 273.15)
    gm = abs(y21[kw].real)
    white = float(s_out[kw] - flicker[kw])
    result.add_scalar(f"S_{out_role}_white", white, "A^2/Hz", f"non-flicker PSD at {f[kw]:.3g} Hz")
    if gm > 0:
        result.add_scalar(
            "gamma_eff",
            white / (kt4 * gm),
            "",
            f"non-flicker output PSD / (4kT |Re Y21|) at {f[kw]:.3g} Hz",
        )
    result.add_scalar(f"S_{out_role}_lowest", float(s_out[0]), "A^2/Hz", f"PSD at {f[0]:.3g} Hz")


def _nf_curves(
    result: BenchResult,
    par: NoiseParameters,
    z0: float,
    x: FloatArray,
    xl: str,
    xu: str,
    log_x: bool,
) -> None:
    ys = 1.0 / z0

    def add(label: str, y: FloatArray, unit: str, group: str) -> None:
        result.curves.append(
            Curve(
                label, x, np.asarray(y, dtype=float), xl, label, xu, unit, log_x=log_x, group=group
            )
        )

    add("NFmin", par.nfmin_db, "dB", "noise figure")
    add(f"NF({z0:g} ohm)", par.nf_db(ys), "dB", "noise figure")
    add("Rn", par.Rn, "ohm", "Rn")
    g = par.gamma_opt(z0)
    add("|Gamma_opt|", np.abs(g), "", "Gamma_opt")
    add("angle Gamma_opt", np.degrees(np.angle(g)), "deg", "Gamma_opt angle")
    add("Re Yopt", par.Yopt.real, "S", "Yopt")
    add("Im Yopt", par.Yopt.imag, "S", "Yopt")


def _nf_vs_f(ctx: Context, result: BenchResult, bias: dict[str, float], roles: list[str]) -> None:
    f = ctx.values("freq")
    pn = noise_at_bias(ctx, bias, roles, f)
    par = noise_parameters(pn.Y, pn.CY, f)
    z0 = float(ctx.settings["z0"])
    _nf_curves(result, par, z0, f, "f", "Hz", True)
    k = int(np.argmin(np.abs(np.log(f / float(ctx.settings.get("f_ref", 1e9))))))
    result.add_scalar("NFmin_ref", float(par.nfmin_db[k]), "dB", f"NFmin at {f[k]:.3g} Hz")
    result.add_scalar("Rn_ref", float(par.Rn[k]), "ohm", f"Rn at {f[k]:.3g} Hz")
    result.add_scalar(
        "NF50_ref", float(par.nf_db(1 / z0)[k]), "dB", f"NF({z0:g} ohm) at {f[k]:.3g} Hz"
    )
    result.checks.append(check_nf_consistency(par))


def _nf_vs_bias(
    ctx: Context,
    result: BenchResult,
    sweep_role: str,
    values: FloatArray,
    bias: dict[str, float],
    roles: list[str],
    drive_current: str,
) -> None:
    f = float(ctx.settings["freq"])
    pns, cur = noise_at_points(ctx, sweep_role, ctx.pol * values, bias, roles, [f], "noise figure")
    ic = np.abs(cur[drive_current])
    nfmin, rn, nf50, gopt = [], [], [], []
    z0 = float(ctx.settings["z0"])
    for pn in pns:
        par = noise_parameters(pn.Y, pn.CY, pn.freqs)
        nfmin.append(float(par.nfmin_db[0]))
        rn.append(float(par.Rn[0]))
        nf50.append(float(par.nf_db(1 / z0)[0]))
        gopt.append(float(np.abs(par.gamma_opt(z0)[0])))
    ok = ic > 0
    xlabel = "Id" if drive_current == "d" else "Ic"
    for label, y, unit, group in (
        ("NFmin", nfmin, "dB", "noise figure"),
        (f"NF({z0:g} ohm)", nf50, "dB", "noise figure"),
        ("Rn", rn, "ohm", "Rn"),
        ("|Gamma_opt|", gopt, "", "Gamma_opt"),
    ):
        result.curves.append(
            Curve(
                label, ic[ok], np.asarray(y)[ok], xlabel, label, "A", unit, log_x=True, group=group
            )
        )
    k = int(np.nanargmin(nfmin))
    result.add_scalar("NFmin_best", nfmin[k], "dB", f"lowest NFmin of the sweep at {f:.3g} Hz")
    result.add_scalar("current_at_NFmin_best", float(ic[k]), "A", "bias current at lowest NFmin")


# --- MOSFET --------------------------------------------------------------------------------------
@register
class MosNoise(TestBench):
    id = "mos.noise"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _drive_noise(
            ctx, result, _mos_bias(ctx, s["vgs"], s["vds"], s["vbs"]), "g", "d", "Id", "Vg"
        )


@register
class MosNf(TestBench):
    id = "mos.nf"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _nf_vs_f(ctx, result, _mos_bias(ctx, s["vgs"], s["vds"], s["vbs"]), ["g", "d"])


@register
class MosNfId(TestBench):
    id = "mos.nf_id"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _nf_vs_bias(
            ctx,
            result,
            "g",
            ctx.values("vgs"),
            _mos_bias(ctx, 0.0, s["vds"], s["vbs"]),
            ["g", "d"],
            "d",
        )


# --- BJT -----------------------------------------------------------------------------------------
@register
class BjtNoise(TestBench):
    id = "bjt.noise"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _drive_noise(
            ctx, result, _bjt_bias(ctx, s["vbe"], s["vce"], s["vbs"]), "b", "c", "Ic", "Vb"
        )


@register
class BjtNf(TestBench):
    id = "bjt.nf"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _nf_vs_f(ctx, result, _bjt_bias(ctx, s["vbe"], s["vce"], s["vbs"]), ["b", "c"])


@register
class BjtNfIc(TestBench):
    id = "bjt.nf_ic"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        s = ctx.settings
        _nf_vs_bias(
            ctx,
            result,
            "b",
            ctx.values("vbe"),
            _bjt_bias(ctx, 0.0, s["vce"], s["vbs"]),
            ["b", "c"],
            "c",
        )


# --- passives and diode --------------------------------------------------------------------------
def _one_port_noise(
    ctx: Context, result: BenchResult, role: str, v: float
) -> tuple[PortNoise, FloatArray]:
    f = ctx.values("freq")
    bias = _bias(ctx, role, v, ctx.settings.get("vb", 0.0))
    pn = noise_at_bias(ctx, bias, [role], f)
    s_i = pn.CY[:, 0, 0].real
    _add_asd(result, f, s_i, "current noise", "A/sqrt(Hz)", "short-circuit current noise")
    _contribution_curves(result, pn, 0, "current noise", "contributions", "A/sqrt(Hz)")
    return pn, s_i


@register
class ResNoise(TestBench):
    id = "res.noise"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        f = ctx.values("freq")
        pn, s_i = _one_port_noise(ctx, result, "p", float(ctx.settings["v"]))
        kt4 = 4 * K_BOLTZMANN * (ctx.dut.temperature + 273.15)
        gre = pn.Y[:, 0, 0].real
        excess = s_i / (kt4 * np.maximum(gre, 1e-300))
        result.curves.append(
            Curve(
                "S_i / (4kT Re Y)",
                f,
                excess,
                "f",
                "excess factor",
                "Hz",
                "",
                log_x=True,
                group="excess over thermal",
            )
        )
        result.add_scalar(
            "S_v_open",
            float(s_i[0] / max(abs(pn.Y[0, 0, 0]) ** 2, 1e-300)),
            "V^2/Hz",
            f"open-circuit voltage PSD at {f[0]:.3g} Hz",
        )
        result.add_scalar(
            "excess_lowest",
            float(excess[0]),
            "",
            "S_i / (4kT Re Y) at the lowest frequency (1 = thermal only)",
        )
        result.checks.append(
            check_twiss(
                ctx.dut, _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings.get("vb", 0.0))
            )
        )


@register
class CapNoise(TestBench):
    id = "cap.noise"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        f = ctx.values("freq")
        pn, s_i = _one_port_noise(ctx, result, "p", float(ctx.settings["v"]))
        kt4 = 4 * K_BOLTZMANN * (ctx.dut.temperature + 273.15)
        excess = s_i / (kt4 * np.maximum(pn.Y[:, 0, 0].real, 1e-300))
        result.curves.append(
            Curve(
                "S_i / (4kT Re Y)",
                f,
                excess,
                "f",
                "excess factor",
                "Hz",
                "",
                log_x=True,
                group="excess over thermal",
            )
        )
        result.checks.append(
            check_twiss(
                ctx.dut, _bias(ctx, "p", float(ctx.settings["v"]), ctx.settings.get("vb", 0.0))
            )
        )


@register
class DiodeNoise(TestBench):
    id = "diode.noise"

    def execute(self, ctx: Context, result: BenchResult) -> None:
        f = ctx.values("freq")
        v = float(ctx.settings["v"])
        bias = {"a": v, "k": 0.0}
        ckt, sources = ctx.dut.circuit(bias)
        system = ckt.compile()
        op = solve_op(system)
        i_dc = -float(op.x[system.branch(sources["a"])])
        pn = port_noise_currents(system, op.x, f, [sources["a"]])
        s_i = pn.CY[:, 0, 0].real
        _add_asd(result, f, s_i, "current noise", "A/sqrt(Hz)", "short-circuit current noise")
        _contribution_curves(result, pn, 0, "current noise", "contributions", "A/sqrt(Hz)")
        if abs(i_dc) > 0:
            result.curves.append(
                Curve(
                    "S_i / (2q|I|)",
                    f,
                    s_i / (2 * Q_E * abs(i_dc)),
                    "f",
                    "shot-noise factor",
                    "Hz",
                    "",
                    log_x=True,
                    group="shot-noise factor",
                )
            )
            result.add_scalar(
                "shot_factor_high_f",
                float(s_i[-1] / (2 * Q_E * abs(i_dc))),
                "",
                "S_i / 2q|I| at the highest frequency (1 = full shot noise)",
            )
        result.add_scalar("I_dc", i_dc, "A", "DC current at the bias voltage")
