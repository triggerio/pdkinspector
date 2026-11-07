# Phase 7 gate — linearity (Taylor, harmonic balance)

Date: 2026-11-07. `uv run pytest`: 544 passed, 3 skipped; ruff and mypy clean.

| Requirement | Evidence |
|---|---|
| VER-UNIT-NL-01 | `tests/unit/test_hb.py`: polynomial conductance, DC/1st/2nd/3rd harmonic to 1e-8 |
| VER-UNIT-NL-02 | two tones: IM3 ¾a3A³, fundamental a1A+9/4a3A³, IM2 a2A² to 1e-8 |
| VER-UNIT-NL-03 | exponential diode: harmonics 1…7 vs. modified Bessel functions, 1e-6 (K = 24) |
| VER-UNIT-NL-04 | nonlinear capacitor: jnω·Q_n to 1e-8 |
| VER-UNIT-NL-05 | Taylor a1…a3 exact (poly) / 1e-6, 1e-4 (diode) |
| VER-UNIT-NL-06 | `test_metrics.py`: IIP3 = √(4a1/3a3) to 1e-9, P1dB |
| VER-SELF-10, -11, -13, -14 | run with every `*.hb`/`*.im3` bench, pass on sky130 nfet, generic BJT |
| VER-SELF-12 | sky130 nfet: Taylor VIP3 vs. HB-extrapolated IIP3 at 100 kHz within 0.2 dB |

Open: **VER-REF-HB** (VACASK `hb`, Xyce `.HB`) has not been run; the HB engine is verified
against closed forms and against Taylor/AC only. The BJT single-tone bench takes ~40 s
(Python evaluation loop), no OSDI batching yet. HB sweeps that stop converging at high drive are
truncated with a note instead of failing the bench. No GUI-specific linearity views yet (benches
appear as ordinary tabs; slope-check flags are in the scalar table).

## Addendum 2026-11-08: real PDK devices and speed

A run of the linearity benches on PDK devices (sky130 npn, IHP npn13g2) after the gate showed
what the fixture devices had hidden: the single-tone BJT bench took 163 s and truncated at
-37.5 dBm, the two-tone bench ran for 372 s and then failed (`no convergence … scale 0.0039`),
and the first run at -30 dBm needed 545 s. Cause: Newton started from zero phasors, so every
drive level needed a long chain of bisections. Fix (`HarmonicBalance.linear_guess`, predictor in
`solve`): start from the small-signal response `-(G + jwC)^-1 B` at the driven tones, and scale
the previous solution with the amplitude ratio for follow-up levels. Now sky130 npn: `bjt.hb`
1.1 s, `bjt.im3` 2.6 s; IHP npn13g2: 0.9 s and 2.9 s; all self-checks pass
(`test_linear_start_and_amplitude_predictor_need_few_iterations`). The "~40 s" statement above
is obsolete. NFR-03 (25-point two-tone sweep < 10 s) still has to be measured (VER-PKG-02).

## VER-REF-HB closed (2026-11-08): engine vs. VACASK `hb`

`tools/refsim/hb_cases.py` writes the linearity rigs (bias choke, source resistance, blocking
capacitor, output short) as VACASK netlists (`vsource type="sine"`, `analysis hb`, two tones as a
series chain of sources, `to_vacask(sines=…)`) and stores the phasors of every circuit node and
branch current in `tests/golden/hb` (netlists included). Cases: sky130 nfet fixture (BSIM4) one and
two tone, sky130 npn (SPICE BJT) one and two tone, IHP npn13g2 (VBIC 5T, `selft = 0`) one tone;
3 drive levels (2 for the two-tone cases) from -50 to -20 dBm; box (7/8 harmonics) and diamond
(order 5) truncation. `tests/integration/test_hb_vs_vacask.py` solves the same rigs with the
engine and compares every line up to order `max - 2` (relative to `max(|ref|, floor)`, floor =
1e-6 V / 1e-8 A and -60 dBc of the largest line of the kind):

| line | worst observed | tolerance |
|---|---|---|
| DC | 1.6e-6 | 1e-5 |
| fundamentals | 3.3e-4 | 1e-3 |
| orders 2 … max-2 | 6e-3 (npn two-tone, -38 dBm, order 3) | 1e-2 |

The two highest orders of a truncation differ by aliasing (VACASK picks the best 2n-1 points of
an oversampled pool, the engine uses a regular tone-phase grid) and are not compared. Notes:
VACASK does not converge with the DC/AC reference tolerances (1e-10/1e-12/1e-14): the HB residual
has a rounding floor of ~3e-12 A from the 1 µF blocking capacitor at GHz, so the HB references use
`reltol 1e-7, vntol 1e-8, abstol 1e-10`. Xyce `.HB` (built-in models) is not part of this
reference; the gate item is closed with VACASK (same OSDI models) only.
