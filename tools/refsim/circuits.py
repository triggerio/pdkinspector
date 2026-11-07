# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-REF-DC / VER-REF-AC: hand-written circuits, pdkInspector engine vs. VACASK.

Each case is a Python function that builds a :class:`Circuit` plus an analysis spec. The same
function builds the circuit that pdkInspector solves (tests) and, through the VACASK exporter,
the reference netlist (this module), so the two sides cannot drift apart. The test also checks
that the regenerated netlist equals the stored one.

Usage::

    uv run python -m tools.refsim.circuits [case ...]
"""

from __future__ import annotations

import json
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from pdkinspector.core.circuit.circuit import Circuit
from pdkinspector.core.export.vacask import fmt, relative_osdi, to_vacask
from pdkinspector.core.osdi.library import OsdiLibrary

from .docker import REPO, run_in_container, tool_versions
from .rawfile import read_raw

GOLDEN = REPO / "tests" / "golden" / "circuits"
WORK = REPO / "tools" / "refsim" / "work" / "circuits"
OPTIONS: dict[str, float | int | str] = {
    "gmin": 1e-12,
    "reltol": 1e-10,
    "vntol": 1e-12,
    "abstol": 1e-14,
}


@dataclass
class Analyses:
    sweep_source: str
    sweep_values: list[float]
    ac_bias: dict[str, float]
    ports: list[str]
    freqs: list[float] = field(default_factory=lambda: [1e3, 1e6, 1e8, 1e9, 3e9, 1e10, 3e10, 1e11])


def _lib(osdi_dir: Path, name: str) -> OsdiLibrary:
    return OsdiLibrary.load(osdi_dir / f"{name}.osdi")


def psp_cs(osdi_dir: Path) -> tuple[Circuit, Analyses]:
    """PSP103 NMOS common-source stage with gate and drain resistors."""
    c = Circuit("psp common source")
    m = _lib(osdi_dir, "psp103").device().new_model({"TYPE": 1})
    c.vsource("vdd", "vdd", "0", dc=1.2)
    c.resistor("rd", "vdd", "d", 2e3)
    c.vsource("vg", "gs", "0", dc=0.0)
    c.resistor("rg", "gs", "g", 50.0)
    c.osdi("m1", m, ["d", "g", "0", "0"], {"L": 0.13e-6, "W": 1e-6})
    sweep = [round(0.02 * k, 10) for k in range(61)]
    return c, Analyses("vg", sweep, {"vg": 0.6}, ["vg", "vdd"])


def vbic_ce(osdi_dir: Path) -> tuple[Circuit, Analyses]:
    """VBIC 1.3 (4T) common-emitter stage with base and collector resistors."""
    c = Circuit("vbic common emitter")
    m = (
        _lib(osdi_dir, "vbic_1p3_4t")
        .device()
        .new_model(
            {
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
                "isp": 1e-18,
            }
        )
    )
    c.vsource("vcc", "vcc", "0", dc=2.0)
    c.resistor("rc", "vcc", "c", 500.0)
    c.vsource("vb", "bs", "0", dc=0.5)
    c.resistor("rb", "bs", "b", 1e3)
    c.osdi("q1", m, ["c", "b", "0", "0"])
    sweep = [round(0.5 + 0.01 * k, 10) for k in range(51)]
    return c, Analyses("vb", sweep, {"vb": 0.85}, ["vb", "vcc"])


def bsim4_inverter(osdi_dir: Path) -> tuple[Circuit, Analyses]:
    """BSIM4 CMOS inverter (two instances, shared nodes)."""
    c = Circuit("bsim4 inverter")
    dev = _lib(osdi_dir, "bsim4v8").device()
    mn = dev.new_model({"type": 1})
    mp = dev.new_model({"type": -1})
    c.vsource("vdd", "vdd", "0", dc=1.2)
    c.vsource("vin", "in", "0", dc=0.0)
    c.osdi("mn", mn, ["out", "in", "0", "0"], {"l": 0.13e-6, "w": 1e-6})
    c.osdi("mp", mp, ["out", "in", "vdd", "vdd"], {"l": 0.13e-6, "w": 2e-6})
    c.capacitor("cl", "out", "0", 10e-15)
    sweep = [round(0.02 * k, 10) for k in range(61)]
    return c, Analyses("vin", sweep, {"vin": 0.55}, ["vin", "vdd"])


def rlc_ladder(osdi_dir: Path) -> tuple[Circuit, Analyses]:
    """Passive ladder with controlled sources: checks the linear elements and the exporter."""
    del osdi_dir
    c = Circuit("rlc ladder")
    c.vsource("v1", "a", "0", dc=1.0)
    c.resistor("r1", "a", "b", 50.0)
    c.inductor("l1", "b", "c", 10e-9)
    c.capacitor("c1", "c", "0", 2e-12)
    c.resistor("r2", "c", "d", 25.0)
    c.vcvs("e1", "e", "0", "c", "0", 2.0)
    c.resistor("r3", "e", "d", 100.0)
    c.vccs("g1", "d", "0", "b", "0", 1e-3)
    c.capacitor("c2", "d", "0", 1e-12)
    c.vsource("v2", "f", "0", dc=0.0)
    c.resistor("r4", "f", "d", 75.0)
    return c, Analyses("v1", [0.0, 0.5, 1.0], {"v1": 1.0}, ["v1", "v2"])


def _at(
    builder: Callable[[Path], tuple[Circuit, Analyses]], temp: float
) -> Callable[[Path], tuple[Circuit, Analyses]]:
    """Same case at another ambient temperature (P2-3)."""

    def build(osdi_dir: Path) -> tuple[Circuit, Analyses]:
        c, an = builder(osdi_dir)
        c.temperature = temp
        c.title = f"{c.title} at {temp} C"
        return c, an

    return build


CASES: dict[str, Callable[[Path], tuple[Circuit, Analyses]]] = {
    "psp_cs": psp_cs,
    "psp_cs_125c": _at(psp_cs, 125.0),
    "vbic_ce": vbic_ce,
    "vbic_ce_m40c": _at(vbic_ce, -40.0),
    "bsim4_inverter": bsim4_inverter,
    "bsim4_inverter_125c": _at(bsim4_inverter, 125.0),
    "rlc_ladder": rlc_ladder,
}


def control(an: Analyses) -> list[str]:
    vals = ", ".join(fmt(v) for v in an.sweep_values)
    freqs = ", ".join(fmt(f) for f in an.freqs)
    lines = [
        'options rawfile="binary"',
        "save default",
        f'sweep s1 instance="{an.sweep_source}" parameter="dc" values=[{vals}]',
        "analysis dc1 op",
    ]
    for src, v in an.ac_bias.items():
        lines.append(f'alter instance("{src}") dc={fmt(v)}')
    for j, p in enumerate(an.ports):
        if j:
            lines.append(f'alter instance("{an.ports[j - 1]}") mag=0')
        lines.append(f'alter instance("{p}") mag=1')
        lines.append(f"analysis ac{j} ac values=[{freqs}]")
    return lines


def netlist(name: str, workdir: Path) -> tuple[str, Circuit, Analyses]:
    circuit, an = CASES[name](REPO / "models" / "osdi" / "win_x64")
    text = to_vacask(
        circuit,
        lambda m: relative_osdi(m, workdir, REPO),
        control(an),
        options=OPTIONS,
    )
    return text, circuit, an


def generate(name: str) -> dict[str, object]:
    wd = WORK / name
    wd.mkdir(parents=True, exist_ok=True)
    for old in wd.iterdir():
        if old.is_file():
            old.unlink()
    text, circuit, an = netlist(name, wd)
    (wd / "circuit.sim").write_text(text, encoding="utf-8", newline="\n")
    t0 = time.time()
    res = run_in_container("vacask circuit.sim", wd)
    if res.returncode != 0 or "aborted" in res.stdout or "failed" in res.stdout.lower():
        raise RuntimeError(f"{name}: vacask failed\n{res.stdout[-4000:]}\n{res.stderr[-3000:]}")
    dc = read_raw(wd / "dc1.raw")[0]
    nodes = [n for n in circuit.node_names()]
    sources = [k for k, el in circuit.elements.items() if el.kind == "V"]
    V = np.stack([dc[n.lower()].real for n in nodes], axis=1)
    cur = np.stack([dc[f"{s}:flow(br)"].real for s in sources], axis=1)
    np_ = len(an.ports)
    Y = np.zeros((len(an.freqs), np_, np_), dtype=complex)
    for j in range(np_):
        ac = read_raw(wd / f"ac{j}.raw")[0]
        for i, p in enumerate(an.ports):
            Y[:, i, j] = -ac[f"{p}:flow(br)"]
    out = GOLDEN / name
    out.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(out / "vacask.npz", v=V, i=cur, y=Y)
    (out / "circuit.sim").write_text(text, encoding="utf-8", newline="\n")
    return {
        "case": name,
        "nodes": nodes,
        "sources": sources,
        "analyses": an.__dict__,
        "options": OPTIONS,
        "runtime_s": round(time.time() - t0, 2),
    }


def main(argv: list[str]) -> int:
    versions = tool_versions()
    for name in argv or list(CASES):
        print(f"{name} ...", end=" ", flush=True)
        meta = generate(name)
        meta["tools"] = versions
        (GOLDEN / name / "meta.json").write_text(
            json.dumps(meta, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        print(f"ok ({meta['runtime_s']} s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
