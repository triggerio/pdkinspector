# SPDX-License-Identifier: GPL-3.0-or-later
"""Static plots of bench results as PNG/SVG (FR-EXP-02) with a self-explanatory caption (FR-GUI-04).

matplotlib is imported lazily; the core works without it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..plotstyle import colour, curve_styles
from ..results import BenchResult, Curve

_PREFIXES = ((1e12, "T"), (1e9, "G"), (1e6, "M"), (1e3, "k"), (1.0, ""), (1e-3, "m"), (1e-6, "u"),
             (1e-9, "n"), (1e-12, "p"), (1e-15, "f"))  # fmt: skip


def si_scale(values: Any) -> tuple[float, str]:
    """Scale factor and prefix that bring the largest magnitude of ``values`` into 1…1000."""
    import numpy as np

    a = np.abs(np.asarray(values, float))
    a = a[np.isfinite(a) & (a > 0)]
    if not len(a):
        return 1.0, ""
    top = float(a.max())
    for factor, prefix in _PREFIXES:
        if top >= factor:
            return factor, prefix
    return _PREFIXES[-1]


def caption(result: BenchResult) -> str:
    """One-paragraph description of the conditions of a plot."""
    p = result.provenance
    parts = [
        f"{p.get('device', '?')}",
        f"corner {p.get('corner', '?')}",
        f"{p.get('temperature_C', '?')} °C",
    ]
    ip = p.get("instance_params") or {}
    if ip:
        parts.append(", ".join(f"{k}={v:.4g}" for k, v in ip.items() if isinstance(v, int | float)))
    shown = {
        k: v
        for k, v in result.settings.items()
        if isinstance(v, int | float | str) and k not in ("method",)
    }
    if shown:
        parts.append(
            ", ".join(
                f"{k}={v:.4g}" if isinstance(v, float) else f"{k}={v}" for k, v in shown.items()
            )
        )
    cmp = p.get("comparison")
    if isinstance(cmp, dict) and cmp.get("devices"):
        devices = list(dict.fromkeys(cmp["devices"]))
        if len(devices) > 1:
            parts.append("compared with " + ", ".join(devices[1:]))
    if p.get("normalised"):
        parts.append(f"normalised {p['normalised']}")
    return f"{result.title} | " + " | ".join(parts)


def plot_group(result: BenchResult, group: str, ax: Any = None) -> Any:
    """Draw the curves of ``group`` into ``ax`` (a new figure if ``None``); returns the axes."""
    import matplotlib.pyplot as plt

    curves = [c for c in result.curves if (c.group or c.y_label or c.label) == group]
    if not curves:
        raise KeyError(group)
    if ax is None:
        _, ax = plt.subplots(figsize=(6.4, 4.4))
    first: Curve = curves[0]
    xs, xp = si_scale([v for c in curves for v in c.x])
    ys, yp = si_scale([v for c in curves for v in c.y])
    if first.log_x:
        xs, xp = 1.0, ""
    if first.log_y:
        ys, yp = 1.0, ""
    lw = float(plt.rcParams["lines.linewidth"])
    for c, (ci, dash) in zip(curves, curve_styles(curves), strict=True):
        (line,) = ax.plot(c.x / xs, c.y / ys, label=c.family or c.label, color=colour(ci))
        if dash:  # patterns are in line widths, matplotlib dashes in points
            line.set_dashes([v * lw for v in dash])
    ax.set_xscale("log" if first.log_x else "linear")
    ax.set_yscale("log" if first.log_y else "linear")
    ax.set_xlabel(f"{first.x_label} [{xp}{first.x_unit}]" if first.x_unit else first.x_label)
    ax.set_ylabel(f"{first.y_label} [{yp}{first.y_unit}]" if first.y_unit else first.y_label)
    ax.grid(True, which="both", alpha=0.3)
    if len(curves) > 1:
        ax.legend(fontsize=8)
    return ax


def save_plot(result: BenchResult, group: str, path: str | Path) -> None:
    """Save ``group`` as PNG or SVG (by extension), caption below the axes."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6.4, 4.8))
    plot_group(result, group, ax)
    fig.text(0.01, 0.01, caption(result), fontsize=6.5, wrap=True, va="bottom")
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.savefig(Path(path), dpi=150)
    plt.close(fig)
