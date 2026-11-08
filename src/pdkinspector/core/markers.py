# SPDX-License-Identifier: GPL-3.0-or-later
"""Plot markers and delta markers (FR-GUI-04): a marker sits on one curve at an x position and
reads the curve's value there; a delta marker also reports the difference to a reference marker.

The GUI only draws them; placement, interpolation and the read-out live here so that they can be
tested without a display.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np

from .results import Curve


@dataclass
class Marker:
    """A marker on curve ``curve`` (label) of plot ``group`` at ``x``; ``ref`` names the
    reference marker of a delta marker."""

    name: str
    group: str
    curve: str
    x: float
    ref: str | None = None

    @property
    def is_delta(self) -> bool:
        return self.ref is not None


@dataclass(frozen=True)
class Readout:
    name: str
    group: str
    curve: str
    x: float
    y: float
    ref: str | None = None
    dx: float = math.nan
    dy: float = math.nan
    ratio_db: float = math.nan  # 20 log10 |y / y_ref| (magnitudes, e.g. currents or gains)


def _sorted(c: Curve) -> tuple[np.ndarray, np.ndarray]:
    x, y = np.asarray(c.x, float), np.asarray(c.y, float)
    ok = np.isfinite(x) & np.isfinite(y)
    x, y = x[ok], y[ok]
    order = np.argsort(x, kind="stable")
    return x[order], y[order]


def value_at(c: Curve, x: float) -> float:
    """``c`` at ``x``: linear interpolation (in log x for a log-x curve); NaN outside its range."""
    xs, ys = _sorted(c)
    if len(xs) == 0 or not np.isfinite(x) or x < xs[0] or x > xs[-1]:
        return math.nan
    if c.log_x and xs[0] > 0 and x > 0:
        return float(np.interp(math.log(x), np.log(xs), ys))
    return float(np.interp(x, xs, ys))


def snap_x(c: Curve, x: float) -> float:
    """``x`` clamped to the range of ``c`` (a marker cannot leave its curve)."""
    xs, _ = _sorted(c)
    if len(xs) == 0:
        return x
    return float(min(max(x, xs[0]), xs[-1]))


def nearest_curve(curves: Sequence[Curve], x: float, y: float, *, log_y: bool = False) -> int:
    """Index of the curve whose value at ``x`` is closest to ``y`` (in log |y| for a log plot);
    -1 if no curve covers ``x``."""
    best, best_d = -1, math.inf
    for i, c in enumerate(curves):
        v = value_at(c, snap_x(c, x))
        if not math.isfinite(v):
            continue
        if log_y:
            if v == 0 or y <= 0:
                continue
            d = abs(math.log10(abs(v)) - math.log10(y))
        else:
            d = abs(v - y)
        if d < best_d:
            best, best_d = i, d
    return best


def next_name(markers: Sequence[Marker], delta: bool) -> str:
    """M1, M2, ... for markers and D1, D2, ... for delta markers (lowest free number)."""
    prefix = "D" if delta else "M"
    used = {m.name for m in markers}
    k = 1
    while f"{prefix}{k}" in used:
        k += 1
    return f"{prefix}{k}"


def default_reference(markers: Sequence[Marker], group: str) -> str | None:
    """Reference of a new delta marker: the latest plain marker of the same plot, else any."""
    plain = [m for m in markers if not m.is_delta]
    same = [m for m in plain if m.group == group]
    pick = same or plain
    return pick[-1].name if pick else None


def readouts(markers: Sequence[Marker], curves: Mapping[str, Curve]) -> list[Readout]:
    """Values of every marker; ``curves`` maps ``(group, label)`` keys as ``"group|label"``."""
    vals: dict[str, tuple[float, float]] = {}
    out: list[Readout] = []
    for m in markers:
        c = curves.get(f"{m.group}|{m.curve}")
        y = value_at(c, m.x) if c is not None else math.nan
        vals[m.name] = (m.x, y)
    for m in markers:
        x, y = vals[m.name]
        if m.ref is not None and m.ref in vals:
            x0, y0 = vals[m.ref]
            ratio = (
                20.0 * math.log10(abs(y / y0))
                if math.isfinite(y) and math.isfinite(y0) and y0 != 0 and y != 0
                else math.nan
            )
            out.append(Readout(m.name, m.group, m.curve, x, y, m.ref, x - x0, y - y0, ratio))
        else:
            out.append(Readout(m.name, m.group, m.curve, x, y))
    return out


def keep_valid(markers: Sequence[Marker], curves: Mapping[str, Curve]) -> list[Marker]:
    """Markers whose curve still exists (after a new result); delta markers lose a missing
    reference and become plain markers."""
    kept = [m for m in markers if f"{m.group}|{m.curve}" in curves]
    names = {m.name for m in kept}
    for m in kept:
        if m.ref is not None and m.ref not in names:
            m.ref = None
    return kept


__all__ = [
    "Marker",
    "Readout",
    "default_reference",
    "keep_valid",
    "nearest_curve",
    "next_name",
    "readouts",
    "snap_x",
    "value_at",
]
