# Phase 6 gate — noise

Date: 2026-11-07. `uv run pytest`: 534 passed, 3 skipped; ruff and mypy clean.

| Requirement | Evidence |
|---|---|
| VER-UNIT-NOISE-01 | `tests/unit/test_noise.py`: resistor S_v = 4kTR at −40/27/125 °C, 1e-9 |
| VER-UNIT-NOISE-02 | RC low-pass: integrated noise = kT/C for R = 100 Ω and 100 kΩ, 2e-3 |
| VER-UNIT-NOISE-03 | OSDI diode: S_i ≈ 2qI (series-resistance thermal noise included) |
| VER-UNIT-NOISE-04 | matched 6 dB attenuator at T0: F = L to 1e-6 |
| VER-UNIT-NOISE-05 | closed-form two-ports: series R before an ideal transconductor (Rn = R·T/T0, Fmin = 1, Yopt = 0) and a correlated R/R network against F from the definition, 1e-9 |
| VER-SELF-07 | Twiss/Bosma in the unit tests and at runtime for sky130 poly resistor (0), IHP rsil (1e-6), IHP RF-MIM cap (5e-11) |
| VER-SELF-08 | runs with every NF bench; passes on all test devices |
| VER-SELF-09 | thermal noise scales with T (NOISE-01), passive NF at T0 equals its loss (NOISE-04) |
| VER-OSDI-04 (noise) | per-source PSDs vs. VACASK, phase 1 (`test_osdi_vacask`) |
| VER-REF-NOISE | `tests/integration/test_noise_vs_ngspice.py`, 12 cases (see below) |

## VER-REF-NOISE results (ours vs. ngspice)

| Case | Model code | Worst deviation |
|---|---|---|
| IHP PSP nmos, `mos.nf`, `mos.noise` | same (OSDI) | Cy 1.9e-3 of the largest entry, `.noise` 1.1 %, NFmin 0.0007 dB, Rn 1e-3, NF(50 Ω) 0.004 dB, Sopt 2e-5 |
| sky130 poly R, IHP rsil | built-in resistor | Cy 3e-7 / 2e-15 |
| gf180mcu nfet (`tnoimod = 0`) | BSIM4 4.8.3 vs 4.5/4.6 | Cy 8e-4, NFmin 1e-7 dB, Rn 0.3 %, NF 0.008 dB, `.noise` 5 % (flicker, 1e11 Hz) |
| sky130 npn | bjt.va vs. built-in | white noise 2e-4 (Cy 0.7 % up to 2 GHz, NFmin 0.04 dB); flicker −12 % (DISC-011) |
| IHP npn13g2 (VBIC), also isothermal | OSDI vs. built-in | Cy 24 %, NFmin 0.07 dB, Rn 29 % (DISC-012, rbp) |
| sky130 nfet/pfet (`tnoimod = 1`) | — | flicker region 0.9 %; thermal noise not comparable (DISC-010) |

Discrepancies: DISC-010 (no TNOIMOD=1 in ngspice), DISC-011 (BJT flicker), DISC-012 (built-in VBIC
`rbp` noise), DISC-013 (ngspice conventions: `.noise` of resistors, flicker in `sp`, T0 = circuit
temperature).

Open: the GUI shows noise benches as ordinary tabs (log-log ASD, contributions); visual review on a
real display and the noise-contribution table in the details dock are not done.
