# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference netlists (FR-EXP-05): the plot of a bench in an external simulator.

``plan_bench`` turns a bench and its settings into explicit sweeps / AC runs with absolute port
voltages; ``ngspice_deck`` writes the flat netlist the engine itself simulates (``ngspice.py``),
the ideal bias sources of the device under test and the ngspice control section for the plan, so a
user can reproduce every curve outside pdkInspector. The same functions generate the golden data
of the verification (``tools/refsim/ngspice_bench.py``): what is exported is what was verified
(VER-EXP-02).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from ..session import DeviceUnderTest
from ..testbench import get_bench
from ..testbench.framework import polarity
from .ngspice import emit


@dataclass(frozen=True)
class Sweep:
    """A DC sweep of one role with the other roles fixed (absolute port voltages)."""

    key: str
    role: str
    values: tuple[float, ...]
    bias: dict[str, float]
    out_roles: tuple[str, ...]


@dataclass(frozen=True)
class AcRun:
    """Admittance matrix over ``ports`` (roles) at a DC point."""

    key: str
    bias: dict[str, float]
    ports: tuple[str, ...]
    freqs: tuple[float, ...]
    sense: str = ""  # role whose current noise ngspice's .noise measures through an F source
    noise: bool = False  # ngspice ``sp`` with noise: Y, noise correlation, NF, NFmin, Rn, Sopt


@dataclass(frozen=True)
class Plan:
    pol: float
    settings: dict[str, Any]
    sweeps: tuple[Sweep, ...] = ()
    ac: tuple[AcRun, ...] = ()


def _values(spec: Any) -> np.ndarray:
    if isinstance(spec, dict):
        n = int(spec["points"])
        a, b = float(spec["start"]), float(spec["stop"])
        return np.geomspace(a, b, n) if spec.get("log") else np.linspace(a, b, n)
    if isinstance(spec, list | tuple):
        return np.asarray([float(v) for v in spec])
    return np.asarray([float(spec)])


def _t(a: Any) -> tuple[float, ...]:
    return tuple(float(x) for x in a)


def plan_bench(bench_id: str, dut: DeviceUnderTest, settings: dict[str, Any] | None = None) -> Plan:
    """Explicit sweeps / AC runs (absolute port voltages) of a bench on a device."""
    bench = get_bench(bench_id)
    s, _ = bench.resolve_settings(dut, settings)
    pol = float(polarity(dut))
    sweeps: list[Sweep] = []
    ac: list[AcRun] = []
    b = bench_id
    if b == "mos.id_vgs":
        vg = pol * _values(s["vgs"])
        for vds in _values(s["vds"]):
            bias = {"d": float(pol * vds), "g": 0.0, "s": 0.0, "b": pol * s["vbs"]}
            sweeps.append(Sweep(f"vds={vds:.3g}", "g", _t(vg), bias, ("d",)))
    elif b == "mos.id_vds":
        vd = pol * _values(s["vds"])
        for vgs in _values(s["vgs"]):
            bias = {"d": 0.0, "g": float(pol * vgs), "s": 0.0, "b": pol * s["vbs"]}
            sweeps.append(Sweep(f"vgs={vgs:.3g}", "d", _t(vd), bias, ("d",)))
    elif b == "bjt.beta":
        vb = pol * _values(s["vbe"])
        bias = {"c": pol * s["vce"], "b": 0.0, "e": 0.0, "s": pol * s["vbs"]}
        sweeps.append(Sweep("beta", "b", _t(vb), bias, ("c", "b")))
    elif b == "mos.mag":
        bias = {"d": pol * s["vds"], "g": pol * s["vgs"], "s": 0.0, "b": pol * s["vbs"]}
        ac.append(AcRun("y", bias, ("g", "d"), _t(_values(s["freq"]))))
    elif b == "bjt.mag":
        bias = {"c": pol * s["vce"], "b": pol * s["vbe"], "e": 0.0, "s": pol * s["vbs"]}
        ac.append(AcRun("y", bias, ("b", "c"), _t(_values(s["freq"]))))
    elif b in ("mos.noise", "mos.nf"):
        bias = {"d": pol * s["vds"], "g": pol * s["vgs"], "s": 0.0, "b": pol * s["vbs"]}
        ac.append(AcRun("noise", bias, ("g", "d"), _t(_values(s["freq"])), "d", True))
    elif b in ("bjt.noise", "bjt.nf"):
        bias = {"c": pol * s["vce"], "b": pol * s["vbe"], "e": 0.0, "s": pol * s["vbs"]}
        ac.append(AcRun("noise", bias, ("b", "c"), _t(_values(s["freq"])), "c", True))
    elif b in ("res.noise", "cap.noise"):
        bias = {"p": float(s["v"]), "n": 0.0, "b": float(s["vb"])}
        # ngspice's sp needs two ports: with n as port 2 at 0 V, entry (1, 1) is the one-port value
        ac.append(AcRun("noise", bias, ("p", "n"), _t(_values(s["freq"])), "p", True))
    elif b in ("res.z_vs_f", "cap.q_vs_f"):
        bias = {"p": float(s["v"]), "n": 0.0, "b": float(s["vb"])}
        ac.append(AcRun("y", bias, ("p",), _t(_values(s["freq"]))))
    elif b == "res.r_vs_v":
        bias = {"p": 0.0, "n": 0.0, "b": float(s["vb"])}
        sweeps.append(Sweep("r", "p", _t(_values(s["v"])), bias, ("p",)))
    elif b == "cap.c_vs_v":
        for k, v in enumerate(_values(s["v"])):
            bias = {"p": float(v), "n": 0.0, "b": float(s["vb"])}
            ac.append(AcRun(f"v{k}", bias, ("p",), (float(s["freq"]),)))
    else:
        raise ValueError(f"no reference plan for bench {b}")
    return Plan(pol, s, tuple(sweeps), tuple(ac))


