# SPDX-License-Identifier: GPL-3.0-or-later
"""Colour and line style of plotted curves, shared by the GUI and the static exports.

Corresponding curves of compared variants (the same base label) share a colour; the variants
are told apart by line style. Without variants every curve gets its own colour, solid.
"""

from __future__ import annotations

from collections.abc import Sequence

from .results import Curve

#: curve colours (matplotlib's tab10, readable on white), used by the GUI and the exports
PALETTE: tuple[str, ...] = (
    "#1f77b4",
    "#ff7f0e",
    "#2ca02c",
    "#d62728",
    "#9467bd",
    "#8c564b",
    "#e377c2",
    "#7f7f7f",
    "#bcbd22",
    "#17becf",
)

#: dash patterns as on/off lengths in line widths; () is solid
DASH_PATTERNS: tuple[tuple[float, ...], ...] = (
    (),
    (5.0, 2.5),
    (1.0, 2.0),
    (5.0, 2.0, 1.0, 2.0),
    (10.0, 3.0),
    (5.0, 2.0, 1.0, 2.0, 1.0, 2.0),
    (2.5, 2.5),
    (10.0, 2.0, 2.0, 2.0),
)


def curve_styles(curves: Sequence[Curve]) -> list[tuple[int, tuple[float, ...]]]:
    """(colour index, dash pattern) per curve, in the order of ``curves``.

    The colour index counts distinct base labels, the dash pattern distinct variants (in order
    of first appearance; patterns repeat after :data:`DASH_PATTERNS` is exhausted). Curves of a
    sweep over several devices (``series`` set) get a colour per base label and series and a
    dash pattern per device (the variant without its series).
    """
    colours: dict[tuple[str, str], int] = {}
    variants: dict[str, int] = {}
    out: list[tuple[int, tuple[float, ...]]] = []
    for c in curves:
        ci = colours.setdefault((c.base_label, c.series), len(colours))
        device = c.variant
        if c.series and device.endswith(f", {c.series}"):
            device = device[: -len(c.series) - 2]
        vi = variants.setdefault(device, len(variants))
        out.append((ci, DASH_PATTERNS[vi % len(DASH_PATTERNS)]))
    return out


def colour(index: int) -> str:
    """The colour of colour index ``index`` (the palette repeats)."""
    return PALETTE[index % len(PALETTE)]


__all__ = ["DASH_PATTERNS", "PALETTE", "colour", "curve_styles"]
