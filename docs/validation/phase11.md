# Phase 11 gate report — HICUM, markers and history (2026-11-08)

Decision D-6 (SPEC §8.1). Plan: IMPLEMENTATION_PLAN Phase 11, notes 49–56. Verification items:
VERIFICATION §3.12.

## Result

Gate passed: 683 tests pass, 3 skipped (symbolic links not available on this machine; a VACASK
noise case of a noiseless device); `ruff check`, `ruff format --check` and `mypy` clean;
`pdkinspector selftest` passes.

## HICUM

| Item | Cases | Measured worst deviation | Gate |
|------|-------|--------------------------|------|
| VER-OSDI-01/04 (VACASK, same OSDI) | `hicum_l2` (5 terminals, thermal node at 0), `hicum_l2_sh` (internal thermal node, self-heating), `hicum_l0` | within the "same model code" tolerances (currents, Y at ω = 1, noise per source) | §4 |
| VER-HIC-01 DC (ngspice built-in HICUM/L2 v2.4.0) | `hic_npn_beta`, `_isothermal`, `_125c`, `_m40c`, `_wcs_nx4` | 4e-5 relative (constants); base current up to 1e-12 A apart at pA levels (DISC-014) | 1e-4 + 2e-12 A |
| VER-HIC-01 AC | `hic_npn_mag`, `hic_npn_mag_isothermal`, `hic_npn5t_mag` (1 MHz…1 THz) | 9.3e-5 of the largest Y entry | 1e-3 |
| VER-HIC-01 noise | `hic_npn_nf`, `hic_npn_noise` | Cy 2.2 %, NFmin 0.023 dB, Rn 0.1 %, NF(50 Ω) 0.013 dB; white output noise 0.22 % (100 kHz…1 GHz) | 3 %, 0.05 dB, 0.5 %, 0.03 dB, 0.5 % |
| VER-HIC-02 HB (VACASK hb) | `hicum_1tone`, `hicum_2tone`, `hicum_l0_1tone`, exported deck `export_bjt_hb_hicum` | within VER-REF-HB tolerances | VER-REF-HB |
| VER-EFF-01 | `hicum_demo_l2` (27 rules), `hicum_demo_l0` (21 rules) | all proofs pass | — |
| VER-EFF-02 | ±10 % sweep: 115 / 81 parameters | unreferenced influential parameters are core d.c. parameters, listed with a reason in `ignored_parameters.yaml` | — |
| VER-EFF-03 (automated) | `hicum_l2`, `hicum_l0` sources | every rule parameter is used in the Verilog-A | — |
| VER-HIC-03 | `tests/unit/test_hicum.py`, `tests/integration/test_hicum_demo.py` | pass | — |

Found and fixed on the way (plan §7): HICUM's electrical thermal node was damped like a voltage
(Newton stalled on cold starts with large temperature rises, note 51); the 5-terminal instance
without self-heating failed because the model collapses the thermal terminal to ground (note 52);
case-based effects targets ignored their own parameters, so the VBIC HB golden ran with self-heating
(note 53, regenerated); a pending debounced run could overwrite a comparison in the GUI (race,
also in the old code; now cancelled when a comparison starts).

Known deviations: DISC-014 (ngspice built-in HICUM: Gmin branches; noise of base-emitter
sources), DISC-015 (no stable self-heating operating point of the demo card above ~0.85 V).

## GUI

VER-GUI-05/06: marker logic (snapping, log-x interpolation, nearest curve, Δx/Δy/dB ratio,
survival across redraws and new results) and history (order, de-duplication, limit, overlay,
back/forward, comparison entries) are unit- and offscreen-GUI tested. Not done: a manual
walk-through on a real display (as for the earlier GUI phases).

## Not covered

- No real process card: VBIC-vs-HICUM comparison of the *same* transistor needs a HICUM card,
  which the open PDKs do not contain. The comparison path itself is tested (L2 vs. L0 demo).
- HICUM/L0 has no independent (ngspice) reference; it is verified against VACASK on the same OSDI.