def ngspice_deck(title: str, dut: DeviceUnderTest, pl: Plan) -> str:
    """The complete ngspice deck (netlist, sources, control section) of a plan."""
    first = (pl.sweeps[0].bias if pl.sweeps else pl.ac[0].bias) if (pl.sweeps or pl.ac) else {}
    names = dut.source_plan(first)
    lines = [emit(dut.flat, title=f"bench {title}", temperature=dut.temperature).rstrip("\n")]
    noise_run = next((r for r in pl.ac if r.noise), None)

    def portspec(role: str) -> str:
        if noise_run is None or role not in noise_run.ports:
            return ""
        return f" portnum {noise_run.ports.index(role) + 1} z0 50"

    lines += [f"{n} {port} 0 dc {v!r} ac 0{portspec(role)}" for n, role, port, v in names]
    if noise_run is not None:
        sense = next(n for n, role, _, _ in names if role == noise_run.sense)
        # current-noise probe for .noise: the current through the sense source, mirrored into 1 kohm
        lines += [f"fnz 0 nzo {sense} 1", "rnz nzo 0 1k noisy=0"]
    ctl = [".control", "set numdgt=17", "set wr_vecnames"]
    lines.append(".options reltol=1e-9 vntol=1e-12 abstol=1e-15 itl1=500 itl2=500")
    src_of = {role: n for n, role, _, _ in reversed(names)}  # first source of every role

    def set_dc(bias: dict[str, float]) -> None:
        for n, role, _, _ in names:
            if role in bias:
                ctl.append(f"alter {n} dc = {float(bias[role])!r}")

    for k, sw in enumerate(pl.sweeps):
        set_dc(sw.bias)
        v = sw.values
        step = (v[-1] - v[0]) / (len(v) - 1)
        ctl.append(f"dc {src_of[sw.role]} {v[0]!r} {v[-1]!r} {step!r}")
        ctl.append(f"wrdata sw_{k}.txt " + " ".join(f"i({src_of[r]})" for r in sw.out_roles))
    for k, run in enumerate(pl.ac):
        set_dc(run.bias)
        f = run.freqs
        if len(f) == 1:
            span = f"lin 1 {f[0]!r} {f[0]!r}"
        else:
            span = f"dec {round((len(f) - 1) / math.log10(f[-1] / f[0]))} {f[0]!r} {f[-1]!r}"
        if run.noise:
            n = len(run.ports)
            for nm, role, _, _ in names:
                ctl.append(f"alter {nm} acmag = {1 if role == run.ports[0] else 0}")
            ctl.append(f"noise v(nzo) {src_of[run.ports[0]]} {span} 1")
            ctl.append("setplot noise1")
            ctl.append(f"wrdata nz_{k}.txt onoise_spectrum")
            for nm, _, _, _ in names:
                ctl.append(f"alter {nm} acmag = 0")
            ctl.append(f"sp {span} 1")
            ctl.append(f"wrdata sp_{k}.txt " + " ".join(noise_vectors(n)))
            continue
        for j, port in enumerate(run.ports):
            for src, _, _, _ in names:
                ctl.append(f"alter {src} acmag = {1 if src == src_of[port] else 0}")
            ctl.append(f"ac {span}")
            ctl.append(f"wrdata ac_{k}_{j}.txt " + " ".join(f"i({src_of[r]})" for r in run.ports))
    ctl += [".endc", ".end"]
    return "\n".join(lines + ctl) + "\n"


