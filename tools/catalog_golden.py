# SPDX-License-Identifier: GPL-3.0-or-later
"""Freeze the device catalogue of every PDK (VER-CAT-01/02).

``uv run python -m tools.catalog_golden`` scans the PDK copies in ``.pdk/`` and writes
``tests/golden/catalog/<pdk>.json``: per entry file the nominal corner, the corners and for every
device its class, kind, terminal roles, models, variants, wrapper and the corners it exists in.
The lists were reviewed by sampling (docs/validation/phase4.md); a change shows up as a test
failure and has to be reviewed again.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from pdkinspector.core.catalog.catalog import Catalog, attach_corners, build_catalog
from pdkinspector.core.scan.layouts import EntryPoint, detect_entries
from pdkinspector.core.scan.scanner import ScanLimits, scan_folder

REPO = Path(__file__).resolve().parents[1]
PDK_DIR = REPO / ".pdk"
OUT = REPO / "tests" / "golden" / "catalog"
PDKS = ("sky130A", "gf180mcuD", "ihp-sg13g2", "ihp-sg13cmos5l")
SCAN_DEPTH = 4


def entry_record(root: Path, entry: EntryPoint, cache: dict) -> dict[str, object]:  # type: ignore[type-arg]
    cat: Catalog = build_catalog(entry, cache=cache)
    attach_corners(cat, cache=cache)
    corners = entry.corners or entry.sections
    devices: dict[str, object] = {}
    for name, d in sorted(cat.devices.items()):
        devices[name] = {
            "class": d.device_class,
            "class_source": d.class_source,
            "kind": d.kind,
            "helper": d.helper,
            "ports": list(d.ports),
            "roles": d.roles,
            "models": d.models,
            "variants": d.variants,
            "wrapper": d.wrapper,
            "corners": "all" if d.corners == corners else d.corners,
        }
    return {
        "kind": entry.kind,
        "pdk": entry.pdk,
        "nominal": entry.nominal,
        "corners": corners,
        "sections": entry.sections,
        "preamble": [p.name for p in entry.preamble],
        "devices": devices,
    }


def snapshot(pdk: str) -> dict[str, object]:
    root = PDK_DIR / pdk
    res = scan_folder(root, ScanLimits(max_depth=SCAN_DEPTH))
    cache: dict = {}  # type: ignore[type-arg]
    entries = {}
    for e in detect_entries(res):
        rel = e.path.relative_to(root).as_posix()
        entries[rel] = entry_record(root, e, cache)
    return {"pdk": pdk, "files": len(res.files), "entries": entries}


def main(argv: list[str]) -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for pdk in argv or PDKS:
        snap = snapshot(pdk)
        (OUT / f"{pdk}.json").write_text(
            json.dumps(snap, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        n = sum(len(e["devices"]) for e in snap["entries"].values())  # type: ignore[attr-defined]
        print(f"{pdk}: {len(snap['entries'])} entries, {n} devices")  # type: ignore[arg-type]
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
