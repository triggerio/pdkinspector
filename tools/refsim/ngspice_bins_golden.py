# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden data for VER-PARSE-04: bin selection at the edges of every bin, ngspice vs. pdkInspector.

``uv run python -m tools.refsim.ngspice_bins_golden`` writes ``tests/golden/parse/bins.json``. The
cases are derived from the bin limits found in the fixture model files: for every distinct ``l``
edge (and ``w`` edge) the geometry exactly at the edge and at -2 nm, -0.5 nm, +0.5 nm, +2 nm, plus
random interior points and ``nf``/``m`` variants. ngspice reports the limits of the bin it chose
and the drain current at the stored bias.
"""

from __future__ import annotations

import json
import random

from pdkinspector.core.netlist.elaborate import Elaborator

from .docker import REPO, tool_versions
from .ngspice_bins import BinCase, run
from .parse_cases import fixture_deck

FIXTURES = REPO / "tests" / "fixtures" / "sky130"
CONTAINER_FIXTURES = "/work/tests/fixtures/sky130"
OUT = REPO / "tests" / "golden" / "parse" / "bins.json"

DEVICES = {
    "nfet_01v8": {
        "subckt": "sky130_fd_pr__nfet_01v8",
        "bias": {"vd": 1.0, "vg": 1.0, "vs": 0.0},
        "l_mid": 0.4,
        "w_mid": 3.5,
    },
    "pfet_01v8": {
        "subckt": "sky130_fd_pr__pfet_01v8",
        "bias": {"vd": 0.8, "vg": 0.8, "vs": 1.8},
        "l_mid": 0.4,
        "w_mid": 3.5,
    },
}


def container_files(dev: str) -> tuple[str, ...]:
    base = f"{CONTAINER_FIXTURES}/sky130_fd_pr__{dev}"
    return (
        f"{base}__tt.pm3.spice",
        f"{base}__mismatch.corner.spice",
        f"{CONTAINER_FIXTURES}/lod.spice",
    )


def edges(dev: str) -> tuple[list[float], list[float]]:
    """Distinct l and w bin edges of the device, in micrometres."""
    deck = fixture_deck(dev)
    sub = deck.subckts[DEVICES[dev]["subckt"]]  # type: ignore[index]
    el = Elaborator(deck)
    ls: set[float] = set()
    ws: set[float] = set()
    from pdkinspector.core.netlist.ir import ModelCard

    for st in sub.body:
        if isinstance(st, ModelCard):
            raw = st.param_dict()
            ls |= {float(el.eval_value(el.global_scope, raw[k])) for k in ("lmin", "lmax")}  # type: ignore[arg-type]
            ws |= {float(el.eval_value(el.global_scope, raw[k])) for k in ("wmin", "wmax")}  # type: ignore[arg-type]
    return sorted(x / 1e-6 for x in ls), sorted(x / 1e-6 for x in ws)


def make_cases(dev: str, seed: int) -> list[BinCase]:
    spec = DEVICES[dev]
    l_edges, w_edges = edges(dev)
    files = container_files(dev)
    bias = dict(spec["bias"])  # type: ignore[arg-type]
    cases: list[BinCase] = []

    def add(l: float, w: float, **kw: float) -> None:  # noqa: E741
        cases.append(
            BinCase(str(spec["subckt"]), files, round(l, 6), round(w, 6), **bias, **kw)  # type: ignore[arg-type]
        )

    for delta in (-2e-3, -0.5e-3, 0.0, 0.5e-3, 2e-3):  # micrometres
        for e in l_edges:
            add(e + delta, float(spec["w_mid"]))  # type: ignore[arg-type]
        for e in w_edges:
            add(float(spec["l_mid"]), e + delta)  # type: ignore[arg-type]
    rng = random.Random(seed)
    for _ in range(30):
        add(rng.uniform(l_edges[0], l_edges[-1]), rng.uniform(w_edges[0], w_edges[-1]))
    add(0.5, 2.0, nf=2.0)
    add(0.5, 4.0, nf=4.0)
    add(0.5, 2.0, mult=3.0)
    return list(dict.fromkeys(cases))


def main() -> None:
    payload: dict[str, object] = {"meta": {"simulator": tool_versions().get("ngspice")}}
    out: dict[str, list[dict[str, object]]] = {}
    for dev in DEVICES:
        cases = make_cases(dev, seed=20261107)
        results = run(cases)
        out[dev] = [
            {
                "l": c.l, "w": c.w, "nf": c.nf, "m": c.mult,
                "ngspice": r,
            }
            for c, r in zip(cases, results, strict=True)
        ]  # fmt: skip
        found = sum(r is not None for r in results)
        print(f"{dev}: {len(cases)} cases, ngspice found a model for {found}")
    payload["devices"] = out
    payload["bias"] = {d: DEVICES[d]["bias"] for d in DEVICES}
    OUT.write_text(json.dumps(payload, indent=0) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