def noise_vectors(n: int) -> list[str]:
    """Vectors written by ngspice's ``sp ... 1``: Y, noise correlation Cy, and for two-ports
    NF [dB], NFmin [dB], Rn [ohm], Sopt (reflection coefficient, z0 = 50 ohm)."""
    ij = [(i, j) for i in range(1, n + 1) for j in range(1, n + 1)]
    out = [f"Y_{i}_{j}" for i, j in ij] + [f"Cy_{i}_{j}" for i, j in ij]
    return out + (["NF", "NFmin", "Rn", "SOpt"] if n == 2 else [])


#: benches the reference export can reproduce (DC sweeps, Y parameters, noise)
SUPPORTED_BENCHES = (
    "mos.id_vgs",
    "mos.id_vds",
    "bjt.beta",
    "mos.mag",
    "bjt.mag",
    "mos.noise",
    "mos.nf",
    "bjt.noise",
    "bjt.nf",
    "res.noise",
    "cap.noise",
    "res.z_vs_f",
    "cap.q_vs_f",
    "res.r_vs_v",
    "cap.c_vs_v",
)


class ReferenceExportError(ValueError):
    """The bench cannot be exported as a reference netlist."""


def reference_netlist(
    bench_id: str,
    dut: DeviceUnderTest,
    settings: dict[str, Any] | None = None,
    *,
    simulator: str = "ngspice",
    level_db: float | None = None,
) -> str:
    """A ready-to-run deck that reproduces the data of ``bench_id`` (FR-EXP-05).

    The header says what was exported and how to run it; ``wrdata`` files named in the control
    section hold the raw vectors (terminal currents of the DC sweeps, one file per AC excitation,
    noise spectra and S/noise parameters of ngspice's ``sp`` analysis).
    """
    from ... import __version__

    if simulator == "vacask":
        return vacask_hb_netlist(bench_id, dut, settings, level_db)
    if simulator != "ngspice":
        raise ReferenceExportError(f"unknown simulator {simulator!r} (ngspice, vacask)")
    if bench_id not in SUPPORTED_BENCHES:
        raise ReferenceExportError(
            f"no reference netlist for {bench_id}; supported: "
            f"{', '.join(SUPPORTED_BENCHES + HB_BENCHES)} (HB with simulator='vacask')"
        )
    pl = plan_bench(bench_id, dut, settings)
    body = ngspice_deck(f"{dut.device.name} / {bench_id}", dut, pl)
    prov = dut.provenance()
    header = [
        f"* pdkInspector {__version__}: reference deck of bench {bench_id}",
        f"* device {dut.device.name}, corner {dut.corner}, {dut.temperature:g} degC, "
        f"instance {dut.params}",
        "* run: ngspice -b this_file.cir  (OSDI-capable ngspice for the PSP/VBIC/R3 models)",
        "* The control section writes the raw vectors with wrdata (sw_*: DC sweeps of the plan,",
        "* ac_<run>_<port>: current of every port for 1 V AC at one port = column of Y,",
        "* nz_*/sp_*: noise spectra and Y/Cy/NF/NFmin/Rn/Sopt of ngspice sp).",
    ]
    for f in prov.get("model_files", []):  # type: ignore[attr-defined]
        header.append(f"* model file sha256 {f['sha256'][:16]}  {Path(str(f['path'])).name}")
    title, _, rest = body.partition("\n")  # the first line of a SPICE deck is its title
    return title + "\n" + "\n".join(header) + "\n" + rest


