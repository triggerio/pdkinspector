# Phase 0/1 gate report — OSDI feasibility (2026-11-07)

**Result: GO.** All VER-OSDI checks pass for PSP103 (QS, NQS) and VBIC (3T, 4T with
self-heating) at 50 random bias points each, and for BSIM4 (n, p), the SPICE diode and BJT,
R3_CMC and the analytic test devices.

Environment: Windows 11, Python 3.12.15; models compiled by OpenVAF-Reloaded
`osdi_0.5_20260820-26-gdd05b5e` (IIC-OSIC-TOOLS 2026.10) for Windows and Linux from the same
sources; reference VACASK fb8cc20, ngspice-47.

Numbers are *worst error divided by the gate tolerance* (VERIFICATION.md §4, same model code);
below 1 passes. Reproduce with `uv run pytest -s tests/integration tests/unit/test_osdi_loader.py`.

| Case | DC currents | Y(jω) | op-vars | noise PSD | Jacobian vs. FD¹ |
|------|-------------|-------|---------|-----------|------------------|
| psp103_n | 9e-12 | 4e-13 | 7e-7 | 5e-14 | 8e-6 |
| psp103_p | 1e-11 | 0 | – | 4e-14 | 8e-5 |
| psp103_nqs_n | 6e-13 | 6e-13² | – | 7e-14² | 4e-9 |
| vbic_3t | 4e-5 | 0.23 | – | 5e-10 | 9e-10 |
| vbic_4t_sh (self-heating) | 0.44³ | 0.23 | – | 2e-3 | 2e-9 |
| bsim4v8_n | 0.80⁴ | 4e-13 | 1e-8 | 0 | 6e-9 |
| bsim4v8_p | 0.29⁴ | 5e-13 | – | 0 | 3e-9 |
| diode (SPICE) | 0.06 | 2e-9 | 2e-6 | 9e-14 | 3e-12 |
| bjt (SPICE GP) | 1e-3 | 2e-5 | – | 1e-9 | 2e-9 |
| r3_cmc | 0 | 0 | – | 0 | 3e-13 |
| test devices (poly, exp diode, noisy R) | ≤ 0.74⁴ | 0 | – | 0 | ≤ 5e-9 |

¹ Row-relative error / 1e-4. ² VACASK method reproduced, see DISC-002. ³ With the DISC-001
floor. ⁴ Currents of a few fA where the 1e-14 A absolute floor dominates; the reference
simulator itself converges to abstol = 1e-14 A.

Method C (different model code): the OSDI diode vs. ngspice-47's built-in diode, 386 DC points
from −3 V to 0.85 V and 7 AC points: worst relative difference 8e-5 (gate 2 %).

Findings worth knowing: DISC-001 (double-precision current floor), DISC-002 (VACASK AC/noise
for `idt()` models), DISC-003 (PSP noise-correlation residual term), see
[discrepancies.md](discrepancies.md).
