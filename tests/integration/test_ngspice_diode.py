# SPDX-License-Identifier: GPL-3.0-or-later
"""Method C: OSDI diode (VACASK distilled Verilog-A) vs. ngspice's built-in C diode.

Different model code, so the "different model code" gate of VERIFICATION.md §4 applies (2 %).
The Verilog-A code is generated from the same ngspice C code, so the diagnostic target (0.1 %)
is expected to be met by far.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from pdkinspector.core.analysis.device_op import solve_device
from pdkinspector.core.osdi.instance import SimParams
from pdkinspector.core.osdi.library import OsdiLibrary

from ..conftest import GOLDEN, osdi_path

CASE = GOLDEN / "ngspice_diode"
GATE = 0.02
TARGET = 1e-3


@pytest.mark.golden
def test_diode_vs_ngspice_builtin() -> None:
    meta = json.loads((CASE / "meta.json").read_text())
    data = np.load(CASE / "ngspice.npz")
    dev = OsdiLibrary.load(osdi_path("diode")).device()
    inst = dev.new_model(meta["model"]).new_instance(
        temperature=273.15 + meta["options"]["temp"], sim=SimParams({"gmin": 1e-12})
    )
    worst = 0.0
    x = None
    for v, i_ref in zip(data["v"], data["i"], strict=True):
        op = solve_device(inst, [v, 0.0], x0=x)
        x = op.x
        err = abs(op.i_terminals[0] - i_ref) / (abs(i_ref) + 1e-14)
        worst = max(worst, err)
        assert err <= GATE, (v, op.i_terminals[0], i_ref)
    for v, y_ref in zip(data["ac_bias"], data["y"], strict=True):
        y = solve_device(inst, [v, 0.0]).y_matrix(meta["omega"])[0, 0]
        assert abs(y - y_ref) <= GATE * abs(y_ref), (v, y, y_ref)
        worst = max(worst, abs(y - y_ref) / abs(y_ref))
    print(f"diode vs ngspice built-in: worst relative difference {worst:.2e}")
    assert worst <= TARGET
