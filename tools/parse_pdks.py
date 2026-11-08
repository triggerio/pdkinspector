# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-PARSE-01: parse and elaborate every library section of the PDKs in ``.pdk/``.

``uv run python -m tools.parse_pdks`` reads the model libraries copied out of the reference
container (see ``tools/refsim/fetch_pdks.py``), selects every ``.lib`` section of every entry file
and elaborates every top-level subcircuit at a geometry inside its model bins. It prints the
diagnostics grouped by code and writes ``tests/golden/parse/pdk_summary.json``.
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter
from pathlib import Path

from pdkinspector.core.netlist.diagnostics import Diagnostic, Severity
from pdkinspector.core.netlist.elaborate import Elaborator, declared_params
from pdkinspector.core.netlist.expr import ExprError
from pdkinspector.core.netlist.ir import LibUse, ModelCard, ParsedFile, Stmt, Subckt
from pdkinspector.core.netlist.library import Deck, DeckLoader

REPO = Path(__file__).resolve().parents[1]
PDK_DIR = REPO / ".pdk"
OUT = REPO / "tests" / "golden" / "parse" / "pdk_summary.json"

# (pdk, entry file, preamble files given first)
ENTRIES: list[tuple[str, str, tuple[str, ...]]] = [
    ("sky130A", "libs.tech/ngspice/sky130.lib.spice", ()),
    ("gf180mcuD", "libs.tech/ngspice/sm141064.ngspice", ("design.ngspice",)),
    ("gf180mcuD", "libs.tech/ngspice/sm141064_mim.ngspice", ("design.ngspice",)),
    ("gf180mcuD", "libs.tech/ngspice/smbb000149.ngspice", ("design.ngspice",)),
    *[
        (pdk, f"libs.tech/ngspice/models/{n}.lib", ())
        for pdk in ("ihp-sg13g2", "ihp-sg13cmos5l")
        for n in (
            "cornerMOSlv", "cornerMOShv", "cornerHBT", "cornerRES", "cornerCAP", "cornerDIO",
            "cornerMOSCAP",
        )
    ],
]  # fmt: skip


def _bin_geometry(deck: Deck, el: Elaborator, sub: Subckt) -> dict[str, float]:
    """l/w (in instance units) inside the first bin of the first binned model of ``sub``."""
    cards: list[ModelCard] = []

    def collect(body: list[Stmt]) -> None:
        for st in body:
            if isinstance(st, ModelCard):
                cards.append(st)

    collect(sub.body)
    if not cards:  # global models: look at the models used by the first instance
        cards = [c for c in deck.models.values() if "lmin" in c.param_dict()]
    for card in cards:
        raw = card.param_dict()
        if all(k in raw for k in ("lmin", "lmax", "wmin", "wmax")):
            try:
                lmin, lmax, wmin, wmax = (
                    float(el.eval_value(el.global_scope, raw[k]))  # type: ignore[arg-type]
                    for k in ("lmin", "lmax", "wmin", "wmax")
                )
            except (ExprError, ValueError):
                continue
            s = el.scale
            return {"l": 0.5 * (lmin + lmax) / s, "w": 0.5 * (wmin + wmax) / s}
    return {}


def _attempts(deck: Deck, el: Elaborator, sub: Subckt) -> list[dict[str, float]]:
    """Instance parameters to try: none, the bin geometry, 10 um x 10 um. Geometry goes to the
    parameters the subcircuit declares (``l``/``w``, or e.g. ``r_length=l`` in gf180): ngspice
    ignores undeclared ones (DISC-017)."""
    declared = declared_params(sub)
    alias = {text.strip().lower(): name for name, text in sub.defaults}

    def rename(geom: dict[str, float]) -> dict[str, float]:
        out = {}
        for key, value in geom.items():
            target = key if key in declared else alias.get(key)
            if target is not None:
                out[target] = value
        return out

    out: list[dict[str, float]] = [{}]
    geom = _bin_geometry(deck, el, sub)
    if geom:
        out.append(rename(geom))
    out.append(rename({"l": 10e-6, "w": 10e-6}))
    return out


