# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-REF-HB: harmonic balance of the linearity test rigs, pdkInspector engine vs. VACASK `hb`.

Each case builds the same rig as the linearity benches (bias network, source resistance, blocking
capacitor, output short) for a device of the verification matrix. The engine solves it in the
tests; this module writes the identical circuit as a VACASK netlist (sine sources, ``analysis hb``)
and stores the phasors VACASK computes, per drive level.

    uv run python -m tools.refsim.hb_cases [case ...]

Conventions: our tone phasor ``A e^{j phi}`` is a cosine; VACASK's ``sine`` is ``A sin(wt)``, so the
engine is driven with phase -pi/2. VACASK's spectrum is the non-negative half plane of the same
index set; lines are matched by frequency.
"""

from __future__ import annotations

import json
import math
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from pdkinspector.core.analysis.hb import Drive, HarmonicBalance, HbSolution, HbSpec
from pdkinspector.core.export.vacask import fmt, relative_osdi, to_vacask
from pdkinspector.core.session import DeviceUnderTest
from pdkinspector.core.testbench.framework import Context, nominal_supply, polarity
from pdkinspector.core.testbench.linearity import Rig, build_rig
from tools.effects_matrix import TARGET_BY_NAME, build

from .docker import REPO, run_in_container, tool_versions
from .rawfile import read_raw

GOLDEN = REPO / "tests" / "golden" / "hb"
WORK = REPO / "tools" / "refsim" / "work" / "hb"
# the tolerances of the DC/AC references (1e-10 / 1e-12 / 1e-14) are below the rounding noise of
# an HB residual (1000 S internal shorts, 1 uF blocking capacitor): VACASK does not converge there
OPTIONS: dict[str, float | int | str] = {
    "gmin": 1e-12,
    "reltol": 1e-7,
    "vntol": 1e-8,
    "abstol": 1e-10,
}
TONE_PHASE = -math.pi / 2  # sin(wt) as a cosine phasor


@dataclass(frozen=True)
class HbCase:
    name: str
    target: str  # key of tools.effects_matrix.TARGETS
    bias: dict[str, float]  # role -> voltage magnitude (polarity applied)
    in_role: str
    out_role: str
    tones: tuple[float, ...]
    harmonics: tuple[int, ...]
    truncation: str  # "box" or "diamond"
    levels_dbm: tuple[float, ...]
    rs: float = 50.0
    params: dict[str, float] = field(default_factory=dict)  # instance parameters override
    #: harmonic lines (index vectors) whose phasors are compared; the rest are truncation edge
    compare_up_to: int = 3


def _vdd(dut: DeviceUnderTest) -> float:
    return nominal_supply(dut.device.name, dut.device.device_class)


CASES: list[HbCase] = [
    HbCase("nfet_1tone", "sky130_nfet_fixture", {"d": 1.8, "g": 0.9, "s": 0.0, "b": 0.0},
           "g", "d", (1e9,), (7,), "box", (-50.0, -35.0, -20.0)),
    HbCase("nfet_2tone", "sky130_nfet_fixture", {"d": 1.8, "g": 0.9, "s": 0.0, "b": 0.0},
           "g", "d", (1e9, 1.001e9), (5, 5), "diamond", (-45.0, -30.0)),
    HbCase("npn_1tone", "sky130_npn_05v5", {"c": 1.5, "b": 0.8, "e": 0.0, "s": 0.0},
           "b", "c", (1e9,), (8,), "box", (-50.0, -40.0, -30.0)),
    HbCase("npn_2tone", "sky130_npn_05v5", {"c": 1.5, "b": 0.8, "e": 0.0, "s": 0.0},
           "b", "c", (1e9, 1.001e9), (5, 5), "diamond", (-50.0, -38.0)),
    HbCase("vbic_1tone", "ihp_npn13g2", {"c": 1.5, "b": 0.85, "e": 0.0, "s": 0.0},
           "b", "c", (1e9,), (8,), "box", (-50.0, -40.0, -30.0), params={"selft": 0.0}),
    HbCase("hicum_1tone", "hicum_demo_l2", {"c": 1.5, "b": 0.85, "e": 0.0, "s": 0.0},
           "b", "c", (1e9,), (8,), "box", (-50.0, -40.0, -30.0), params={"selft": 0.0}),
    HbCase("hicum_2tone", "hicum_demo_l2", {"c": 1.5, "b": 0.85, "e": 0.0, "s": 0.0},
           "b", "c", (1e9, 1.001e9), (5, 5), "diamond", (-50.0, -38.0), params={"selft": 0.0}),
    HbCase("hicum_l0_1tone", "hicum_demo_l0", {"c": 1.5, "b": 0.85, "e": 0.0, "s": 0.0},
           "b", "c", (1e9,), (8,), "box", (-50.0, -40.0, -30.0), params={"selft": 0.0}),
]  # fmt: skip
CASE_BY_NAME = {c.name: c for c in CASES}


def build_case(case: HbCase) -> tuple[DeviceUnderTest, Rig]:
    """The device and the HB rig of a case (identical on both sides)."""
    import dataclasses

    target = TARGET_BY_NAME[case.target]
    if case.params:
        target = dataclasses.replace(target, params={**target.params, **case.params})
    dut = build(target)
    pol = polarity(dut)
    bias = {r: pol * v for r, v in case.bias.items()}
    ctx = Context(dut, {}, _vdd(dut), pol)
    rig = build_rig(ctx, bias, case.in_role, case.out_role, case.rs, 0.0)
    return dut, rig


def amplitudes(case: HbCase, rig: Rig) -> list[float]:
    return [rig.drive_amplitude(lv) for lv in case.levels_dbm]


def engine_solutions(case: HbCase, rig: Rig) -> list[HbSolution]:
    """The engine's solutions at the levels of the case (cold start at every level)."""
    spec = HbSpec(case.tones, case.harmonics, case.truncation)
    hb = HarmonicBalance(rig.system, spec, rig.x0)
    out = []
    for a in amplitudes(case, rig):
        drives = [Drive(rig.drive, i, a, TONE_PHASE) for i in range(len(case.tones))]
        (sol,) = hb.solve(drives)
        out.append(sol)
    return out


