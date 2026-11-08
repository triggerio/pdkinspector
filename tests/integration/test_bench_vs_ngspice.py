# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-REF-DC / VER-REF-AC: bench results against ngspice (golden data in tests/golden/bench).

Golden data: ``uv run python -m tools.refsim.ngspice_bench``. The deck of every case is regenerated
and compared with the committed one, so the reference set-up cannot drift from the engine's. The
sky130 cases use the committed fixture and run everywhere; the others need ``.pdk/``.

Tolerances (VERIFICATION §4): *same model code* (PSP through the same OSDI, models distilled from
ngspice's own code): DC |dI| <= 1e-4 |I| + 1e-14 A, Y 1e-3 of the largest entry. *Different model
code* (BSIM4 4.8.3 vs. ngspice's 4.5, OSDI VBIC vs. built-in): 2 % gate.
"""

from __future__ import annotations

import json

import numpy as np
import pytest

from pdkinspector.core.testbench import get_bench
from tools.refsim.bench_cases import CASE_BY_NAME, PDK_DIR, RefCase, plan
from tools.refsim.ngspice_bench import deck, instantiate

from ..conftest import GOLDEN

GOLD = GOLDEN / "bench"
META = json.loads((GOLD / "meta.json").read_text(encoding="utf-8"))
NOISE = {"mos.noise", "mos.nf", "bjt.noise", "bjt.nf", "res.noise", "cap.noise"}  # see test_noise_*
NAMES = sorted(n for n in META["cases"] if CASE_BY_NAME[n].bench not in NOISE)
needs_pdk = pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present")

SAME = {"dc_rel": 1e-4, "dc_abs": 1e-14, "y_rel": 1e-3}
DIFFERENT = {"dc_rel": 2e-2, "dc_abs": 1e-11, "y_rel": 2e-2}


EXCESS_PHASE = {**DIFFERENT, "y_rel": 8e-2}  # DISC-008: ptf excess phase, ngspice vs OSDI


VBIC_COLD = {**DIFFERENT, "dc_rel": 3e-2}  # DISC-009: -40 degC, high injection, 2.3 %
# HICUM/L2 v2.4.0 through OSDI vs ngspice's built-in v2.4.0 (same equations, translated code):
# DISC-014: different Gmin branches give up to 1e-12 A at pA base currents
HICUM = {"dc_rel": 1e-4, "dc_abs": 2e-12, "y_rel": 1e-3}


def tier(case: RefCase) -> dict[str, float]:
    n = case.name
    if n == "sky_npn_mag":
        return EXCESS_PHASE
    if n == "ihp_npn_beta_m40c":
        return VBIC_COLD
    if n.startswith("hic_"):
        return HICUM
    if n.startswith(("ihp_nmos", "ihp_pmos", "sky_npn", "sky_res", "ihp_rsil", "ihp_rfcmim")):
        return SAME
    if n in BEHAVIORAL_PASSIVES:
        return SAME  # the same expressions, evaluated by both
    return DIFFERENT  # BSIM4 4.8.3 vs 4.5 (sky130, gf180mcu) and OSDI VBIC vs the built-in VBIC


BEHAVIORAL_PASSIVES = {"sky_cap_var_c", "gf_ppolyf_u_r", "gf_cap_nmos_c", "ihp_svaricap_c"}

# Y comparison starts here (Hz): the HBT with self-heating differs below its thermal pole, DISC-009
Y_FROM = {"ihp_npn_mag": 3e8}


def params(name: str):  # type: ignore[no-untyped-def]
    case = CASE_BY_NAME[name]
    marks = [needs_pdk] if case.needs_pdk else []
    return pytest.param(name, marks=marks, id=name)


CASES = [params(n) for n in NAMES]


def compare_dc(got: np.ndarray, ref: np.ndarray, tol: dict[str, float], what: str) -> float:
    err = np.abs(got - ref)
    limit = tol["dc_rel"] * np.abs(ref) + tol["dc_abs"]
    bad = err > limit
    assert not bad.any(), (
        f"{what}: {bad.sum()} of {len(ref)} points outside the gate, worst "
        f"{(err / np.maximum(np.abs(ref), 1e-30)).max():.2e} relative"
    )
    return float((err / np.maximum(np.abs(ref), 1e-30)).max())


def compare_y(
    got: np.ndarray,
    ref: np.ndarray,
    tol: dict[str, float],
    what: str,
    keep: np.ndarray | None = None,
) -> float:
    if keep is not None:
        got, ref = got[keep], ref[keep]
    big = np.abs(ref).max(axis=(1, 2), keepdims=True)  # largest entry per frequency
    rel = np.abs(got - ref) / big
    assert rel.max() <= tol["y_rel"], f"{what}: worst {rel.max():.2e} of the largest entry"
    return float(rel.max())


def run_case(name: str):  # type: ignore[no-untyped-def]
    case = CASE_BY_NAME[name]
    dut, pl = instantiate(case)
    result = get_bench(case.bench).run(dut, case.settings)
    ref = np.load(GOLD / f"{name}.npz")
    return case, dut, pl, result, ref


@pytest.mark.golden
@pytest.mark.parametrize("name", [n for n in NAMES if not CASE_BY_NAME[n].needs_pdk])
def test_fixture_cases_are_listed_in_meta(name: str) -> None:
    assert META["cases"][name]["bench"] == CASE_BY_NAME[name].bench
    assert META["simulator"].startswith("ngspice")


@pytest.mark.golden
@pytest.mark.parametrize("name", CASES)
def test_reference_deck_is_unchanged(name: str) -> None:
    case = CASE_BY_NAME[name]
    dut, pl = instantiate(case)
    assert deck(case, dut, pl) == (GOLD / f"{name}.cir").read_text(encoding="utf-8")


@pytest.mark.golden
@pytest.mark.parametrize("name", CASES)
def test_bench_matches_ngspice(name: str) -> None:
    case, _, pl, result, ref = run_case(name)
    tol = tier(case)
    worst = 0.0
    b = case.bench
    if b in ("mos.id_vgs", "mos.id_vds"):
        for sw in pl.sweeps:
            label = f"Id, {sw.key[:3].capitalize()} = {sw.key[4:]} V"
            curve = result.curve(label)
            ref_id = pl.pol * ref[f"{sw.key}|i_d"]
            worst = max(worst, compare_dc(curve.y, ref_id, tol, f"{name} {label}"))
            assert np.allclose(curve.x, pl.pol * np.asarray(sw.values))
    elif b == "bjt.beta":
        for role in ("c", "b"):
            curve = result.curve(f"I{role}")
            worst = max(
                worst, compare_dc(curve.y, pl.pol * ref[f"beta|i_{role}"], tol, f"{name} I{role}")
            )
    elif b in ("mos.mag", "bjt.mag"):
        y = np.stack(
            [
                np.stack(
                    [
                        result.curve(f"Re Y{i}{j}").y + 1j * result.curve(f"Im Y{i}{j}").y
                        for j in (1, 2)
                    ],
                    axis=-1,
                )
                for i in (1, 2)
            ],
            axis=-2,
        )
        keep = ref["y|freq"] >= Y_FROM.get(name, 0.0)
        worst = compare_y(y, ref["y|y"], tol, name, keep)
    elif b == "res.z_vs_f":
        z = result.curve("Re Z").y + 1j * result.curve("Im Z").y
        y_ref = ref["y|y"][:, 0, 0]
        worst = compare_y((1 / z)[:, None, None], y_ref[:, None, None], tol, name)
    elif b == "cap.q_vs_f":
        w = 2 * np.pi * ref["y|freq"]
        worst = compare_y(
            result.curve("C_eff").y[:, None, None] * w[:, None, None] * 1j,
            (1j * ref["y|y"][:, 0, 0].imag)[:, None, None],
            tol,
            name,
        )
    elif b == "res.r_vs_v":
        sw = pl.sweeps[0]
        worst = compare_dc(result.curve("I").y, ref["r|i_p"], tol, f"{name} I")
        assert np.allclose(result.curve("I").x, sw.values)
    elif b == "cap.c_vs_v":
        f = pl.ac[0].freqs[0]
        c_ref = np.array([ref[f"{r.key}|y"][0, 0, 0].imag for r in pl.ac]) / (2 * np.pi * f)
        c = result.curve("C").y
        worst = compare_y(c[:, None, None], c_ref[:, None, None], tol, name)
    else:  # pragma: no cover
        raise AssertionError(b)
    print(f"{name}: worst deviation {worst:.2e}")


@pytest.mark.golden
def test_golden_set_covers_dc_ac_and_all_pdks() -> None:
    benches = {c.bench for c in CASE_BY_NAME.values()}
    assert {
        "mos.id_vgs",
        "mos.id_vds",
        "bjt.beta",
        "mos.mag",
        "bjt.mag",
        "res.z_vs_f",
        "cap.q_vs_f",
    } <= benches
    assert {c.entry.split("/")[0] for c in CASE_BY_NAME.values() if c.entry} >= {
        "sky130A", "gf180mcuD", "ihp-sg13g2",
    }  # fmt: skip
    temps = {c.temperature for c in CASE_BY_NAME.values()}
    assert {-40.0, 27.0, 125.0} <= temps
    assert set(NAMES) == {n for n, c in CASE_BY_NAME.items() if c.bench not in NOISE}
    _ = plan
