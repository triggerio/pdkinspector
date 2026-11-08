# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-REF-HB: harmonic balance of the linearity rigs, pdkInspector vs. VACASK ``hb``.

Golden data: ``tests/golden/hb`` (``python -m tools.refsim.hb_cases``). Same OSDI models and the
same circuit; the two solvers differ in the time-sampling scheme (VACASK: best 2n-1 of an
oversampled pool, ours: regular tone-phase grid), so lines near the edge of the truncation differ
by aliasing. Tolerances, relative to ``max(|reference|, floor)`` with a floor of 1e-6 V / 1e-8 A and
-60 dBc of the largest line of the same kind:

* DC 1e-5 (absolute-relative as above), fundamentals 1e-3, all lines up to order ``max - 2`` 1e-2;
  the two highest orders of the truncation are not compared.

The sky130 nfet case uses the committed fixture; the others need ``.pdk/``.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from tools.effects_matrix import TARGET_BY_NAME
from tools.refsim.bench_cases import PDK_DIR
from tools.refsim.hb_cases import CASE_BY_NAME, CASES, GOLDEN, HbCase, build_case, engine_solutions


def _param(case: HbCase):  # type: ignore[no-untyped-def]
    needs = TARGET_BY_NAME[case.target].needs_pdk
    marks = [pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present")]
    return pytest.param(case, id=case.name, marks=marks if needs else [])


def _kind(name: str) -> str:
    return "A" if name.startswith("i(") else "V"


@pytest.mark.parametrize("case", [_param(c) for c in CASES])
def test_engine_matches_vacask_hb(case: HbCase) -> None:
    _, rig = build_case(case)
    sols = engine_solutions(case, rig)
    gold = np.load(GOLDEN / f"{case.name}.npz")
    max_order = max(case.harmonics) if case.truncation == "diamond" else case.harmonics[0]
    compared = 0
    for k, sol in enumerate(sols):
        freq = gold[f"{k}|freq"]
        names = [n for n in rig.system.unknown_names if f"{k}|{n}" in gold.files]
        assert len(names) >= 8
        for fi, f in enumerate(freq):
            # lines are matched by |frequency|: our half plane lists (1, -1) at f1 - f2 < 0 and
            # VACASK the same line at f2 - f1 > 0, i.e. the conjugate phasor
            idx = [kk for kk in sol.indices if abs(abs(np.dot(kk, case.tones)) - f) < 1e-3]
            assert idx, f"engine has no line at {f} Hz"
            order = sum(abs(c) for c in idx[0])
            if order > max_order - 2 and fi > 0:
                continue  # edge of the truncation
            for kind in ("V", "A"):
                ns = [n for n in names if _kind(n) == kind]
                ref_max = max(abs(gold[f"{k}|{n}"][fi]) for n in ns)
                floor = max(1e-6 if kind == "V" else 1e-8, 1e-3 * ref_max)
                for n in ns:
                    ref = gold[f"{k}|{n}"][fi]
                    if fi == 0:
                        got, ref = sol.x0[rig.system.index(n)], ref.real
                    else:
                        got = sol.phasor(n, idx[0])
                        if np.dot(idx[0], case.tones) < 0:
                            got = np.conj(got)
                    err = abs(got - ref) / max(abs(ref), floor)
                    tol = 1e-5 if fi == 0 else (1e-3 if order == 1 else 1e-2)
                    assert err <= tol, (
                        f"{case.name} level {case.levels_dbm[k]} dBm {n} line {idx[0]}: "
                        f"{got} vs {ref} (error {err:.2e} > {tol:.0e})"
                    )
                    compared += 1
    assert compared > 200


def test_golden_metadata_records_the_references() -> None:
    meta = json.loads((GOLDEN / "meta.json").read_text(encoding="utf-8"))
    assert set(meta) == {c.name for c in CASES}
    for name, m in meta.items():
        assert "vacask" in m["tools"] and m["options"]["abstol"] > 0
        assert m["levels_dbm"] == list(CASE_BY_NAME[name].levels_dbm)


# --- the exported reference deck (FR-EXP-05, VER-EXP-02 for HB) ----------------------------------
EXPORT = [
    ("export_bjt_im3", "bjt.im3", "sky130_npn_05v5"),
    ("export_bjt_hb_vbic", "bjt.hb", "ihp_npn13g2"),
    ("export_bjt_hb_hicum", "bjt.hb", "hicum_demo_l2"),
    ("export_mos_hb", "mos.hb", "sky130_nfet_fixture"),
]


@pytest.mark.parametrize(
    ("name", "bench", "target"),
    [
        pytest.param(
            n,
            b,
            t,
            id=n,
            marks=[pytest.mark.skipif(not PDK_DIR.exists(), reason=".pdk/ not present")]
            if TARGET_BY_NAME[t].needs_pdk
            else [],
        )
        for n, b, t in EXPORT
    ],
)
def test_exported_vacask_deck_reproduces_the_engine(name: str, bench: str, target: str) -> None:
    """The deck written by ``reference_netlist(..., simulator='vacask')`` was run in VACASK
    (``tools.refsim.hb_cases``); the engine's HB solution of the same bench rig agrees."""
    from tools.refsim.hb_cases import EXPORT_CASES, export_dut, export_engine

    _, _, tgt, params = next(c for c in EXPORT_CASES if c[0] == name)
    assert tgt == target
    sol, rig, tones = export_engine(bench, export_dut(tgt, params))
    gold = np.load(GOLDEN / f"{name}.npz")
    freq = gold["freq"]
    max_order = max(sol.spec.harmonics)
    names = [n for n in rig.system.unknown_names if n in gold.files]
    assert len(names) >= 8
    compared = 0
    for fi, f in enumerate(freq):
        idx = [kk for kk in sol.indices if abs(abs(np.dot(kk, tones)) - f) < 1e-3]
        assert idx
        order = sum(abs(c) for c in idx[0])
        if fi > 0 and order > max_order - 2:
            continue
        for kind in ("V", "A"):
            ns = [n for n in names if _kind(n) == kind]
            ref_max = max(abs(gold[n][fi]) for n in ns)
            floor = max(1e-6 if kind == "V" else 1e-8, 1e-3 * ref_max)
            for n in ns:
                ref = gold[n][fi]
                if fi == 0:
                    got, ref = sol.x0[rig.system.index(n)], ref.real
                else:
                    got = sol.phasor(n, idx[0])
                    if np.dot(idx[0], tones) < 0:
                        got = np.conj(got)
                err = abs(got - ref) / max(abs(ref), floor)
                tol = 1e-5 if fi == 0 else (1e-3 if order == 1 else 1e-2)
                assert err <= tol, f"{name} {n} line {idx[0]}: {got} vs {ref} (error {err:.2e})"
                compared += 1
    assert compared > 40