def vacask_name(unknown: str) -> str:
    """VACASK name of an engine unknown (node or source branch current)."""
    if unknown.startswith("i(") and unknown.endswith(")"):
        return f"{unknown[2:-1].lower()}:flow(br)"
    return unknown.lower()


def control(case: HbCase) -> list[str]:
    freqs = ", ".join(fmt(f) for f in case.tones)
    nh = ", ".join(str(k) for k in case.harmonics)
    imax = max(case.harmonics)
    extra = (
        f' immax={imax} truncate="diamond"' if case.truncation == "diamond" else ' truncate="box"'
    )
    return [
        'options rawfile="binary"',
        "save default",
        f"analysis hb1 hb freq=[{freqs}] nharm=[{nh}]{extra} samplefac=8",
    ]


def netlist(case: HbCase, rig: Rig, level: float, workdir: Path) -> str:
    sines = {rig.drive: [(rig.drive_amplitude(level), f) for f in case.tones]}
    return to_vacask(
        rig.system.circuit,
        lambda m: relative_osdi(m, workdir, REPO),
        control(case),
        options=OPTIONS,
        sines=sines,
    )


def generate(name: str) -> dict[str, object]:
    case = CASE_BY_NAME[name]
    _, rig = build_case(case)
    wd = WORK / name
    wd.mkdir(parents=True, exist_ok=True)
    arrays: dict[str, np.ndarray] = {}
    t0 = time.time()
    names = [n for n in rig.system.unknown_names if ":" not in n]  # circuit nodes and branches
    for k, level in enumerate(case.levels_dbm):
        d = wd / f"level{k}"
        d.mkdir(exist_ok=True)
        text = netlist(case, rig, level, d)
        (d / "circuit.sim").write_text(text, encoding="utf-8", newline="\n")
        res = run_in_container("vacask circuit.sim", d)
        out = res.stdout + res.stderr
        if res.returncode != 0 or "aborted" in out or not (d / "hb1.raw").exists():
            raise RuntimeError(f"{name} level {level}: vacask failed\n{out[-3000:]}")
        plot = read_raw(d / "hb1.raw")[0]
        freq = np.asarray(plot["frequency"]).real
        arrays[f"{k}|freq"] = freq
        for n in names:
            try:
                arrays[f"{k}|{n}"] = np.asarray(plot[vacask_name(n)])
            except KeyError:
                continue
        GOLDEN.mkdir(parents=True, exist_ok=True)
        (GOLDEN / f"{name}_level{k}.sim").write_text(text, encoding="utf-8", newline="\n")
    np.savez_compressed(GOLDEN / f"{name}.npz", **arrays)
    return {
        "case": name,
        "levels_dbm": list(case.levels_dbm),
        "tones": list(case.tones),
        "harmonics": list(case.harmonics),
        "truncation": case.truncation,
        "options": OPTIONS,
        "runtime_s": round(time.time() - t0, 1),
    }


