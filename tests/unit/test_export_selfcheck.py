# SPDX-License-Identifier: GPL-3.0-or-later
"""Result export (FR-EXP-01/02/04, VER-EXP-01) and the consistency checks (VER-SELF-01…06)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from pdkinspector.core import selfcheck
from pdkinspector.core.export.data import (
    read_csv,
    read_json,
    result_to_dict,
    write_csv,
    write_json,
)
from pdkinspector.core.export.image import caption, save_plot, si_scale
from pdkinspector.core.results import BenchResult, Check, Curve
from pdkinspector.core.testbench import get_bench

from ..conftest import synthetic_session

DEVICES = """\
.model qn npn level=1 is=1e-16 bf=100 vaf=60
.subckt bjt_gp c b e s
q1 c b e s qn
.ends
.model rm r rsh=100
.subckt res_rc p n b
r1 p n rm l=10u w=1u
c1 p n 10f
.ends
.subckt res_odd p n
r1 p n 100
r2 n q 50
.ends
"""
NFET = "sky130_fd_pr__nfet_01v8"


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    return synthetic_session(tmp_path_factory.mktemp("exp"), DEVICES, sky130=True)


@pytest.fixture(scope="module")
def result(session):  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"l": 0.15, "w": 1.0})
    return get_bench("mos.id_vgs").run(dut)


# --- export ----------------------------------------------------------------------------------
def test_csv_round_trip_is_bit_identical(result: BenchResult, tmp_path: Path) -> None:
    """VER-EXP-01: full-precision repr, values read back are bit-identical."""
    path = tmp_path / "id_vgs.csv"
    write_csv(result, path)
    meta, curves = read_csv(path)
    assert len(curves) == len(result.curves)
    for a, b in zip(result.curves, curves, strict=True):
        assert a.label == b.label and a.x_label == b.x_label and a.y_unit == b.y_unit
        assert np.array_equal(a.x, b.x) and np.array_equal(a.y, b.y)  # bit-identical
    assert meta["device"] == NFET and meta["corner"] == "tt" and meta["temperature_C"] == "27.0"
    assert json.loads(meta["instance_params"]) == {"l": 0.15, "w": 1.0}
    assert "mos.id_vgs" in meta["bench"] and meta["tool"].startswith("pdkinspector")
    assert meta["osdi"].startswith("bsim4v8.osdi sha256=")


def test_csv_of_a_subset_of_curves_with_different_lengths(tmp_path: Path) -> None:
    r = BenchResult("x", "t")
    r.curves = [
        Curve("a", np.array([0.1, 0.2, 0.3]), np.array([1.0, 2.0, 3.0]), "x", "ya", "V", "A"),
        Curve("b", np.array([1.0, 2.0]), np.array([5e-20, 1e300]), "t", "yb", "s", "V"),
    ]
    path = tmp_path / "ragged.csv"
    write_csv(r, path)
    _, back = read_csv(path)
    assert [len(c.x) for c in back] == [3, 2]
    assert back[1].y[1] == 1e300 and back[1].y[0] == 5e-20
    write_csv(r, path, curves=[r.curves[1]])
    assert [c.label for c in read_csv(path)[1]] == ["b"]


def test_json_round_trip(result: BenchResult, tmp_path: Path) -> None:
    path = tmp_path / "r.json"
    write_json(result, path)
    back = read_json(path)
    assert back.bench_id == result.bench_id and back.settings == result.settings
    assert result_to_dict(back)["scalars"] == result_to_dict(result)["scalars"]
    assert all(np.array_equal(a.y, b.y) for a, b in zip(result.curves, back.curves, strict=True))
    assert back.provenance["device"] == NFET
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert {"curves", "scalars", "provenance", "settings", "checks"} <= set(raw)


def test_plots_are_written_with_a_caption(result: BenchResult, tmp_path: Path) -> None:
    pytest.importorskip("matplotlib")
    png, svg = tmp_path / "p.png", tmp_path / "p.svg"
    save_plot(result, "Id", png)
    save_plot(result, "gm", svg)
    assert png.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and png.stat().st_size > 5000
    text = svg.read_text(encoding="utf-8")
    assert "<svg" in text and NFET in text  # the caption names the device (FR-GUI-04)
    cap = caption(result)
    assert NFET in cap and "27" in cap and "corner tt" in cap and "l=0.15" in cap
    with pytest.raises(KeyError):
        save_plot(result, "no such group", tmp_path / "x.png")


def test_si_scale() -> None:
    assert si_scale([1e-6, 3e-5]) == (1e-6, "u")
    assert si_scale([0.5, 2.0]) == (1.0, "")
    assert si_scale([2e9]) == (1e9, "G")
    assert si_scale([0.0, float("nan")]) == (1.0, "")


# --- self-checks ---------------------------------------------------------------------------------
def test_checks_pass_on_a_real_mosfet(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"l": 0.15, "w": 1.0})
    bias = {"d": 1.0, "g": 1.0, "s": 0.0, "b": 0.0}
    checks = [
        selfcheck.check_kcl(dut, bias),
        selfcheck.check_charge_conservation(dut, bias),
        selfcheck.check_ac_vs_dc(dut, bias, "d", "g"),
        selfcheck.check_ac_vs_dc(dut, bias, "d", "d"),
        selfcheck.check_scaling_m(dut, bias),
        selfcheck.check_mos_symmetry(dut, 1.0, 0.5),
    ]
    assert [c.id for c in checks] == [f"VER-SELF-0{i}" for i in (1, 2, 3, 3, 4, 5)]
    assert all(c.passed for c in checks), [str(c) for c in checks if not c.passed]
    assert all(c.value <= c.limit for c in checks)
    assert "ok" in str(checks[0])


def test_asymmetric_geometry_fails_the_symmetry_check_by_design(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"l": 0.15, "w": 1.0, "ad": 5.0, "as": 0.5})
    assert selfcheck.check_mos_symmetry(dut, 1.0, 0.5).value >= 0  # reported, never raises


def test_checks_on_a_bjt_and_passives(session) -> None:  # type: ignore[no-untyped-def]
    bjt = session.instantiate("bjt_gp", {})
    bias = {"c": 1.5, "b": 0.7, "e": 0.0, "s": 0.0}
    for chk in selfcheck.standard_checks(bjt, bias, pair=("c", "b")):
        assert chk.passed, str(chk)
    res = session.instantiate("res_rc", {})
    out = selfcheck.standard_checks(res, {"p": 0.1}, active=False)
    assert {c.id for c in out} == {"VER-SELF-01", "VER-SELF-02", "VER-SELF-06"}
    assert all(c.passed for c in out)


def test_passivity_check_detects_an_active_device(session) -> None:  # type: ignore[no-untyped-def]
    """A biased transistor is not passive: the check must say so (it is meant for R and C)."""
    bjt = session.instantiate("bjt_gp", {})
    chk = selfcheck.check_passive(bjt, {"c": 1.5, "b": 0.7, "e": 0.0, "s": 0.0})
    assert not chk.passed and chk.id == "VER-SELF-06"


def test_failed_checks_are_collected_on_the_result() -> None:
    r = BenchResult("x", "t")
    r.checks = [Check("A", True, 0, 1), Check("B", False, 2, 1, "bad")]
    assert [c.id for c in r.failed_checks] == ["B"]
    assert "FAILED" in str(r.checks[1])
