# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-EFF-02: sensitivity sweep. Every model parameter that the card or instance sets is
changed by +10 % and -10 %; the parameters with > 1 % influence on a standard characteristic
(probe) that no rule references are listed.

``uv run python -m tools.effects_sensitivity [target ...]`` writes
``docs/validation/effects_sensitivity/<target>.json`` and a summary table on stdout. The
unreferenced influential parameters are reviewed in ``docs/validation/effects_review.md``.
"""

from __future__ import annotations

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from pdkinspector.core.effects import inspect_device, load_rulesets, probes_for, with_parameters
from pdkinspector.core.effects.engine import FAMILY_SUFFIXES, names_in
from pdkinspector.core.effects.probes import measure, relative_change
from tools.effects_matrix import TARGET_BY_NAME, TARGETS, build

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "validation" / "effects_sensitivity"
THRESHOLD = 0.01
DELTA = 0.10

#: the standard characteristics: DC, small-signal, capacitances and noise (no stress probes)
STANDARD = {
    "mos": ["id_sat", "id_lin", "id_sub", "id_off", "id_body", "gm_sat", "gds_sat", "gmb_sat",
            "ig_on", "ib_gidl", "ib_impact", "cgg", "cgd_sat", "cbb", "sid_thermal",
            "sid_flicker", "id_hot"],
    "bjt": ["ic_on", "ic_low", "ic_hi", "ic_vce", "ib_on", "ib_low", "ib_hi", "ib_aval", "ic_sat",
            "is_sub", "cbb", "cbc", "css", "y21_ph_hf", "sic_shot", "sib_flicker", "ic_hot"],
    "resistor": ["i_nom", "i_hv", "i_hot", "c_p", "c_sub", "si_thermal", "si_flicker"],
    "diode": ["i_fwd", "i_fwd_low", "i_rev", "i_hot", "c_rev", "c_fwd", "si_shot", "si_flicker"],
}  # fmt: skip


def referenced(model: str) -> set[str]:
    """Every parameter name a rule of the model mentions (evidence, conditions, perturbations);
    families (``~x``) stand for x and its suffixed members."""
    rs = load_rulesets()[model]
    out: set[str] = set()

    def add(name: str) -> None:
        name = name.lower()
        if name.startswith("~"):
            out.update(name[1:] + s for s in FAMILY_SUFFIXES)
        else:
            out.add(name)

    for r in rs.rules:
        for n in r.evidence:
            add(n)
        for e in (r.modelled_if, r.available_if):
            if e:
                for n in names_in(e):
                    add(n)
        if r.perturb:
            for block in (r.perturb.disable, r.perturb.enable, r.perturb.with_):
                for n in block:
                    add(n)
    return out


def _sweep(args: tuple[str, list[str]]) -> dict[str, dict[str, float]]:
    """Worker: influence of each parameter in ``names`` on each standard probe."""
    target_name, names = args
    target = TARGET_BY_NAME[target_name]
    dut = build(target)
    view, _ = inspect_device(dut)
    assert view is not None
    table = probes_for(dut.device.device_class)
    probes = [table[n] for n in STANDARD[dut.device.device_class] if n in table]

    def values(d) -> list[float]:  # type: ignore[no-untyped-def]
        out = []
        for p in probes:
            try:
                out.append(measure(p, d))
            except Exception:
                out.append(float("nan"))
        return out

    base = values(dut)
    res: dict[str, dict[str, float]] = {}
    for name in names:
        v0 = view.values[name]
        infl: dict[str, float] = {}
        for sign in (1.0 + DELTA, 1.0 - DELTA):
            try:
                got = values(with_parameters(dut, view, {name: v0 * sign}))
            except Exception:
                continue
            for p, b, g in zip(probes, base, got, strict=True):
                if b == b and g == g:  # skip NaN
                    rel = relative_change(b, g, p.floor)
                    infl[p.name] = max(infl.get(p.name, 0.0), rel)
        res[name] = infl
    return res


def given_numeric(target_name: str) -> tuple[str, list[str]]:
    dut = build(TARGET_BY_NAME[target_name])
    view, _ = inspect_device(dut)
    assert view is not None
    names = sorted(
        n
        for n in view.given
        if n in view.values
        and view.values[n] != 0.0
        and not n.startswith(("given_", "osdi_", "instance_"))
        and n not in ("level", "type", "version", "subversion", "revision", "tnom", "m", "$mfactor")
    )
    return view.ruleset, names


def run(target_name: str, workers: int = 8) -> dict[str, object]:
    model, names = given_numeric(target_name)
    chunks = [names[i::workers] for i in range(workers)]
    t0 = time.time()
    merged: dict[str, dict[str, float]] = {}
    with ProcessPoolExecutor(workers) as ex:
        for part in ex.map(_sweep, [(target_name, c) for c in chunks if c]):
            merged.update(part)
    ref = referenced(model)
    influential = {
        n: {p: round(v, 4) for p, v in d.items() if v > THRESHOLD} for n, d in merged.items()
    }
    influential = {n: d for n, d in influential.items() if d}
    unref = {n: d for n, d in influential.items() if n not in ref}
    return {
        "target": target_name,
        "model": model,
        "parameters_tested": len(names),
        "influential": len(influential),
        "unreferenced_influential": unref,
        "seconds": round(time.time() - t0),
    }


def main(argv: list[str]) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pick = [TARGET_BY_NAME[a] for a in argv] if argv else list(TARGETS)
    for t in pick:
        res = run(t.name)
        (OUT / f"{t.name}.json").write_text(
            json.dumps(res, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        print(
            f"{t.name}: {res['parameters_tested']} parameters, {res['influential']} influential, "
            f"{len(res['unreferenced_influential'])} not referenced by a rule ({res['seconds']} s)",  # type: ignore[arg-type]
            flush=True,
        )


if __name__ == "__main__":
    main(sys.argv[1:])
