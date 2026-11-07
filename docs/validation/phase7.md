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
