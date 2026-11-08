# SPDX-License-Identifier: GPL-3.0-or-later
"""Plot markers / delta markers and the result history (FR-GUI-04), without a display."""

from __future__ import annotations

import math

import numpy as np
import pytest

from pdkinspector.core.history import ResultHistory
from pdkinspector.core.markers import (
    Marker,
    default_reference,
    keep_valid,
    nearest_curve,
    next_name,
    readouts,
    snap_x,
    value_at,
)
from pdkinspector.core.results import BenchResult, Curve

X = np.array([1.0, 10.0, 100.0, 1000.0])


def curve(label: str, y: np.ndarray, *, log_x: bool = False, group: str = "g") -> Curve:
    return Curve(label, X, y, x_unit="Hz", y_unit="A", log_x=log_x, group=group)


def test_value_at_interpolates_linearly_or_in_log_x() -> None:
    lin = curve("a", np.array([0.0, 9.0, 99.0, 999.0]))
    assert value_at(lin, 5.5) == pytest.approx(4.5)
    logc = curve("b", np.array([0.0, 1.0, 2.0, 3.0]), log_x=True)  # y = log10(x)
    assert value_at(logc, math.sqrt(10.0)) == pytest.approx(0.5)
    assert math.isnan(value_at(lin, 2000.0))
    assert snap_x(lin, 2000.0) == 1000.0 and snap_x(lin, -5.0) == 1.0


def test_nearest_curve_in_linear_and_log_y() -> None:
    low = curve("low", np.full(4, 1e-6))
    high = curve("high", np.full(4, 1e-3))
    assert nearest_curve([low, high], 10.0, 2e-6) == 0
    assert nearest_curve([low, high], 10.0, 4e-4) == 0  # linear: nearer to 1e-6 than to 1e-3
    assert nearest_curve([low, high], 10.0, 6e-4) == 1
    assert nearest_curve([low, high], 10.0, 3e-5, log_y=True) == 0
    assert nearest_curve([low, high], 10.0, 5e-5, log_y=True) == 1
    assert nearest_curve([], 1.0, 1.0) == -1


def test_names_and_reference_of_delta_markers() -> None:
    ms = [Marker("M1", "g", "a", 1.0), Marker("M2", "h", "b", 2.0)]
    assert next_name(ms, False) == "M3" and next_name(ms, True) == "D1"
    assert default_reference(ms, "g") == "M1"
    assert default_reference(ms, "other") == "M2"  # latest plain marker anywhere
    assert default_reference([], "g") is None


def test_delta_readout_differences_and_ratio() -> None:
    a = curve("a", np.array([1.0, 10.0, 100.0, 1000.0]))
    curves = {"g|a": a}
    ms = [Marker("M1", "g", "a", 10.0), Marker("D1", "g", "a", 100.0, ref="M1")]
    r = {x.name: x for x in readouts(ms, curves)}
    assert r["M1"].y == pytest.approx(10.0) and math.isnan(r["M1"].dx)
    assert r["D1"].dx == pytest.approx(90.0) and r["D1"].dy == pytest.approx(90.0)
    assert r["D1"].ratio_db == pytest.approx(20.0)


def test_markers_follow_new_results_or_are_dropped() -> None:
    ms = [Marker("M1", "g", "a", 10.0), Marker("D1", "g", "b", 100.0, ref="M1")]
    kept = keep_valid(ms, {"g|b": curve("b", X)})
    assert [m.name for m in kept] == ["D1"] and kept[0].ref is None


def _result(tag: float) -> BenchResult:
    r = BenchResult("x.y", "t")
    r.curves.append(curve("a", X * tag))
    return r


def test_history_keeps_order_deduplicates_and_limits() -> None:
    h = ResultHistory(limit=3)
    r1, r2, r3, r4 = (_result(k) for k in (1, 2, 3, 4))
    h.add(r1, "one", "k1")
    h.add(r2, "two", "k2")
    h.add(r1, "one again", "k1")  # same run: moves to the end
    assert [e.label for e in h.entries] == ["two", "one again"]
    h.add(r3, "three", "k3")
    h.add(r4, "four", "k4")
    assert [e.label for e in h.entries] == ["one again", "three", "four"]
    assert h.index_of(r3) == 1 and h.index_of(r2) == -1


def test_history_overlay_tags_older_runs() -> None:
    h = ResultHistory()
    r1, r2, r3 = (_result(k) for k in (1, 2, 3))
    for r, lab in ((r1, "one"), (r2, "two"), (r3, "three")):
        h.add(r, lab)
    over = h.overlay_curves(r3, count=1)
    assert [c.label for c in over] == ["#1 two: a"]
    assert np.allclose(over[0].y, X * 2)
    assert len(h.overlay_curves(r3)) == 2