# sections that only make sense together with others (the user loads them side by side)
DEPENDS: dict[tuple[str, str], tuple[tuple[str, str], ...]] = {
    ("sm141064.ngspice", "cap_mim"): (
        ("sm141064.ngspice", "typical"),
        ("sm141064.ngspice", "mimcap_typical"),
    ),
    ("sm141064.ngspice", "moscap"): (("sm141064.ngspice", "typical"),),
    ("sm141064_mim.ngspice", "cap_mim_new"): (
        ("sm141064.ngspice", "typical"),
        ("sm141064.ngspice", "mimcap_typical"),
    ),
    ("smbb000149.ngspice", "statistical"): (("sm141064.ngspice", "statistical"),),
}


def survey_section(
    loader: DeckLoader, path: Path, section: str, preamble: tuple[str, ...]
) -> dict[str, object]:
    t0 = time.time()
    pre = [path.parent / p for p in preamble]
    deck = loader.load(path, section, preamble=pre)
    for extra_file, extra in DEPENDS.get((path.name, section), ()):
        loader.add_section(path.parent / extra_file, extra)
    el = Elaborator(deck)
    n_elements = 0
    problems: list[Diagnostic] = list(deck.diagnostics.items)
    names = deck.toplevel_subckts()
    for name in names:
        kept: list[Diagnostic] = []
        for k, params in enumerate(_attempts(deck, el, deck.subckts[name])):
            el.forget_reports()
            n0 = len(el.diags)
            flat = el.elaborate_subckt(name, params)
            new = el.diags.items[n0:]
            del el.diags.items[n0:]
            if k == 0:
                kept = new
            if not any(d.severity is Severity.ERROR or d.code == "behavioral-element" for d in new):
                kept = new
                break
        el.diags.items.extend(kept)
        n_elements += len(flat.elements)
    problems.extend(el.diags.items)
    counts = Counter(d.code for d in problems)
    return {
        "section": section,
        "subckts": len(names),
        "elements": n_elements,
        "files": len(deck.files),
        "seconds": round(time.time() - t0, 2),
        "diagnostics": dict(counts),
        "_items": problems,
    }


def root_sections(pf: ParsedFile) -> list[str]:
    """Sections that no other section of the file calls (the corners; the rest are helpers)."""
    called: set[str] = set()

    def walk(body: list[Stmt]) -> None:
        for st in body:
            if isinstance(st, LibUse):
                called.add(st.section)

    for lib in pf.sections.values():
        walk(lib.body)
    return [n for n in pf.sections if n not in called]


def survey(
    only: str | None = None, *, verbose: bool = False
) -> tuple[dict[str, list[dict[str, object]]], list[tuple[str, Diagnostic]]]:
    """Survey all (or one) PDK: per entry file the per-section summaries, and all diagnostics."""
    cache: dict[str, object] = {}
    summary: dict[str, list[dict[str, object]]] = {}
    all_items: list[tuple[str, Diagnostic]] = []
    for pdk, rel, preamble in ENTRIES:
        if only and pdk != only:
            continue
        path = PDK_DIR / pdk / rel
        if not path.is_file():
            print(f"missing {path}", file=sys.stderr)
            continue
        loader = DeckLoader(cache=cache)  # type: ignore[arg-type]
        sections = root_sections(loader.parse_file(path.resolve()))
        res = []
        for sec in sections:
            sloader = DeckLoader(cache=loader.cache)
            r = survey_section(sloader, path, sec, preamble)
            items = r.pop("_items")
            all_items.extend((f"{pdk}:{sec}", d) for d in items)  # type: ignore[attr-defined]
            r.pop("seconds")  # not reproducible
            res.append(r)
            if verbose:
                print(
                    f"{pdk:15s} {Path(rel).name:24s} {sec:20s} {r['subckts']:4d} subckts "
                    f"{r['elements']:5d} elements  {r['diagnostics']}"
                )
        summary[f"{pdk}/{rel}"] = res
    return summary, all_items


def main(argv: list[str]) -> int:
    only = argv[0] if argv else None
    summary, all_items = survey(only, verbose=True)
    if not only:
        OUT.parent.mkdir(parents=True, exist_ok=True)
        OUT.write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8", newline="\n")
    seen: Counter[str] = Counter()
    print("\nDistinct diagnostics (first section in which they occur):")
    shown: set[str] = set()
    for tag, d in all_items:
        key = f"{d.code}|{d.message[:90]}"
        if key in shown:
            continue
        shown.add(key)
        seen[d.code] += 1
        if seen[d.code] <= 12:
            print(f"  [{tag}] {str(d)[-300:]}")
    print({c: n for c, n in seen.items()})
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
