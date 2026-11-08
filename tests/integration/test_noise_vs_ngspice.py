# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-REF-NOISE: noise correlation matrix, NFmin/Rn/Sopt and current noise against ngspice.

Golden data (``tools.refsim.ngspice_bench``, ``tests/golden/bench``) contains, for every noise case,
the Y and noise-correlation matrices of ngspice's ``sp`` analysis with noise, its NF/NFmin/Rn/Sopt
(source temperature = circuit temperature, 300.15 K, not the IEEE 290 K), and the short-circuit
current noise from a ``.noise`` analysis (which includes flicker noise of the built-in models; the
``sp`` noise of built-in models does not, so it is compared without flicker sources).

Gates (VERIFICATION section 4): same model code (PSP through the same OSDI) 1 %, 0.02 dB; different
model code 10 % (flicker 15 %), 0.5 dB. Known deviations: DISC-010 (ngspice has no TNOIMOD=1),
DISC-011 (BJT flicker base current), DISC-012 (built-in VBIC noise of ``rbp``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass

import numpy as np
import pytest

from pdkinspector.core.analysis.noise import noise_parameters, port_noise_currents
from pdkinspector.core.analysis.op import solve_op
from tools.refsim.bench_cases import CASE_BY_NAME, PDK_DIR
from tools.refsim.ngspice_bench import deck, instantiate

from ..conftest import GOLDEN

GOLD = GOLDEN / "bench"
META = json.loads((GOLD / "meta.json").read_text(encoding="utf-8"))
NOISE_BENCHES = {"mos.noise", "mos.nf", "bjt.noise", "bjt.nf", "res.noise", "cap.noise"}
NAMES = sorted(n for n in META["cases"] if CASE_BY_NAME[n].bench in NOISE_BENCHES)
needs_pdk = pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present")


@dataclass(frozen=True)
class Gate:
    cy: float | None = None  # |dC_ij| / largest diagonal entry of the reference
    ratio: float | None = None  # |S_sense / S_.noise - 1| where flicker dominates or everywhere
    ratio_all: bool = False  # ratio gate over all frequencies (else: flicker-dominated only)
    flicker_frac: float = 0.8  # flicker-dominated: flicker share of the total above this
    nfmin_db: float | None = None
    rn: float | None = None
    nf50_db: float | None = None
    sopt: float | None = None
    fmax: float = 1e12  # frequencies above are not compared (excess phase etc.)
    fmin: float = 0.0  # frequencies below are not compared


SAME = Gate(cy=5e-3, ratio=2e-2, ratio_all=True, nfmin_db=0.01, rn=5e-3, nf50_db=0.02, sopt=1e-3)
PASSIVE = Gate(cy=1e-5)
# excess phase (DISC-008) grows the deviation above ~1 GHz (this small device is useless there)
BJT_NF = Gate(cy=2e-2, nfmin_db=0.1, rn=0.05, nf50_db=0.1, sopt=5e-3, fmax=2e9)
BJT_NOISE = Gate(cy=2e-2, ratio=0.15, flicker_frac=0.8, fmax=2e9)  # flicker 12 %: DISC-011
GATES: dict[str, Gate] = {
    "ihp_nmos_nf": SAME,
    "ihp_nmos_noise": SAME,
    "sky_res_noise": PASSIVE,
    "ihp_rsil_noise": PASSIVE,
    # behavioural resistors are noiseless B sources in ngspice (DISC-016): sky130's high-poly
    # resistor has no noise at all, gf180's poly body none (only the terminal resistors)
    "sky_res_high_po_noise": PASSIVE,
    "gf_ppolyf_u_noise": PASSIVE,
    "sky_npn_nf": BJT_NF,
    "sky_npn_noise": BJT_NOISE,
    # BSIM4 4.8.3 vs ngspice 4.5/4.6 (tnoimod = 0): different code
    "gf_nfet_nf": Gate(cy=5e-2, ratio=0.08, ratio_all=True, nfmin_db=0.1, rn=0.05, nf50_db=0.1,
                       sopt=1e-2),
    # sky130 sets tnoimod = 1, which ngspice does not support (DISC-010): only the flicker region
    "sky_nfet_noise": Gate(ratio=3e-2, flicker_frac=0.999),
    "sky_nfet_nf": Gate(),
    "sky_pfet_nf": Gate(),
    # built-in VBIC vs OSDI (DISC-009, DISC-012)
    "ihp_npn_nf": Gate(cy=0.3, nfmin_db=0.2, rn=0.35, nf50_db=1.3, sopt=3e-2, fmax=1e10),
    "ihp_npn_nf_isothermal": Gate(cy=0.3, nfmin_db=0.2, rn=0.35, nf50_db=1.3, sopt=3e-2, fmax=1e10),
    # OSDI HICUM/L2 v2.4.0 vs ngspice's built-in HICUM/L2 v2.4.0 (demo card): white collector
    # and thermal noise agree; ngspice's base-emitter noise sources (ibei, ibep, flicker) and
    # avalanche noise reach the output with a different gain (DISC-014), so flicker is not compared
    "hic_npn_nf": Gate(cy=3e-2, nfmin_db=0.05, rn=5e-3, nf50_db=0.03, sopt=2e-2),
    "hic_npn_noise": Gate(cy=1e-2, ratio=5e-3, ratio_all=True, fmin=1e5, fmax=1e9),
}  # fmt: skip


def params(name: str):  # type: ignore[no-untyped-def]
    marks = [needs_pdk] if CASE_BY_NAME[name].needs_pdk else []
    return pytest.param(name, marks=marks, id=name)


CASES = [params(n) for n in NAMES]


def ours(name: str):  # type: ignore[no-untyped-def]
    case = CASE_BY_NAME[name]
    dut, pl = instantiate(case)
    run = pl.ac[0]
    ckt, src = dut.circuit(run.bias)
    system = ckt.compile()
    op = solve_op(system)
    f = np.array(run.freqs)
    ports = [src[r] for r in run.ports]
    # ngspice's sp noise of built-in models has no flicker noise; OSDI models are complete
    sp = port_noise_currents(system, op.x, f, ports, exclude=() if case.osdi else ("flicker",))
    full = port_noise_currents(system, op.x, f, ports)
    return case, dut, run, f, sp, full


@pytest.mark.golden
@pytest.mark.parametrize("name", CASES)
def test_noise_deck_is_unchanged(name: str) -> None:
    case = CASE_BY_NAME[name]
    dut, pl = instantiate(case)
    assert deck(case, dut, pl) == (GOLD / f"{name}.cir").read_text(encoding="utf-8")


@pytest.mark.golden
@pytest.mark.parametrize("name", CASES)
def test_noise_matches_ngspice(name: str) -> None:
    gate = GATES[name]
    _, dut, run, f, sp, full = ours(name)
    ref = np.load(GOLD / f"{name}.npz")
    keep = (f >= gate.fmin) & (f <= gate.fmax)
    n = len(run.ports)
    worst: dict[str, float] = {}
    if gate.cy is not None:
        ref_cy = np.stack(
            [np.stack([ref[f"noise|Cy_{i + 1}_{j + 1}"] for j in range(n)], -1) for i in range(n)],
            -2,
        )
        big = np.abs(np.diagonal(ref_cy, axis1=1, axis2=2)).max(axis=1)  # [f]
        if not big.any():  # a noiseless device: ours must be noiseless too
            assert not np.abs(sp.CY).any(), "ngspice finds no noise, the engine does"
            big = np.ones_like(big)
        dev = np.abs(sp.CY - ref_cy).max(axis=(1, 2)) / big
        worst["cy"] = float(dev[keep].max())
        assert worst["cy"] <= gate.cy, f"Cy deviates by {worst['cy']:.2e} (gate {gate.cy})"
    if gate.ratio is not None:
        k = run.ports.index(run.sense)
        s_ours = full.CY[:, k, k].real
        s_ref = ref["noise|onoise"] ** 2 / 1e6  # V^2/Hz across 1 kohm -> A^2/Hz
        sel = keep.copy()
        if not gate.ratio_all:
            flick = np.zeros(len(f))
            for i, s in enumerate(full.sources):
                if s.kind == "flicker":
                    flick += full.contributions[:, i, k]
            sel &= flick > gate.flicker_frac * s_ours
            assert sel.any(), "no flicker-dominated frequencies to compare"
        dev = np.abs(s_ours[sel] / s_ref[sel] - 1.0)
        worst["ratio"] = float(dev.max())
        assert worst["ratio"] <= gate.ratio, f".noise ratio off by {worst['ratio']:.2e}"
    if n == 2 and gate.nfmin_db is not None:
        par = noise_parameters(sp.Y, sp.CY, f, dut.temperature + 273.15)
        checks = {
            "nfmin_db": np.abs(par.nfmin_db - ref["noise|NFmin"].real),
            "rn": np.abs(par.Rn - ref["noise|Rn"].real) / ref["noise|Rn"].real,
            "nf50_db": np.abs(par.nf_db(1 / 50.0) - ref["noise|NF"].real),
            "sopt": np.abs(par.gamma_opt(50.0) - ref["noise|SOpt"]),
        }
        for key, dev in checks.items():
            lim = getattr(gate, key)
            if lim is None:
                continue
            worst[key] = float(dev[keep].max())
            assert worst[key] <= lim, f"{key} deviates by {worst[key]:.3e} (gate {lim})"
    print(f"{name}: {worst}")


@pytest.mark.golden
def test_noise_golden_set_covers_the_device_classes() -> None:
    benches = {CASE_BY_NAME[n].bench for n in NAMES}
    assert benches >= NOISE_BENCHES - {"cap.noise"}
    assert set(NAMES) == set(GATES)