#: harmonic-balance benches: reproduced in VACASK ``hb`` (ngspice has no multi-tone HB)
HB_BENCHES = ("mos.hb", "mos.im3", "bjt.hb", "bjt.im3")
#: HB residuals have a rounding floor (1 uF blocking capacitor at GHz: ~3e-12 A); tighter
#: tolerances than these do not converge in VACASK (see docs/validation/phase7.md)
VACASK_HB_OPTIONS = {"gmin": 1e-12, "reltol": 1e-7, "vntol": 1e-8, "abstol": 1e-10}


def vacask_hb_netlist(
    bench_id: str,
    dut: DeviceUnderTest,
    settings: dict[str, Any] | None = None,
    level_db: float | None = None,
) -> str:
    """VACASK deck of the HB test rig of ``bench_id`` at one drive level (default: the highest).

    One tone for ``*.hb``, two for ``*.im3`` (a series chain of sine sources, diamond truncation
    of the bench's order). The ``load`` lines name the compiled OSDI files; put the Linux builds
    (``models/osdi/linux_x64``) next to the netlist.
    """
    from ... import __version__
    from ..testbench.framework import Context
    from ..testbench.linearity import _Hb
    from .vacask import fmt, to_vacask

    if bench_id not in HB_BENCHES:
        raise ReferenceExportError(
            f"no VACASK reference for {bench_id}; supported: {', '.join(HB_BENCHES)}"
        )
    bench = get_bench(bench_id)
    assert isinstance(bench, _Hb)
    resolved, vdd = bench.resolve_settings(dut, settings)
    ctx = Context(dut, resolved, vdd, polarity(dut))
    rig = bench.rig(ctx)
    levels = ctx.values("drive_db")
    level = float(levels[-1] if level_db is None else level_db)
    f1 = float(resolved["freq"])
    tones: tuple[float, ...]
    if bench_id.endswith(".im3"):
        order = int(resolved["order"])
        tones = (f1, f1 + float(resolved["spacing"]))
        harm = f'[{order}, {order}] immax={order} truncate="diamond"'
    else:
        tones = (f1,)
        harm = f'[{int(resolved["nharm"])}] truncate="box"'
    amp = rig.drive_amplitude(level)
    control = [
        'options rawfile="binary"',
        "save default",
        f"analysis hb1 hb freq=[{', '.join(fmt(f) for f in tones)}] nharm={harm} samplefac=8",
    ]
    try:
        text = to_vacask(
            rig.system.circuit,
            lambda m: m.device.library.path.name,
            control,
            options=dict(VACASK_HB_OPTIONS),
            sines={rig.drive: [(amp, f) for f in tones]},
        )
    except ValueError as exc:  # behavioural elements, resistor temperature coefficients
        raise ReferenceExportError(str(exc)) from None
    title, _, rest = text.partition("\n")
    header = [
        f"// pdkInspector {__version__}: VACASK reference of bench {bench_id}",
        f"// device {dut.device.name}, corner {dut.corner}, {dut.temperature:g} degC, "
        f"instance {dut.params}",
        f"// drive level {level:g} {rig.input_unit} per tone = {amp:.6g} V peak EMF, "
        f"source resistance {rig.rs:g} ohm",
        "// sine sources are A*sin(wt): the cosine phasor of the engine has phase -90 degrees",
        "// run: vacask this_file.sim  (OSDI files next to it); phasors are in hb1.raw",
    ]
    return title + "\n" + "\n".join(header) + "\n" + rest
