# SPDX-License-Identifier: GPL-3.0-or-later
"""CSV and JSON export/import of bench results (FR-EXP-01, FR-EXP-04, VER-EXP-01).

Numbers are written with ``repr`` (shortest string that reads back bit-identically), in SI units
without prefixes. A CSV file starts with ``# key: value`` metadata lines (device, corner,
temperature, settings, tool version) so that a plot's data is self-explanatory.
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import numpy as np

from ..results import BenchResult, Check, Curve, Scalar


def _metadata(result: BenchResult) -> list[tuple[str, str]]:
    prov = result.provenance
    rows = [
        ("bench", f"{result.bench_id} ({result.title})"),
        ("device", str(prov.get("device", ""))),
        ("corner", str(prov.get("corner", ""))),
        ("temperature_C", str(prov.get("temperature_C", ""))),
        ("instance_params", json.dumps(prov.get("instance_params", {}), sort_keys=True)),
        ("settings", json.dumps(result.settings, sort_keys=True, default=str)),
        ("tool", str(prov.get("tool", ""))),
        ("time", str(prov.get("time", ""))),
    ]
    for lib in prov.get("osdi_libraries", []) or []:
        rows.append(("osdi", f"{lib['file']} sha256={lib['sha256']}"))
    return rows


def curve_column_names(c: Curve) -> tuple[str, str]:
    unit = lambda u: f" [{u}]" if u else ""  # noqa: E731
    return (
        f"{c.x_label or 'x'}{unit(c.x_unit)} | {c.label}",
        f"{c.y_label or c.label}{unit(c.y_unit)} | {c.label}",
    )


def write_csv(result: BenchResult, path: str | Path, curves: Iterable[Curve] | None = None) -> None:
    """Write ``curves`` (default: all) in wide format: an x and a y column per curve."""
    chosen = list(curves if curves is not None else result.curves)
    with Path(path).open("w", encoding="utf-8", newline="") as fh:
        for k, v in _metadata(result):
            fh.write(f"# {k}: {v}\n")
        w = csv.writer(fh, lineterminator="\n")
        w.writerow([n for c in chosen for n in curve_column_names(c)])
        rows = max((len(c.x) for c in chosen), default=0)
        for i in range(rows):
            row: list[str] = []
            for c in chosen:
                if i < len(c.x):
                    row += [repr(float(c.x[i])), repr(float(c.y[i]))]
                else:
                    row += ["", ""]
            w.writerow(row)


def read_csv(path: str | Path) -> tuple[dict[str, str], list[Curve]]:
    """Read a file written by :func:`write_csv`: metadata and curves (labels, units, data)."""
    meta: dict[str, str] = {}
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    body = []
    for ln in lines:
        if ln.startswith("# "):
            k, _, v = ln[2:].partition(": ")
            meta.setdefault(k, v) if k != "osdi" else meta.__setitem__(k, v)
        else:
            body.append(ln)
    rows = list(csv.reader(body))
    header, data = rows[0], rows[1:]
    curves: list[Curve] = []
    for j in range(0, len(header), 2):
        xs = [r[j] for r in data if len(r) > j and r[j] != ""]
        ys = [r[j + 1] for r in data if len(r) > j + 1 and r[j + 1] != ""]
        xl, _, label = header[j].partition(" | ")
        yl, _, _ = header[j + 1].partition(" | ")
        curves.append(
            Curve(
                label,
                np.array([float(v) for v in xs]),
                np.array([float(v) for v in ys]),
                *_split_unit(xl),
                *_split_unit(yl),
            )
        )
    return meta, curves


def _split_unit(text: str) -> tuple[str, str]:
    if text.endswith("]") and " [" in text:
        name, _, unit = text[:-1].rpartition(" [")
        return name, unit
    return text, ""


# --- JSON -----------------------------------------------------------------------------


# --- JSON ---------------------------------------------------------------------------
def result_to_dict(result: BenchResult) -> dict[str, Any]:
    return {
        "bench_id": result.bench_id,
        "title": result.title,
        "settings": result.settings,
        "provenance": result.provenance,
        "notes": result.notes,
        "scalars": {
            k: {"value": s.value, "unit": s.unit, "description": s.description, "valid": s.valid}
            for k, s in result.scalars.items()
        },
        "tables": result.tables,
        "checks": [
            {
                "id": c.id,
                "passed": c.passed,
                "value": c.value,
                "limit": c.limit,
                "message": c.message,
            }
            for c in result.checks
        ],
        "curves": [
            {
                "label": c.label,
                "group": c.group,
                "family": c.family,
                "variant": c.variant,
                "series": c.series,
                "x_label": c.x_label,
                "y_label": c.y_label,
                "x_unit": c.x_unit,
                "y_unit": c.y_unit,
                "log_x": c.log_x,
                "log_y": c.log_y,
                "x": [float(v) for v in c.x],
                "y": [float(v) for v in c.y],
            }
            for c in result.curves
        ],
    }


def result_from_dict(d: dict[str, Any]) -> BenchResult:
    res = BenchResult(d["bench_id"], d["title"])
    res.settings = d.get("settings", {})
    res.provenance = d.get("provenance", {})
    res.notes = list(d.get("notes", []))
    res.tables = d.get("tables", {})
    res.scalars = {
        k: Scalar(k, v["value"], v["unit"], v["description"], v["valid"])
        for k, v in d.get("scalars", {}).items()
    }
    res.checks = [Check(**c) for c in d.get("checks", [])]
    for c in d.get("curves", []):
        res.curves.append(
            Curve(
                c["label"],
                np.array(c["x"]),
                np.array(c["y"]),
                c["x_label"],
                c["y_label"],
                c["x_unit"],
                c["y_unit"],
                c["log_x"],
                c["log_y"],
                c["group"],
                c["family"],
                c.get("variant", ""),
                c.get("series", ""),
            )
        )
    return res


def write_json(result: BenchResult, path: str | Path) -> None:
    Path(path).write_text(
        json.dumps(result_to_dict(result), indent=1, default=str) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def read_json(path: str | Path) -> BenchResult:
    return result_from_dict(json.loads(Path(path).read_text(encoding="utf-8")))
