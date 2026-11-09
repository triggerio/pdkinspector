# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained HTML report of a comparison of devices (FR-CMP-06, decision D-8).

Unlike the version summary, the devices may come from different PDKs and use different compact
models, so nothing is compared parameter by parameter. The page shows the devices side by side
(folder, library, corner, compact model, terminals, geometry, supply), which physical effects
each compact model covers, and the standard benches of the class with overlay plots and the
scalars of every device next to each other (with the change against the reference device).
"""

from __future__ import annotations

import dataclasses
import math
import platform
import re
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ... import __version__
from ..compare import Comparison, Run, Selection, merge, relative_change, resolve, run_all
from ..results import BenchResult
from ..workspace import Workspace
from .image import caption
from .report import _CSS, STANDARD_BENCHES, _esc, _table, svg_of

_EXTRA_CSS = """
.num{text-align:right;font-variant-numeric:tabular-nums}.small{font-size:.85em;color:#555}
"""

#: plot groups shown per bench (the first ones: the main characteristic)
MAX_GROUPS = 4


def _num(v: float) -> str:
    return f"{v:.5g}" if math.isfinite(v) else "n/a"


def _devices_section(runs: Sequence[Run]) -> str:
    from ..effects.engine import primary_view
    from ..testbench.framework import nominal_supply

    rows: list[list[str]] = [[] for _ in range(9)]
    names = [
        "folder",
        "library",
        "corner",
        "device",
        "compact model",
        "terminals",
        "instance parameters",
        "geometry limits",
        "nominal supply (guess)",
    ]
    for r in runs:
        dut = r.dut
        if dut is None:
            for k, row in enumerate(rows):
                row.append(f"<span class='bad'>{_esc(r.error)}</span>" if k == 3 else "")
            continue
        d = dut.device
        try:
            view = primary_view(dut)
            model = view.osdi if view is not None else ", ".join(d.model_types) or "-"
        except Exception:
            model = ", ".join(d.model_types) or "-"
        g = d.geometry
        limits = "-"
        if g is not None and (g.l_min or g.w_min):
            limits = f"L {_um(g.l_min)} … {_um(g.l_max)} µm, W {_um(g.w_min)} … {_um(g.w_max)} µm"
        vals = [
            r.folder,
            Path(r.library).name,
            r.corner,
            d.name,
            model,
            ", ".join(f"{p}: {role}" for p, role in d.roles.items()),
            ", ".join(f"{k} = {v:.4g}" for k, v in dut.params.items()) or "defaults",
            limits,
            f"{nominal_supply(d.name, d.device_class):g} V",
        ]
        for row, v in zip(rows, vals, strict=True):
            row.append(_esc(v))
    table = [[_esc(n), *row] for n, row in zip(names, rows, strict=True)]
    notes = [n for r in runs for n in r.notes]
    out = "<h2>Devices</h2>" + _table(table, ["", *[r.label for r in runs]])
    if notes:
        out += "".join(f"<p class='small'>{_esc(n)}</p>" for n in dict.fromkeys(notes))
    return out


def _um(v: float | None) -> str:
    return f"{v * 1e6:.4g}" if v else "?"


def _effects_section(runs: Sequence[Run]) -> str:
    from ..effects.engine import inspect_device

    # rules of different compact models share an id when they describe the same physics
    # (dibl, clm, ...); the label names the model's parameters, so the row shows it without
    # them and each cell's tooltip names the parameters of its model
    tables: list[dict[str, tuple[str, str]]] = []
    order: dict[str, tuple[str, str]] = {}  # rule id -> (category, effect name)
    for r in runs:
        got: dict[str, tuple[str, str]] = {}
        if r.dut is not None:
            try:
                _view, table = inspect_device(r.dut)
            except Exception as exc:
                got["(effects)"] = ("error", str(exc)[:200])
                order.setdefault("(effects)", ("", "effects"))
            else:
                for s in table:
                    detail = f"{s.rule.label}: {s.evidence_text() or s.detail}"
                    got[s.rule.id] = (s.status, detail)
                    name = re.sub(r"\s*\([^()]*\)\s*$", "", s.rule.label) or s.rule.label
                    order.setdefault(s.rule.id, (s.rule.category, name))
        tables.append(got)
    if not order:
        return "<h2>Effects</h2><p>no effect rules for these compact models</p>"
    cls = {"modelled": "on", "switched off": "off", "not in this model": "nim"}
    rows = []
    for rid, (category, name) in sorted(
        order.items(),
        key=lambda kv: list(dict.fromkeys(c for c, _ in order.values())).index(kv[1][0]),
    ):
        cells = []
        for got in tables:
            status, detail = got.get(rid, ("", ""))
            cells.append(
                f"<span class='{cls.get(status, 'bad')}' title='{_esc(detail)}'>{_esc(status)}"
                "</span>"
                if status
                else "<span class='nim'>no rule</span>"
            )
        rows.append([_esc(category), _esc(name), *cells])
    return (
        "<h2>Effects</h2><p class='small'>What each compact model covers at these conditions "
        "(rules of the effects engine; hover for the evidence).</p>"
        + _table(rows, ["category", "effect", *[r.label for r in runs]])
    )


def _scalar_table(runs: Sequence[Run], ref: int) -> str:
    ok = [r for r in runs if r.result is not None]
    if not ok:
        return ""
    names: dict[str, str] = {}
    for r in ok:
        assert r.result is not None
        for sc in r.result.scalars.values():
            names.setdefault(sc.name, sc.unit)
    ref_run = next((r for r in ok if r.subject == ref), ok[0])
    rows = []
    for name, unit in names.items():
        cells = []
        base = ref_run.result.scalars.get(name) if ref_run.result is not None else None
        for r in ok:
            assert r.result is not None
            s = r.result.scalars.get(name)
            if s is None:
                cells.append("")
                continue
            text = _num(s.value) if s.valid else f"<span class='nim'>{_num(s.value)}</span>"
            if base is not None and r is not ref_run:
                ch = 100.0 * relative_change(base.value, s.value)
                if math.isfinite(ch):
                    text += f" <span class='small'>({ch:+.3g} %)</span>"
            cells.append(f"<span class='num'>{text}</span>")
        rows.append([_esc(name), *cells, _esc(unit)])
    return _table(rows, ["quantity", *[r.label for r in ok], "unit"])


def _bench_section(bench_id: str, runs: Sequence[Run], cmp: Comparison) -> str:
    from ..testbench import get_bench

    title = get_bench(bench_id).title
    parts = [f"<h2>{_esc(title)} <span class='mono'>({_esc(bench_id)})</span></h2>"]
    try:
        merged: BenchResult = merge(runs, cmp)
    except ValueError as exc:
        return "".join(parts) + f"<p class='bad'>failed: {_esc(exc)}</p>"
    parts.append(f"<p class='mono'>{_esc(caption(merged))}</p>")
    parts.append(_scalar_table(runs, cmp.reference))
    parts.append("<div class='plots'>")
    groups = [g for g in merged.groups() if not g.startswith("Δ ")][:MAX_GROUPS]
    groups += [g for g in merged.groups() if g.startswith("Δ ")][:MAX_GROUPS]
    for group in groups:
        try:
            parts.append(f"<figure>{svg_of(merged, group)}</figure>")
        except Exception as exc:
            parts.append(f"<p class='bad'>plot {_esc(group)} failed: {_esc(exc)}</p>")
    parts.append("</div>")
    for n in merged.notes:
        parts.append(f"<p class='mono'>{_esc(n)}</p>")
    return "".join(parts)


def compare_report(
    ws: Workspace,
    sel: Selection,
    cmp: Comparison,
    benches: Sequence[str] | None = None,
    settings: dict[str, dict[str, Any]] | None = None,
    *,
    progress: Callable[[float, str], None] | None = None,
    cancel: Any = None,
) -> str:
    """The HTML page of comparison ``cmp``; ``benches`` default to the standard set of the
    selection's class."""
    devices = resolve(ws, sel, dataclasses.replace(cmp, sweep=[]))
    first = next((r.dut for r in devices if r.dut is not None), None)
    cls = first.device.device_class if first is not None else ""
    ids = list(benches or STANDARD_BENCHES.get(cls, ()))
    sections = [_devices_section(devices), _effects_section(devices)]
    for k, bid in enumerate(ids):
        if progress is not None:
            progress(k / max(len(ids), 1), bid)
        try:
            runs = run_all(ws, sel, cmp, bid, (settings or {}).get(bid), cancel=cancel)
        except ValueError as exc:
            sections.append(f"<h2>{_esc(bid)}</h2><p class='bad'>failed: {_esc(exc)}</p>")
            continue
        sections.append(_bench_section(bid, runs, cmp))
    files = []
    for r in devices:
        if r.dut is None:
            continue
        for f in r.dut.provenance()["model_files"]:  # type: ignore[attr-defined]
            files.append(
                (_esc(r.label), _esc(f["path"]), f"<span class='mono'>{f['sha256']}</span>")
            )
    labels = " vs. ".join(r.label for r in devices)
    info = [
        ("devices", _esc(labels)),
        ("temperature", f"{sel.temperature:g} °C"),
        ("linked", _esc(cmp.link.describe())),
        ("sweep", _esc(", ".join(c.label for c in cmp.sweep) or "none")),
        ("Δ", _esc(cmp.delta if cmp.delta != "none" else "change against the first device")),
    ]
    body = [
        f"<h1>Device comparison: {_esc(labels)}</h1>",
        f"<p>pdkInspector {_esc(__version__)}, "
        f"{datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}, Python {platform.python_version()} "
        f"({_esc(sys.platform)})</p>",
        _table(info, ["", ""]),
        *sections,
        "<h2>Model files (SHA-256)</h2>",
        _table(files, ["device", "file", "sha256"]),
    ]
    if progress is not None:
        progress(1.0, "done")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>pdkInspector comparison: {_esc(labels)}</title>"
        f"<style>{_CSS}{_EXTRA_CSS}</style></head><body>" + "".join(body) + "</body></html>\n"
    )


__all__ = ["compare_report"]
