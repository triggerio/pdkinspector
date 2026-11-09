# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained HTML summary of a PDK version comparison (FR-PDKV-05).

Same rules as the device report (FR-EXP-03): no scripts, links or external resources; plots are
inline SVG with their text as text.
"""

from __future__ import annotations

import math
import platform
import sys
from datetime import UTC, datetime

from ... import __version__
from ..compare import merge_results
from ..versions import (
    ADDED,
    CHANGED,
    FAILED,
    IDENTICAL,
    REMOVED,
    BenchDelta,
    DeviceDiff,
    VersionDiff,
)
from .image import caption
from .report import _CSS, _esc, _table, svg_of

_EXTRA_CSS = """
.big{font-size:1.15em}.num{text-align:right;font-variant-numeric:tabular-nums}
.chg{color:#ef6c00}.new{color:#1565c0}.gone{color:#b00020}.same{color:#2e7d32}
details{margin:.4em 0}summary{cursor:pointer}
"""

_STATUS_CLASS = {IDENTICAL: "same", CHANGED: "chg", ADDED: "new", REMOVED: "gone", FAILED: "bad"}

#: devices with plots (the largest electrical changes) and plot groups per device
MAX_PLOT_DEVICES = 10
MAX_GROUPS_PER_DEVICE = 4


def _status(s: str) -> str:
    return f"<span class='{_STATUS_CLASS.get(s, '')}'>{_esc(s)}</span>"


def _pct(v: float) -> str:
    if not math.isfinite(v):
        return "∞" if v > 0 else ("−∞" if v < 0 else "n/a")
    return f"{v:+.3g} %"


def _num(v: float) -> str:
    return f"{v:.6g}" if math.isfinite(v) else _esc(v)


def _summary_section(diff: VersionDiff) -> str:
    c = diff.counts()
    rows = [(_status(k), f"<span class='num'>{v}</span>") for k, v in c.items() if v]
    top = diff.significant()[:15]
    parts = [
        "<h2>Summary</h2>",
        f"<p class='big'>{len(diff.devices)} devices: "
        + ", ".join(f"{v} {_esc(k)}" for k, v in c.items() if v)
        + f"; {len(diff.files)} model files differ.</p>",
        _table(rows, ["status", "devices"]),
    ]
    if diff.level == "electrical":
        if top:
            rows2 = []
            for d in top:
                bd = max(d.benches, key=lambda b: b.worst)
                what = _worst_item(bd)
                rows2.append(
                    (
                        f"<a href='#{_anchor(d)}'>{_esc(d.name)}</a>",
                        _esc(bd.title),
                        _esc(what),
                        f"<span class='num'>{d.worst:.3g} %</span>",
                    )
                )
            parts.append(
                f"<h3>Largest electrical changes (≥ {diff.threshold_pct:g} %)</h3>"
                + _table(rows2, ["device", "bench", "largest change in", "change"])
            )
        else:
            parts.append(
                f"<p>No electrical change reaches {diff.threshold_pct:g} % on the standard "
                "benches.</p>"
            )
    return "".join(parts)


def _worst_item(bd: BenchDelta) -> str:
    best, name = -1.0, ""
    for s in bd.scalars:
        v = abs(s.rel_pct)
        if s.ranked and math.isfinite(v) and v > best:
            best, name = v, s.name
    for label, v in bd.curves.items():
        if math.isfinite(v) and abs(v) > best:
            best, name = abs(v), f"curve {label}"
    return name


def _by_size(item: tuple[str, float]) -> float:
    """Sort key: largest deviation first, NaN last."""
    return -abs(item[1]) if math.isfinite(item[1]) else 0.0


def _anchor(d: DeviceDiff) -> str:
    return "dev-" + "".join(ch if ch.isalnum() else "-" for ch in f"{d.library}-{d.name}")


def _libraries_section(diff: VersionDiff) -> str:
    rows = []
    for lib in diff.libraries:
        if lib.key_a and lib.key_b:
            status = CHANGED if lib.corners_added or lib.corners_removed else IDENTICAL
        else:
            status = ADDED if lib.key_a is None else REMOVED
        corners = []
        if lib.corners_removed:
            corners.append("missing in B: " + ", ".join(lib.corners_removed))
        if lib.corners_added:
            corners.append("new in B: " + ", ".join(lib.corners_added))
        if lib.nominal_changed:
            corners.append(f"nominal corner {lib.corner_a} → {lib.corner_b}")
        name = lib.key_a or lib.key_b
        if lib.key_a and lib.key_b and lib.key_a != lib.key_b:
            name = f"{lib.key_a} → {lib.key_b}"
        rows.append(
            (
                _esc(name),
                _status(status),
                _esc(f"{lib.corner_a or '-'} / {lib.corner_b or '-'}"),
                _esc("; ".join(corners) or "same corners"),
            )
        )
    return "<h2>Libraries and corners</h2>" + _table(
        rows, ["library", "status", "compared corner (A / B)", "corners"]
    )


def _files_section(diff: VersionDiff) -> str:
    if not diff.files:
        return "<h2>Model files</h2><p>All model files read at the compared corners are equal.</p>"
    rows = [
        (
            _esc(f.path),
            _status(f.status),
            f"<span class='mono'>{_esc(f.sha_a[:16])}</span>",
            f"<span class='mono'>{_esc(f.sha_b[:16])}</span>",
        )
        for f in diff.files
    ]
    return "<h2>Model files</h2>" + _table(
        rows, ["file", "status", "SHA-256 A (first 16)", "SHA-256 B (first 16)"]
    )


def _devices_section(diff: VersionDiff) -> str:
    rows = []
    for d in sorted(diff.devices, key=lambda d: (d.status == IDENTICAL, -d.worst, d.name)):
        name = (
            f"<a href='#{_anchor(d)}'>{_esc(d.name)}</a>"
            if d.status in (CHANGED, FAILED)
            else _esc(d.name)
        )
        rows.append(
            (
                name,
                _esc(d.library),
                _esc(d.device_class),
                _status(d.status),
                _esc(d.summary()) if d.status != IDENTICAL else "",
                f"<span class='num'>{d.worst:.3g} %</span>" if d.benches else "",
            )
        )
    return "<h2>Devices</h2>" + _table(
        rows, ["device", "library", "class", "status", "what changed", "largest electrical change"]
    )


def _device_detail(d: DeviceDiff, plots: bool, threshold: float) -> str:
    parts = [f"<h2 id='{_anchor(d)}'>{_esc(d.name)} {_status(d.status)}</h2>"]
    ip = ", ".join(f"{k} = {v:.4g}" for k, v in d.instance_params.items()) or "defaults"
    covered = d.preset == "typical"
    geometry = d.preset + ("" if covered else " (the typical geometry is not covered)")
    parts.append(
        f"<p class='mono'>{_esc(d.library)} | corner A {_esc(d.corner_a)}, B {_esc(d.corner_b)}"
        f" | geometry {_esc(geometry)}: {_esc(ip)}</p>"
    )
    if d.error:
        parts.append(f"<p class='bad'>{_esc(d.summary())}</p>")
    if d.interface:
        parts.append("<h3>Interface</h3>")
        parts.append(_table([(_esc(c.item), _esc(c.a), _esc(c.b)) for c in d.interface],
                            ["item", "A", "B"]))  # fmt: skip
    if d.params:
        rows = []
        for p in d.params[:60]:
            r = p.rel
            links = d.param_effects.get(p.parameter, [])
            rows.append(
                (
                    _esc(p.kind),
                    f"<span class='mono'>{_esc(p.parameter)}</span>",
                    f"<span class='mono'>{_esc(p.element)}</span>",
                    f"<span class='mono'>{_esc(p.a)}</span>",
                    f"<span class='mono'>{_esc(p.b)}</span>",
                    f"<span class='num'>{_pct(100 * r)}</span>" if r is not None else "",
                    _esc(", ".join(links)),
                )
            )
        more = f"<p>... and {len(d.params) - 60} more</p>" if len(d.params) > 60 else ""
        parts.append(
            "<h3>Parameters after elaboration</h3>"
            + _table(rows, ["kind", "parameter", "element", "A", "B", "change", "used by effect"])
            + more
        )
    if d.effects:
        parts.append("<h3>Effects</h3>")
        parts.append(_table([(_esc(c.item), _esc(c.a), _esc(c.b)) for c in d.effects],
                            ["effect", "A", "B"]))  # fmt: skip
    if d.benches:
        parts.append("<h3>Standard benches</h3>")
        for bd in d.benches:
            parts.append(_bench_detail(bd, plots and bd.worst >= threshold))
    return "".join(parts)


def _bench_detail(bd: BenchDelta, plots: bool) -> str:
    head = f"<h4>{_esc(bd.title)} <span class='mono'>({_esc(bd.bench_id)})</span></h4>"
    if bd.error:
        return head + f"<p class='bad'>failed: {_esc(bd.error)}</p>"
    parts = [head]
    if bd.result_a is not None:
        parts.append(f"<p class='mono'>{_esc(caption(bd.result_a))}</p>")
    if bd.scalars:
        rows = [
            (
                _esc(s.name),
                f"<span class='num'>{_num(s.a)}</span>",
                f"<span class='num'>{_num(s.b)}</span>",
                f"<span class='num'>{_num(s.delta)}</span>",
                f"<span class='num'>{_pct(s.rel_pct)}</span>"
                if s.valid
                else "<span class='nim'>(outside its conditions)</span>",
                _esc(s.unit),
            )
            for s in bd.scalars
        ]
        parts.append(_table(rows, ["quantity", "A", "B", "B − A", "change", "unit"]))
    if bd.curves:
        rows2 = [
            (_esc(k), f"<span class='num'>{_pct(v) if math.isfinite(v) else 'n/a'}</span>")
            for k, v in sorted(bd.curves.items(), key=_by_size)
        ]
        parts.append(
            "<details><summary>curve deviations</summary>"
            + _table(rows2, ["curve", "largest deviation"])
            + "</details>"
        )
    if plots and bd.result_a is not None and bd.result_b is not None:
        merged = merge_results([bd.result_a, bd.result_b], ["A", "B"])
        parts.append("<div class='plots'>")
        for group in list(merged.groups())[:MAX_GROUPS_PER_DEVICE]:
            try:
                parts.append(f"<figure>{svg_of(merged, group)}</figure>")
            except Exception as exc:
                parts.append(f"<p class='bad'>plot {_esc(group)} failed: {_esc(exc)}</p>")
        parts.append("</div>")
    return "".join(parts)


def version_report(diff: VersionDiff, *, plot_devices: int = MAX_PLOT_DEVICES) -> str:
    """The HTML page of ``diff``; A/B plots for the ``plot_devices`` largest electrical changes
    (only benches whose change reaches the threshold)."""
    with_plots = {id(d) for d in diff.significant()[:plot_devices]}
    level_text = {
        "files": "files, libraries and corners",
        "model": "files and model parameters (no simulation)",
        "electrical": "files, model parameters and the standard benches of changed devices",
    }[diff.level]
    info = [
        ("version A (baseline)", _esc(diff.root_a)),
        ("version B (candidate)", _esc(diff.root_b)),
        ("compared", _esc(level_text)),
        (
            "conditions",
            _esc(
                f"nominal corner of A (B at the same corner), geometry preset '{diff.preset}', "
                f"{diff.temperature:g} °C, default bench settings"
            ),
        ),
        ("threshold", f"{diff.threshold_pct:g} %"),
        ("run time", f"{diff.seconds:.1f} s"),
    ]
    body = [
        f"<h1>PDK version comparison: {_esc(diff.root_a.name)} → {_esc(diff.root_b.name)}</h1>",
        f"<p>pdkInspector {_esc(__version__)}, "
        f"{datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}, Python {platform.python_version()} "
        f"({_esc(sys.platform)})</p>",
        _table(info, ["", ""]),
        _summary_section(diff),
        _libraries_section(diff),
        _files_section(diff),
    ]
    if diff.devices:
        body.append(_devices_section(diff))
        body.append(
            "<p class='mono'>Change of a scalar: (B − A) / |A|. Curve deviation: largest |B − A| "
            "in % of the largest |A| of the curve; on log-scale curves (currents over decades) "
            "the largest pointwise |B − A| / |A|. A device is identical when its elaborated "
            "netlist (elements, nodes, model and instance parameters after evaluation) is equal; "
            "it is not simulated.</p>"
        )
    for d in diff.devices:
        if d.status in (CHANGED, FAILED):
            body.append(_device_detail(d, id(d) in with_plots, diff.threshold_pct))
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>pdkInspector version comparison: {_esc(diff.root_a.name)} vs. "
        f"{_esc(diff.root_b.name)}</title><style>{_CSS}{_EXTRA_CSS}</style></head><body>"
        + "".join(body)
        + "</body></html>\n"
    )


__all__ = ["version_report"]
