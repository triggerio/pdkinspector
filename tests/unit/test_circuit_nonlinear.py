# SPDX-License-Identifier: GPL-3.0-or-later
"""Engine behaviour with nonlinear OSDI devices: limiting, homotopy, temperature offsets."""

from __future__ import annotations

import time

import numpy as np
import pytest

from pdkinspector.core.analysis.op import Tolerances, dc_sweep, solve_op
from pdkinspector.core.circuit.circuit import Circuit
from pdkinspector.core.osdi.library import OsdiLibrary

from ..conftest import osdi_path


def bjt_stage(vb: float) -> Circuit:
    dev = OsdiLibrary.load(osdi_path("bjt")).device()
    m = dev.new_model(
        {
            "type": 1,
            "is": 1e-16,
            "bf": 120.0,
            "vaf": 60.0,
            "rb": 80.0,
            "re": 1.0,
            "rc": 15.0,
            "cje": 2e-14,
            "cjc": 1e-14,
        }
    )
    c = Circuit()
    c.vsource("vcc", "vcc", "0", dc=3.0)
    c.resistor("rc", "vcc", "c", 1e3)
    c.vsource("vb", "b", "0", dc=vb)
    c.osdi("q1", m, ["c", "b", "0", "0"])
    return c


@pytest.mark.parametrize("vb", [0.6, 0.75, 0.9, 1.2, 2.0])
def test_limiting_gives_same_solution(vb: float) -> None:
    """The distilled SPICE BJT uses $limit (pnjlim); with OSDI limiting enabled the engine must
    converge to the same operating point."""
    a = solve_op(bjt_stage(vb).compile())
    b = solve_op(bjt_stage(vb).compile(), limiting=True)
    np.testing.assert_allclose(b.x, a.x, rtol=1e-9, atol=1e-13)


def test_homotopy_fallbacks_reach_same_point() -> None:
    """Very tight step limit forces the fallbacks; the result must not depend on the method."""
    c = bjt_stage(1.2)
    ref = solve_op(c.compile())
    tol = Tolerances(max_iter=3)
    with pytest.raises(RuntimeError):
        solve_op(c.compile(), tol=tol)
    tol2 = Tolerances(max_iter=60, vmax_step=0.05)
    alt = solve_op(c.compile(), tol=tol2)
    np.testing.assert_allclose(alt.x, ref.x, rtol=1e-9, atol=1e-13)


def test_device_temperature_offset() -> None:
    """FR-ANA-09: PSP instance offset DTA=+20 K at 27 C equals ambient 47 C (same tnom)."""
    dev = OsdiLibrary.load(osdi_path("psp103")).device()

    def ids(temp: float, dta: float) -> float:
        c = Circuit(temperature=temp)
        c.vsource("vd", "d", "0", dc=0.8)
        c.vsource("vg", "g", "0", dc=0.7)
        c.osdi(
            "m",
            dev.new_model({"TYPE": 1}),
            ["d", "g", "0", "0"],
            {"L": 0.5e-6, "W": 1e-6, "DTA": dta},
        )
        return -solve_op(c.compile()).i("vd")

    assert ids(27.0, 20.0) == pytest.approx(ids(47.0, 0.0), rel=1e-12)
    assert ids(27.0, 20.0) != pytest.approx(ids(27.0, 0.0), rel=1e-3)


def test_dc_sweep_performance() -> None:
    """NFR-03: a 200-point DC sweep of a PSP stage takes < 0.5 s."""
    dev = OsdiLibrary.load(osdi_path("psp103")).device()
    c = Circuit()
    c.vsource("vdd", "vdd", "0", dc=1.2)
    c.resistor("rd", "vdd", "d", 2e3)
    c.vsource("vg", "g", "0")
    c.osdi("m", dev.new_model({"TYPE": 1}), ["d", "g", "0", "0"], {"L": 0.13e-6, "W": 1e-6})
    s = c.compile()
    dc_sweep(s, "vg", np.linspace(0, 1.2, 20))  # warm-up
    t0 = time.perf_counter()
    dc_sweep(s, "vg", np.linspace(0, 1.2, 200))
    dt = time.perf_counter() - t0
    print(f"200-point PSP sweep: {dt * 1e3:.0f} ms")
    assert dt < 0.5
