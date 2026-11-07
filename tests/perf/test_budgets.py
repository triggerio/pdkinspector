# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-PKG-02: the performance budgets of NFR-02/03, with a factor 3 of slack for slow CI
machines (the reference timings are in docs/validation/benchmarks.json)."""

from __future__ import annotations

import time

import pytest

from pdkinspector.core.testbench import get_bench

from ..conftest import synthetic_session
from ..unit.test_testbench import NFET, SYNTHETIC

SLACK = 3.0


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    return synthetic_session(tmp_path_factory.mktemp("perf"), SYNTHETIC, sky130=True)


def seconds(fn) -> float:  # type: ignore[no-untyped-def]
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t


def test_dc_sweep_of_200_points(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"w": 1.0, "l": 0.15})
    s = {"vgs": {"start": 0.0, "stop": 1.8, "points": 200}, "vds": [1.8]}
    get_bench("mos.id_vgs").run(dut, s)  # warm-up
    assert seconds(lambda: get_bench("mos.id_vgs").run(dut, s)) < 0.5 * SLACK


def test_ft_versus_id_30_bias_points_50_frequencies(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"w": 1.0, "l": 0.15})
    s = {
        "freq": {"start": 1e8, "stop": 1e11, "points": 50, "log": True},
        "vgs": {"start": 0.3, "stop": 1.8, "points": 30},
    }
    assert seconds(lambda: get_bench("mos.ft").run(dut, s)) < 2.0 * SLACK


def test_two_tone_hb_power_sweep_of_25_points(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate("bjt_gp", {})
    s = {"drive_db": {"start": -60.0, "stop": -30.0, "points": 25}}
    assert seconds(lambda: get_bench("bjt.im3").run(dut, s)) < 10.0 * SLACK
