# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-REF-DC / VER-REF-AC: circuits solved by the pdkInspector engine vs. VACASK.

Circuits are defined once in tools/refsim/circuits.py; golden data in tests/golden/circuits.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from pdkinspector.core.analysis.ac import port_admittance
from pdkinspector.core.analysis.op import dc_sweep, solve_op
from tools.refsim import circuits as refc

from ..conftest import GOLDEN

CASE_DIR = GOLDEN / "circuits"
CASES = sorted(p.name for p in CASE_DIR.iterdir() if (p / "meta.json").exists())

V_REL, V_ABS = 1e-4, 1e-9  # node voltages
I_REL, I_ABS = 1e-4, 1e-14  # source currents (§4 DC terminal currents)
Y_REL = 1e-3  # relative to the largest matrix entry (§4)


@pytest.mark.golden
@pytest.mark.parametrize("name", CASES)
def test_netlist_unchanged(name: str) -> None:
    """The stored reference netlist is what the case definition produces today."""
    text, _, _ = refc.netlist(name, refc.WORK / name)
    assert text == (CASE_DIR / name / "circuit.sim").read_text()


@pytest.mark.golden
@pytest.mark.parametrize("name", CASES)
def test_circuit_vs_vacask(name: str) -> None:
    meta = json.loads((CASE_DIR / name / "meta.json").read_text())
    data = np.load(CASE_DIR / name / "vacask.npz")
    circuit, an = refc.CASES[name](refc.REPO / "models" / "osdi" / "win_x64")
    system = circuit.compile()
    # DC sweep
    sw = dc_sweep(system, an.sweep_source, an.sweep_values)
    V = np.stack([sw.v(n) for n in meta["nodes"]], axis=1)
    cur = np.stack([sw.i(s) for s in meta["sources"]], axis=1)
    ev = np.abs(V - data["v"]) / (V_REL * np.abs(data["v"]) + V_ABS)
    ei = np.abs(cur - data["i"]) / (I_REL * np.abs(data["i"]) + I_ABS)
    assert ev.max() <= 1.0, np.unravel_index(ev.argmax(), ev.shape)
    assert ei.max() <= 1.0, np.unravel_index(ei.argmax(), ei.shape)
    # two-port admittance at the AC bias
    for src, v in an.ac_bias.items():
        system.set_dc(src, v)
    op = solve_op(system)
    Y = port_admittance(system, op.x, an.freqs, an.ports)
    scale = np.max(np.abs(data["y"]), axis=(1, 2))
    ey = np.max(np.abs(Y - data["y"]), axis=(1, 2)) / scale
    assert ey.max() <= Y_REL, (ey, Y, data["y"])
    print(f"{name}: worst/gate V {ev.max():.1e}, I {ei.max():.1e}, Y {ey.max() / Y_REL:.1e}")
