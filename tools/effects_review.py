# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-EFF-03 helper: check every parameter that a rule relies on against the Verilog-A source of
the model. A parameter that is only *declared* (one occurrence) is not implemented (e.g. RTH0 of
the SPICE BJT); one that occurs in no source file does not exist. Prints a table.

``uv run python -m tools.effects_review``
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from pdkinspector.core.effects import load_rulesets
from pdkinspector.core.effects.engine import FAMILY_SUFFIXES, names_in

REPO = Path(__file__).resolve().parents[1]
VA = REPO / "models" / "va"
SOURCES = {
    "bsim4v8": [VA / "vacask" / "spice" / "bsim4v8.va"],
    "psp103": [VA / "ihp" / "psp103"],
    "vbic_1p3": [VA / "ihp" / "vbic_1p3"],
    "r3_cmc": [VA / "ihp" / "r3_cmc"],
    "diode": [VA / "vacask" / "spice" / "diode.va"],
    "bjt": [VA / "vacask" / "spice" / "bjt.va"],
    "hicum_l2": [VA / "hicum" / "l2" / "hicumL2V2p4p0.va"],
    "hicum_l0": [VA / "hicum" / "l0" / "hicumL0_v2p1p0.va"],
}


def source_text(model: str) -> str:
    parts: list[str] = []
    for p in SOURCES[model]:
        files = (
            [p]
            if p.is_file()
            else sorted(
                f
                for f in p.iterdir()
                if f.suffix in (".va", ".include") and "patched" not in f.name
            )
        )
        parts += [f.read_text(encoding="utf-8", errors="replace") for f in files]
    return "\n".join(parts)


def used_names(model: str) -> dict[str, set[str]]:
    """Parameters per rule: evidence, conditions and perturbation blocks (families expanded)."""
    out: dict[str, set[str]] = {}
    for r in load_rulesets()[model].rules:
        names: list[str] = list(r.evidence)
        for e in (r.modelled_if, r.available_if):
            if e:
                names += names_in(e)
        if r.perturb:
            for block in (r.perturb.disable, r.perturb.enable, r.perturb.with_):
                names += list(block)
        flat: set[str] = set()
        for n in names:
            n = n.lower()
            if n.startswith(("given_", "osdi_")):
                continue
            if n.startswith("~"):
                flat.update(n[1:] + s for s in FAMILY_SUFFIXES)
            else:
                flat.add(n)
        out[r.id] = flat
    return out


def occurrences(text: str, name: str) -> int:
    return len(re.findall(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", text, re.I))


def review(model: str) -> list[tuple[str, str, int]]:
    """(rule, parameter, occurrences) for every parameter name with fewer than 2 occurrences
    among those that occur at all (family members that do not exist are skipped)."""
    text = source_text(model)
    rows: list[tuple[str, str, int]] = []
    for rule, names in used_names(model).items():
        for n in sorted(names):
            k = occurrences(text, n)
            if k == 1:
                rows.append((rule, n, k))
    return rows


def main() -> None:
    bad = 0
    for model in SOURCES:
        rows = review(model)
        print(f"## {model}: {len(rows)} parameter(s) declared but never used")
        for rule, n, _ in rows:
            print(f"   {rule}: {n}")
        bad += len(rows)
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
