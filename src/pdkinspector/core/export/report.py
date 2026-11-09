# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained HTML device report (FR-EXP-03): device info, effects table, the standard plots
(inline SVG), settings, tool version and the SHA-256 of every model file used.

The page has no external resources (no scripts, fonts, images or links), so it can be mailed or
archived as a single file (VER-EXP-03).
"""

from __future__ import annotations

import html
import io
import platform
import re
import sys
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any

from ... import __version__
from ..effects import inspect_device
from ..results import BenchResult
from ..session import DeviceUnderTest
from ..testbench import get_bench
from .image import caption, plot_group

#: benches of a standard report (no harmonic balance: those take long)
STANDARD_BENCHES: dict[str, tuple[str, ...]] = {
    "mos": ("mos.op", "mos.id_vgs", "mos.id_vds", "mos.gm_id", "mos.cap", "mos.mag", "mos.noise"),
    "bjt": ("bjt.op", "bjt.gummel", "bjt.beta", "bjt.ic_vce", "bjt.cap", "bjt.mag", "bjt.noise"),
    "resistor": ("res.r_vs_v", "res.r_vs_t", "res.z_vs_f", "res.noise"),
    "capacitor": ("cap.c_vs_v", "cap.c_vs_t", "cap.q_vs_f", "cap.noise"),
    "diode": ("diode.iv", "diode.cv", "diode.noise"),
}

_CSS = """
body{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:2em auto;max-width:1100px;
color:#1b1b1b;background:#fff;line-height:1.4}
h1{font-size:1.6em}h2{margin-top:1.8em;border-bottom:1px solid #ccc;padding-bottom:.2em}
table{border-collapse:collapse;margin:.6em 0;font-size:.9em}
td,th{border:1px solid #ccc;padding:.25em .6em;text-align:left;vertical-align:top}
th{background:#f2f2f2}.mono{font-family:Consolas,monospace;font-size:.85em}
.on{color:#2e7d32}.off{color:#ef6c00}.nim{color:#757575}.bad{color:#b00020}
.plots{display:flex;flex-wrap:wrap;gap:1em}.plots figure{margin:0}
figcaption{font-size:.75em;color:#555;max-width:640px}svg{max-width:100%;height:auto}
"""


def _esc(x: object) -> str:
    return html.escape(str(x))


def svg_of(result: BenchResult, group: str) -> str:
    """Inline SVG of one plot group (no XML header, namespaces or metadata)."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt

    # text as <text> elements, not as glyph shapes reused through <use href>: some viewers
    # dropped every label of inline plots that way (plan §5 open defect D-1)
    with matplotlib.rc_context({"svg.fonttype": "none"}):
        fig, ax = plt.subplots(figsize=(6.4, 4.4))
        plot_group(result, group, ax)
        fig.tight_layout()
        buf = io.StringIO()
        fig.savefig(buf, format="svg", metadata={"Date": None, "Creator": "pdkInspector"})
        plt.close(fig)
    return strip_svg(buf.getvalue())


def strip_svg(text: str) -> str:
    """Remove everything from matplotlib's SVG that refers to the outside world.

    matplotlib draws text (and tick marks) as shapes in ``<defs>`` reused by
    ``<use xlink:href="#id">``; those page-local references are kept as SVG 2 ``href``,
    or the plot loses all of its text.
    """
    text = re.sub(r"<\?xml.*?\?>", "", text, flags=re.S)
    text = re.sub(r"<!DOCTYPE.*?>", "", text, flags=re.S)
    text = re.sub(r"<metadata>.*?</metadata>", "", text, flags=re.S)
    text = re.sub(r'\s+xmlns(:\w+)?="[^"]*"', "", text)
    text = re.sub(r'\sxlink:href="(#[^"]*)"', r' href="\1"', text)
    text = re.sub(r'\s+xlink:href="[^"]*"', "", text)
    return text.strip()


def _table(rows: Sequence[Sequence[object]], header: Sequence[str]) -> str:
    out = ["<table><tr>" + "".join(f"<th>{_esc(h)}</th>" for h in header) + "</tr>"]
    for r in rows:
        out.append("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>")
    out.append("</table>")
    return "".join(out)


def _bench_section(result: BenchResult) -> str:
    parts = [f"<h2>{_esc(result.title)} <span class='mono'>({_esc(result.bench_id)})</span></h2>"]
    parts.append(f"<p class='mono'>{_esc(caption(result))}</p>")
    if result.scalars:
        rows = [
            (
                _esc(s.name),
                f"{s.value:.6g}" if s.valid else f"<span class='bad'>{s.value:.6g}</span>",
                _esc(s.unit),
                _esc(s.description),
            )
            for s in result.scalars.values()
        ]
        parts.append(_table(rows, ["quantity", "value", "unit", "description"]))
    parts.append("<div class='plots'>")
    for group in result.groups():
        try:
            parts.append(f"<figure>{svg_of(result, group)}</figure>")
        except Exception as exc:
            parts.append(f"<p class='bad'>plot {_esc(group)} failed: {_esc(exc)}</p>")
    parts.append("</div>")
    settings = ", ".join(f"{k} = {v}" for k, v in result.settings.items())
    parts.append(f"<details open><summary>settings</summary><p class='mono'>{_esc(settings)}</p>")
    parts.append("</details>")
    if result.checks:
        check_rows = [
            (
                _esc(c.id),
                "<span class='on'>ok</span>" if c.passed else "<span class='bad'>FAILED</span>",
                _esc(c.message),
            )
            for c in result.checks
        ]
        parts.append(_table(check_rows, ["self-check", "result", "message"]))
    for n in result.notes:
        parts.append(f"<p class='mono'>{_esc(n)}</p>")
    return "".join(parts)


def _effects_section(dut: DeviceUnderTest) -> str:
    try:
        view, table = inspect_device(dut)
    except Exception as exc:
        return f"<h2>Effects</h2><p class='bad'>{_esc(exc)}</p>"
    if view is None:
        return "<h2>Effects</h2><p>no effect rules for this compact model</p>"
    cls = {"modelled": "on", "switched off": "off", "not in this model": "nim"}
    rows = [
        (
            _esc(s.rule.category),
            _esc(s.rule.label),
            f"<span class='{cls.get(s.status, 'bad')}'>{_esc(s.status)}</span>",
            f"<span class='mono'>{_esc(s.evidence_text() or s.detail)}</span>",
        )
        for s in table
    ]
    head = f"<p>compact model <b>{_esc(view.osdi)}</b>, element {_esc(view.element)}</p>"
    return "<h2>Effects</h2>" + head + _table(rows, ["category", "effect", "status", "evidence"])


def device_report(
    dut: DeviceUnderTest,
    benches: Sequence[str] | None = None,
    settings: dict[str, dict[str, Any]] | None = None,
    *,
    progress: Callable[[float, str], None] | None = None,
) -> str:
    """The HTML report of ``dut``; ``benches`` default to the standard set of its class."""
    ids = list(benches or STANDARD_BENCHES.get(dut.device.device_class, ()))
    results: list[BenchResult | tuple[str, str]] = []
    for k, bid in enumerate(ids):
        if progress is not None:
            progress(k / max(len(ids), 1), bid)
        try:
            results.append(get_bench(bid).run(dut, (settings or {}).get(bid)))
        except Exception as exc:
            results.append((bid, str(exc)))
    prov = dut.provenance()
    d = dut.device
    info = [
        ("device", _esc(d.name)),
        ("class / kind", _esc(f"{d.device_class} / {d.kind}")),
        ("terminal roles", _esc(", ".join(f"{p}: {r}" for p, r in d.roles.items()))),
        ("corner", _esc(dut.corner)),
        ("temperature", f"{dut.temperature:g} °C"),
        ("instance parameters", _esc(", ".join(f"{k} = {v:g}" for k, v in dut.params.items()))),
    ]
    files = [
        (_esc(f["path"]), f"<span class='mono'>{_esc(f['sha256'])}</span>")
        for f in prov["model_files"]  # type: ignore[attr-defined]
    ]
    libs = [
        (_esc(f["file"]), f"<span class='mono'>{_esc(f['sha256'])}</span>")
        for f in prov["osdi_libraries"]  # type: ignore[attr-defined]
    ]
    body = [
        f"<h1>Device report: {_esc(d.name)}</h1>",
        f"<p>pdkInspector {_esc(__version__)}, "
        f"{datetime.now(UTC).strftime('%Y-%m-%d %H:%M UTC')}, Python {platform.python_version()} "
        f"({_esc(sys.platform)})</p>",
        _table(info, ["property", "value"]),
        "<h2>Model files (SHA-256)</h2>",
        _table(files, ["file", "sha256"]),
        _table(libs, ["compiled OSDI model", "sha256"]),
        _effects_section(dut),
    ]
    for r in results:
        if isinstance(r, BenchResult):
            body.append(_bench_section(r))
        else:
            body.append(f"<h2>{_esc(r[0])}</h2><p class='bad'>failed: {_esc(r[1])}</p>")
    return (
        "<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        f"<title>pdkInspector report: {_esc(d.name)}</title><style>{_CSS}</style></head><body>"
        + "".join(body)
        + "</body></html>\n"
    )


def check_self_contained(text: str) -> list[str]:
    """Problems that would make the report depend on the outside world (VER-EXP-03)."""
    problems = [
        f"external reference: {m}"
        for m in re.findall(r"""(?:src|href|action|data|poster)\s*=\s*['"]([^'"#][^'"]*)""", text)
    ]
    problems += [f"URL: {u}" for u in re.findall(r"https?://[^\s'\"<>)]+", text)]
    problems += [f"script element {m}" for m in re.findall(r"<script", text, re.I)]
    problems += [f"@import {m}" for m in re.findall(r"@import", text)]
    return problems