def main(argv: list[str]) -> int:
    GOLDEN.mkdir(parents=True, exist_ok=True)
    versions = tool_versions()
    meta_path = GOLDEN / "meta.json"
    meta = json.loads(meta_path.read_text("utf-8")) if meta_path.exists() else {}
    exports = {c[0] for c in EXPORT_CASES}
    for name in argv or [c.name for c in CASES] + sorted(exports):
        if name in exports:
            print(f"{name} (exported deck) ...", end=" ", flush=True)
            generate_export(name)
            print("ok")
            continue
        print(f"{name} ...", end=" ", flush=True)
        m = generate(name)
        m["tools"] = versions
        meta[name] = m
        meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n")
        print(f"ok ({m['runtime_s']} s)")
    return 0


# --- the exported reference netlist of the HB benches (VER-EXP-02 for HB) -----------------------
EXPORT_CASES: list[tuple[str, str, str, dict[str, float]]] = [
    # (case name, bench id, target, instance parameters); drive level: EXPORT_LEVEL[bench]
    ("export_bjt_im3", "bjt.im3", "sky130_npn_05v5", {}),
    ("export_bjt_hb_vbic", "bjt.hb", "ihp_npn13g2", {"selft": 0.0}),
    ("export_bjt_hb_hicum", "bjt.hb", "hicum_demo_l2", {"selft": 0.0}),
    ("export_mos_hb", "mos.hb", "sky130_nfet_fixture", {}),
]
#: a moderate level: at the highest default level the truncated spectra of the two solvers differ
#: by aliasing of the strongly nonlinear residual (percent in the rectified DC current)
EXPORT_LEVEL = {"bjt.im3": -45.0, "bjt.hb": -45.0, "mos.hb": -35.0}


def export_dut(target_name: str, params: dict[str, float]) -> DeviceUnderTest:
    import dataclasses

    target = TARGET_BY_NAME[target_name]
    if params:
        target = dataclasses.replace(target, params={**target.params, **params})
    return build(target)


def export_engine(bench_id: str, dut: DeviceUnderTest) -> tuple[HbSolution, Rig, tuple[float, ...]]:
    """Engine solution of the bench rig at its highest drive level, as the exported deck states."""
    from pdkinspector.core.testbench import get_bench

    bench = get_bench(bench_id)
    resolved, vdd = bench.resolve_settings(dut, None)
    ctx = Context(dut, resolved, vdd, polarity(dut))
    rig = bench.rig(ctx)  # type: ignore[attr-defined]
    f1 = float(resolved["freq"])
    if bench_id.endswith(".im3"):
        order = int(resolved["order"])
        tones, spec = (f1, f1 + float(resolved["spacing"])), None
        spec = HbSpec(tones, (order, order), "diamond")
    else:
        tones = (f1,)
        spec = HbSpec(tones, (int(resolved["nharm"]),), "box")
    amp = rig.drive_amplitude(EXPORT_LEVEL[bench_id])
    drives = [Drive(rig.drive, i, amp, TONE_PHASE) for i in range(len(tones))]
    (sol,) = HarmonicBalance(rig.system, spec, rig.x0).solve(drives)
    return sol, rig, tones


def generate_export(name: str) -> None:
    from pdkinspector.core.export.reference import reference_netlist

    _, bench_id, target, params = next(c for c in EXPORT_CASES if c[0] == name)
    dut = export_dut(target, params)
    text = reference_netlist(bench_id, dut, simulator="vacask", level_db=EXPORT_LEVEL[bench_id])
    wd = WORK / name
    wd.mkdir(parents=True, exist_ok=True)
    (wd / "circuit.sim").write_text(text, encoding="utf-8", newline="\n")
    # the exported deck loads the compiled models by file name: put the Linux builds next to it
    import shutil

    for f in (REPO / "models" / "osdi" / "linux_x64").glob("*.osdi"):
        shutil.copy(f, wd / f.name)
    res = run_in_container("vacask circuit.sim", wd)
    out = res.stdout + res.stderr
    if res.returncode != 0 or "aborted" in out or not (wd / "hb1.raw").exists():
        raise RuntimeError(f"{name}: vacask failed\n{out[-3000:]}")
    plot = read_raw(wd / "hb1.raw")[0]
    arrays = {"freq": np.asarray(plot["frequency"]).real}
    _, rig, _ = export_engine(bench_id, dut)
    for n in rig.system.unknown_names:
        if ":" not in n:
            try:
                arrays[n] = np.asarray(plot[vacask_name(n)])
            except KeyError:
                continue
    GOLDEN.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(GOLDEN / f"{name}.npz", **arrays)
    (GOLDEN / f"{name}.sim").write_text(text, encoding="utf-8", newline="\n")
    for f in wd.glob("*.osdi"):
        f.unlink()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
