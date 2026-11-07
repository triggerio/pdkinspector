# Phase 2 gate report — circuit engine: OP, DC, AC, two-ports (2026-11-07)

**Result: PASS.** VER-UNIT-LIN-*, VER-UNIT-2P-* and VER-REF-DC/AC for hand-written PSP103,
VBIC and BSIM4 circuits against VACASK all pass. `uv run pytest`: 136 passed, 1 skipped
(device without noise sources, as before); ruff, ruff format and mypy clean.

Reproduce with `uv run pytest -s tests/unit tests/integration/test_circuits_vacask.py`.

## Unit tests against closed forms

| ID | Test | Result |
|----|------|--------|
| VER-UNIT-LIN-01 | resistive divider, current-source network, VCVS/VCCS | pass |
| VER-UNIT-LIN-02 | RC low-pass, series RLC (f0, Q), parallel RLC | pass |
| VER-UNIT-LIN-03 | OSDI diode + R vs. Lambert-W, 5 bias points (−2 … 5 V) | pass |
| VER-UNIT-2P-01 | series Z, shunt Y, π- and T-networks | pass |
| VER-UNIT-2P-02 | Y↔Z↔S↔H↔ABCD round trips on random matrices | pass |
| VER-UNIT-2P-03 | ideal unilateral transistor: fT, U, MAG; Rollett K | pass |
| – | resistor temperature coefficients; DC sweep = pointwise solves | pass |
| – | instance temperature offset: DTA = +20 K at 27 °C equals ambient 47 °C (rel 1e-12) | pass |

## Reference comparison against VACASK (same OSDI binaries)

Seven circuits, each a DC sweep plus a two-port Y(jω) at a bias point. Numbers are *worst error
divided by the gate tolerance*; below 1 passes.

| Circuit | DC node voltages | DC source currents | Y(jω) |
|---------|------------------|--------------------|-------|
| bsim4_inverter (27 °C / 125 °C) | 5e-4 / 6e-4 | 4e-8 / 4e-8 | 2e-12 / 2e-7 |
| psp_cs (27 °C / 125 °C) | 5e-7 / 5e-7 | 1e-5 / 6e-6 | 6e-12 / 2e-11 |
| vbic_ce (27 °C / −40 °C) | 3e-7 / 2e-8 | 3e-5 / 4e-5 | 2e-7 / 2e-7 |
| rlc_ladder | 3e-12 | 1e-11 | 1e-12 |

The golden data are committed in `tests/golden/circuits/`; the reference netlists are checked
to be unchanged (`test_netlist_unchanged`). Regenerate in the container with
`uv run python -m tools.refsim.circuits`.

## Nonlinear-engine behaviour

- **OSDI limiting.** The distilled SPICE BJT (which uses `$limit`/pnjlim) converges to the same
  operating point with limiting on and off, at five base voltages 0.6 … 2.0 V (difference
  ≤ 3e-16). See implementation note 9 for the bug this found.
- **Homotopy.** Forcing the fallbacks (`vmax_step` 0.05) reaches the same point as the plain
  solve (1e-9 relative).
- **Performance (NFR-03).** 200-point DC sweep of a PSP103 common-source stage: 69 ms
  (gate 0.5 s).

## Open items carried forward

- Two-port extraction is verified against VACASK at DC-biased points only; noise
  (Phase 6) and harmonic balance (Phase 7) reuse the same `System.eval` and need no engine
  change.
- No new discrepancies in this phase (`discrepancies.md` unchanged).
