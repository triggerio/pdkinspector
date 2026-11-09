# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference overlay (FR-GUI-05, P5-5): stored reference-simulator data for the same case.

``ReferenceStore(folder)`` reads ``meta.json`` and the ``<case>.npz`` files written by
``tools/refsim/ngspice_bench.py`` (development and validation aid; the folder is
``tests/golden/bench`` in the repository). ``find`` returns the reference curves of a bench result
if a stored case has the same device, bench and temperature.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .results import BenchResult, Curve


class ReferenceStore:
    def __init__(self, folder: str | Path) -> None:
        self.folder = Path(folder)
        meta = self.folder / "meta.json"
        self.cases: dict[str, dict[str, object]] = {}
        self.simulator = ""
        if meta.is_file():
            raw = json.loads(meta.read_text(encoding="utf-8"))
            self.cases = dict(raw.get("cases", {}))
            self.simulator = str(raw.get("simulator", ""))

    def __len__(self) -> int:
        return len(self.cases)

    def case_for(self, device: str, bench: str, temperature: float) -> str | None:
        for name, c in self.cases.items():
            if (
                c.get("device") == device
                and c.get("bench") == bench
                and float(c.get("temperature", 27.0)) == float(temperature)  # type: ignore[arg-type]
            ):
                return name
        return None

    def find(self, result: BenchResult) -> list[Curve]:
        """Reference curves matching ``result`` (empty if nothing is stored for it)."""
        prov = result.provenance
        name = self.case_for(
            str(prov.get("device", "")), result.bench_id, float(prov.get("temperature_C", 27.0))
        )
        if name is None:
            return []
        data = np.load(self.folder / f"{name}.npz")
        out: list[Curve] = []
        if result.bench_id in ("mos.id_vgs", "mos.id_vds"):
            pol = float(prov.get("polarity", 1.0))
            for key in {k.split("|")[0] for k in data.files}:
                if f"{key}|i_d" not in data.files:
                    continue
                fam = key.replace("vds=", "Vds = ").replace("vgs=", "Vgs = ")
                label = f"Id, {fam} V"
                match = [c for c in result.curves if c.label == label]
                if match:
                    base = match[0]
                    out.append(
                        Curve(
                            f"{simulator_name(self)}: {label}",
                            base.x,
                            pol * np.asarray(data[f"{key}|i_d"]),
                            base.x_label,
                            base.y_label,
                            base.x_unit,
                            base.y_unit,
                            group=base.group,
                            family=f"{base.family} (reference)",
                            variant=simulator_name(self),
                        )
                    )
        return out


def simulator_name(store: ReferenceStore) -> str:
    return store.simulator or "reference"
