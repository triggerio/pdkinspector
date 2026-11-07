# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden data for VER-OSDI-01/03: one OSDI instance, ideal voltage sources on all terminals.

For every case and every random bias point VACASK computes
* the operating point (terminal currents),
* the terminal admittance matrix at ω = 1 rad/s (one ``ac`` run per excited terminal), so that
  G = Re Y and C = Im Y,
* selected operating-point variables.

The VACASK side uses the Linux build of the same Verilog-A source compiled by the same
OpenVAF-Reloaded as the Windows libraries (models/build_models.py).

Usage::

    uv run python -m tools.refsim.osdi_single [case ...]
"""

from __future__ import annotations

import json
import math
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field

import numpy as np

from .docker import REPO, run_in_container, tool_versions
from .rawfile import read_raw

GOLDEN = REPO / "tests" / "golden" / "osdi_single"
WORK = REPO / "tools" / "refsim" / "work" / "osdi_single"
OMEGA_FREQ = 1.0 / (2.0 * math.pi)  # f such that ω = 1 rad/s
NPOINTS = 50
NNOISE = 10  # bias points with noise analysis (the first NNOISE points)
NOISE_FREQS = [10.0, 1e6, 1e9]

# Settings shared by the reference and pdkInspector sides.
# (VACASK does not converge with reltol=1e-12/abstol=1e-18 on some models: residual check.)
OPTIONS = {
    "temp": 27.0,
    "tnom": 27.0,
    "gmin": 1e-12,
    "reltol": 1e-10,
    "vntol": 1e-12,
    "abstol": 1e-14,
}

Bias = Callable[[np.random.Generator], dict[str, float]]


@dataclass
class Case:
    name: str
    lib: str  # models/osdi/<target>/<lib>.osdi
    module: str
    terminals: list[str]  # connected terminals, in module order
    model: dict[str, float | int | str] = field(default_factory=dict)
    instance: dict[str, float | int | str] = field(default_factory=dict)
    opvars: list[str] = field(default_factory=list)
    seed: int = 1
    # extra reference-simulator options (do not change the solution, only convergence checks)
    ref_options: dict[str, float | int | str] = field(default_factory=dict)


def u(rng: np.random.Generator, lo: float, hi: float) -> float:
    return float(rng.uniform(lo, hi))


def mos_bias(vdd: float, pmos: bool = False) -> Bias:
    def f(rng: np.random.Generator) -> dict[str, float]:
        vs = u(rng, 0.0, 0.2 * vdd)
        vb = vs - u(rng, 0.0, 0.5)
        vg = u(rng, -0.2, vdd)
        vd = u(rng, -0.1, vdd)
        if pmos:
            return {"d": -vd, "g": -vg, "s": -vs, "b": -vb}
        return {"d": vd, "g": vg, "s": vs, "b": vb}

    return f


def bjt_bias_max(vbe_max: float) -> Bias:
    def f(rng: np.random.Generator) -> dict[str, float]:
        vb = u(rng, 0.3, vbe_max)
        vc = u(rng, 0.0, 3.0)
        vs = u(rng, -1.0, 0.0)
        return {"c": vc, "b": vb, "e": 0.0, "s": vs}

    return f


bjt_bias = bjt_bias_max(0.95)


def diode_bias(rng: np.random.Generator) -> dict[str, float]:
    return {"a": u(rng, -3.0, 0.85), "c": 0.0}


def two_term(lo: float, hi: float) -> Bias:
    def f(rng: np.random.Generator) -> dict[str, float]:
        return {"p": u(rng, lo, hi), "n": u(rng, lo, hi), "s": u(rng, -1.0, 0.0)}

    return f


# Bias functions are keyed by terminal *role*; ROLE maps module terminals to roles.
CASES: list[tuple[Case, dict[str, str], Bias]] = [
    (
        Case(
            "test_poly_g",
            "test_poly_g",
            "poly_g",
            ["p", "n"],
            model={"a1": 1e-3, "a2": 2e-3, "a3": 3e-3},
        ),
        {"p": "p", "n": "n"},
        two_term(-1.0, 1.0),
    ),
    (
        Case(
            "test_exp_diode",
            "test_exp_diode",
            "exp_diode",
            ["a", "c"],
            model={"is": 1e-15, "vt": 0.025, "kf": 1e-12, "af": 1.2},
        ),
        {"a": "a", "c": "c"},
        diode_bias,
    ),
    (
        Case("test_noisy_r", "test_noisy_r", "noisy_r", ["p", "n"], model={"r": 1e3}),
        {"p": "p", "n": "n"},
        two_term(-1.0, 1.0),
    ),
    (
        Case(
            "diode",
            "diode",
            "sp_diode",
            ["a", "c"],
            model={
                "is": 1e-14,
                "n": 1.05,
                "rs": 5.0,
                "cjo": 1e-12,
                "vj": 0.7,
                "m": 0.4,
                "tt": 1e-11,
                "bv": 10.0,
                "ibv": 1e-6,
            },
            opvars=["vd", "gd", "cd"],
        ),
        {"a": "a", "c": "c"},
        diode_bias,
    ),
    (
        Case(
            "bjt",
            "bjt",
            "sp_bjt",
            ["c", "b", "e", "sub"],
            model={
                "type": 1,
                "is": 1e-16,
                "bf": 120.0,
                "br": 2.0,
                "vaf": 60.0,
                "ikf": 0.02,
                "rb": 80.0,
                "rbm": 20.0,
                "irb": 1e-4,
                "re": 1.0,
                "rc": 15.0,
                "cje": 2e-14,
                "cjc": 1e-14,
                "cjs": 2e-14,
                "tf": 3e-12,
                "tr": 1e-9,
                "xtf": 2.0,
                "vtf": 3.0,
                "itf": 0.05,
            },
        ),
        {"c": "c", "b": "b", "e": "e", "sub": "s"},
        bjt_bias,
    ),
    (
        Case(
            "bsim4v8_n",
            "bsim4v8",
            "sp_bsim4v8",
            ["d", "g", "s", "b"],
            model={"type": 1},
            instance={"l": 0.13e-6, "w": 1e-6},
            opvars=["id", "gm", "gds", "vth", "cgg"],
        ),
        {"d": "d", "g": "g", "s": "s", "b": "b"},
        mos_bias(1.2),
    ),
    (
        Case(
            "bsim4v8_p",
            "bsim4v8",
            "sp_bsim4v8",
            ["d", "g", "s", "b"],
            model={"type": -1},
            instance={"l": 0.13e-6, "w": 2e-6},
            seed=2,
        ),
        {"d": "d", "g": "g", "s": "s", "b": "b"},
        mos_bias(1.2, pmos=True),
    ),
    (
        Case(
            "psp103_n",
            "psp103",
            "PSP103VA",
            ["D", "G", "S", "B"],
            model={"TYPE": 1},
            instance={"L": 0.13e-6, "W": 1e-6},
            opvars=["ids", "gm", "gds", "vth", "cgg"],
        ),
        {"D": "d", "G": "g", "S": "s", "B": "b"},
        mos_bias(1.2),
    ),
    (
        Case(
            "psp103_p",
            "psp103",
            "PSP103VA",
            ["D", "G", "S", "B"],
            model={"TYPE": -1},
            instance={"L": 0.13e-6, "W": 2e-6},
            seed=2,
        ),
        {"D": "d", "G": "g", "S": "s", "B": "b"},
        mos_bias(1.2, pmos=True),
    ),
    (
        Case(
            "psp103_nqs_n",
            "psp103_nqs",
            "PSPNQS103VA",
            ["D", "G", "S", "B"],
            model={"TYPE": 1, "SWNQS": 5},
            instance={"L": 0.5e-6, "W": 1e-6},
            seed=3,
        ),
        {"D": "d", "G": "g", "S": "s", "B": "b"},
        mos_bias(1.2),
    ),
    (
        Case(
            "vbic_3t",
            "vbic_1p3_3t",
            "vbic13",
            ["c", "b", "e"],
            model={
                "is": 1e-17,
                "ibei": 1e-19,
                "rbx": 20.0,
                "rbi": 40.0,
                "re": 2.0,
                "rcx": 10.0,
                "rci": 20.0,
                "cje": 1e-14,
                "cjc": 5e-15,
                "tf": 1e-12,
            },
        ),
        {"c": "c", "b": "b", "e": "e"},
        bjt_bias,
    ),
    (
        Case(
            "vbic_4t_sh",
            "vbic_1p3_4t",
            "vbic13_4t",
            ["c", "b", "e", "s"],
            model={
                "is": 1e-17,
                "ibei": 1e-19,
                "rbx": 20.0,
                "rbi": 40.0,
                "re": 2.0,
                "rcx": 10.0,
                "rci": 20.0,
                "cje": 1e-14,
                "cjc": 5e-15,
                "cjcp": 1e-14,
                "tf": 1e-12,
                "rth": 2000.0,
                "cth": 1e-12,
                "isp": 1e-18,
            },
            seed=4,
            # residual at the substrate node stalls at ~1e-14 A while the update is ~1e-17 V
            ref_options={"nr_residualcheck": 0},
        ),
        {"c": "c", "b": "b", "e": "e", "s": "s"},
        bjt_bias_max(0.85),
    ),
    (
        Case(
            "r3_cmc",
            "r3_cmc",
            "r3_cmc",
            ["n1", "nc", "n2"],
            model={"rsh": 100.0},
            instance={"w": 1e-6, "l": 10e-6},
        ),
        {"n1": "p", "nc": "s", "n2": "n"},
        two_term(-2.0, 2.0),
    ),
]


def fmt(v: float | int | str) -> str:
    if isinstance(v, str):
        return f'"{v}"'
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def netlist(case: Case, points: list[dict[str, float]]) -> str:
    lib = f"../../../../../models/osdi/linux_x64/{case.lib}.osdi"
    L = [f"VER-OSDI {case.name}", "ground 0", f'load "{lib}"', "model vsource vsource"]
    mparams = " ".join(f"{k.lower()}={fmt(v)}" for k, v in case.model.items())
    L.append(f"model dutm {case.module.lower()} {mparams}")
    for t in (t.lower() for t in case.terminals):
        L.append(f"v_{t} (n_{t} 0) vsource dc=0 mag=0")
    iparams = " ".join(f"{k.lower()}={fmt(v)}" for k, v in case.instance.items())
    nodes = " ".join(f"n_{t.lower()}" for t in case.terminals)
    L.append(f"dut ({nodes}) dutm {iparams}")
    L.append("control")
    opts = {**OPTIONS, **case.ref_options}
    L.append(
        "  options " + " ".join(f"{k}={fmt(v)}" for k, v in opts.items()) + ' rawfile="binary"'
    )
    saves = " ".join(f"p(dut, {o.lower()})" for o in case.opvars)
    L.append(f"  save default {saves}".rstrip())
    for k, pt in enumerate(points):
        for t in case.terminals:
            L.append(f'  alter instance("v_{t.lower()}") dc={fmt(pt[t])} mag=0')
        L.append(f"  analysis op{k} op")
        for j, t in enumerate(case.terminals):
            if j > 0:
                L.append(f'  alter instance("v_{case.terminals[j - 1].lower()}") mag=0')
            L.append(f'  alter instance("v_{t.lower()}") mag=1')
            L.append(f"  analysis ac{k}_{j} ac values=[{OMEGA_FREQ!r}]")
        L.append(f'  alter instance("v_{case.terminals[-1].lower()}") mag=0')
    L.append("endc")
    return "\n".join(L) + "\n"


def noise_netlist(case: Case, points: list[dict[str, float]]) -> str:
    """Short-circuit noise current at each terminal, sensed by a 1-ohm CCVS on its source."""
    base = netlist(case, []).splitlines()
    ctl = base.index("control")
    L = base[:ctl]
    L.append("model ccvs ccvs")
    for t in (t.lower() for t in case.terminals):
        L.append(f'h_{t} (out_{t} 0) ccvs ctlinst="v_{t}" gain=1')
    L.append("control")
    L.append(base[ctl + 1])  # options
    L.append("  save full")
    freqs = ", ".join(repr(f) for f in NOISE_FREQS)
    for k, pt in enumerate(points):
        for t in case.terminals:
            L.append(f'  alter instance("v_{t.lower()}") dc={fmt(pt[t])} mag=0')
        for j, t in enumerate(t.lower() for t in case.terminals):
            L.append(f'  analysis nz{k}_{j} noise out="out_{t}" in="v_{t}" values=[{freqs}]')
    L.append("endc")
    return "\n".join(L) + "\n"


def generate(case: Case, roles: dict[str, str], bias: Bias) -> dict[str, object]:
    rng = np.random.default_rng(case.seed)
    points = []
    for _ in range(NPOINTS):
        b = bias(rng)
        points.append({t: b[roles[t]] for t in case.terminals})
    wd = WORK / case.name
    wd.mkdir(parents=True, exist_ok=True)
    for old in wd.iterdir():
        if old.is_file():
            old.unlink()
    (wd / "dut.sim").write_text(netlist(case, points))
    (wd / "dut_noise.sim").write_text(noise_netlist(case, points[:NNOISE]))
    t0 = time.time()
    res = run_in_container("vacask dut.sim && vacask dut_noise.sim", wd)
    if res.returncode != 0 or "aborted" in res.stdout or "failed" in res.stdout.lower():
        raise RuntimeError(
            f"{case.name}: vacask failed\n{res.stdout[-4000:]}\n{res.stderr[-4000:]}"
        )
    nt = len(case.terminals)
    V = np.array([[p[t] for t in case.terminals] for p in points])
    current = np.zeros((NPOINTS, nt))
    Y = np.zeros((NPOINTS, nt, nt), dtype=complex)
    ops: dict[str, list[float]] = {o: [] for o in case.opvars}
    for k in range(NPOINTS):
        op = read_raw(wd / f"op{k}.raw")[0]
        for i, t in enumerate(case.terminals):
            current[k, i] = -float(op[f"v_{t.lower()}:flow(br)"][0].real)
        for o in case.opvars:
            ops[o].append(float(op[f"dut.{o.lower()}"][0].real))
        for j in range(nt):
            ac = read_raw(wd / f"ac{k}_{j}.raw")[0]
            for i, t in enumerate(case.terminals):
                Y[k, i, j] = -complex(ac[f"v_{t.lower()}:flow(br)"][0])
    # noise: onoise[k, j, f] and per-source contributions contrib[k, j, s, f]
    nf = len(NOISE_FREQS)
    first = read_raw(wd / "nz0_0.raw")[0]
    src_names = sorted(
        n[len("n(dut,") : -1] for n in first.names if n.startswith("n(dut,") and n.endswith(")")
    )
    onoise = np.zeros((NNOISE, nt, nf))
    contrib = np.zeros((NNOISE, nt, len(src_names), nf))
    for k in range(NNOISE):
        for j in range(nt):
            nz = read_raw(wd / f"nz{k}_{j}.raw")[0]
            onoise[k, j] = nz["onoise"].real
            for si, sn in enumerate(src_names):
                contrib[k, j, si] = nz[f"n(dut,{sn})"].real
    out = GOLDEN / case.name
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        out / "vacask.npz",
        v=V,
        i=current,
        y=Y,
        noise_freqs=np.array(NOISE_FREQS),
        onoise=onoise,
        noise_contrib=contrib,
        noise_sources=np.array(src_names),
        **{f"opvar_{o}": np.array(vals) for o, vals in ops.items()},
    )
    shutil.copy(wd / "dut.sim", out / "dut.sim")
    shutil.copy(wd / "dut_noise.sim", out / "dut_noise.sim")
    manifest = json.loads((REPO / "models" / "osdi" / "manifest.json").read_text())
    meta = {
        "case": asdict(case),
        "omega": 1.0,
        "options": OPTIONS,
        "npoints": NPOINTS,
        "nnoise": NNOISE,
        "osdi": manifest["models"][case.lib],
        "compiler": manifest["compiler"],
        "runtime_s": round(time.time() - t0, 2),
    }
    return meta


def main(argv: list[str]) -> int:
    versions = tool_versions()
    selected = set(argv)
    for case, roles, bias in CASES:
        if selected and case.name not in selected:
            continue
        print(f"{case.name} ...", end=" ", flush=True)
        meta = generate(case, roles, bias)
        meta["tools"] = versions
        (GOLDEN / case.name / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
        print(f"ok ({meta['runtime_s']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
