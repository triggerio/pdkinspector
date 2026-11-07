# Known discrepancies and limitations

Format: VERIFICATION.md §8. Newest last.

## DISC-001 — Current resolution limit of double precision

| | |
|---|---|
| Cases | `osdi_single/vbic_4t_sh` point 6 (substrate current), any model with zero-ohm parasitics |
| Observation | Substrate current −2.109e-12 A (pdkInspector) vs. −2.122e-12 A (VACASK): Δ = 1.2e-14 A, above the §4 absolute floor of 1e-14 A. |
| Root cause | VBIC with default `rs = 0` uses a 1000 S conductance between `s` and `si`. One ulp of V(si) ≈ 0.3 V is 5.6e-17 V, i.e. 5.6e-14 A through that conductance. Neither simulator can resolve the current better; VACASK's own residual stalls at exactly 1.2e-14 A at that node while its update is 1e-17 V. |
| Decision | Accepted. The absolute floor of current comparisons is raised to max over nodes of (ulp(V) × largest conductance at the node) (VERIFICATION.md §4 rule). Unchanged for all other cases. |

## DISC-002 — VACASK AC/noise reuse the DC Jacobian (idt-based models)

| | |
|---|---|
| Cases | `osdi_single/psp103_nqs_n` (AC and noise) |
| Observation | Gate capacitance at ω = 1 rad/s: 4.48 fF (pdkInspector) vs. 2.85 fF (VACASK); VACASK also shows a gate conductance of the same size as the susceptance. |
| Root cause | VACASK (`lib/coreac.cpp`, fb8cc20) copies the operating-point Jacobian into the real part of the AC matrix and loads only the reactive Jacobian from the AC evaluation. OpenVAF models disable `idt()` integration in DC evaluations, so for PSP-NQS the reused resistive Jacobian contains the DC equations `val − ic = 0` instead of the integrator equations. This adds an artificial pole at 1 rad/s. pdkInspector evaluates both Jacobians at the solution with integration enabled. Evidence: pdkInspector's PSP-NQS reduces to quasi-static PSP at low frequency (G identical, C within 1.4 % = spline-collocation error); VACASK deviates by 40–60 %. pdkInspector reproduces VACASK's numbers to 4e-5 when it uses the same mixed Jacobian. |
| Decision | Accepted; pdkInspector keeps the consistent linearization. The VACASK comparison for this case uses VACASK's method (checks identical model evaluation), physics is checked by `test_psp_nqs_low_frequency_limit`. Candidate for an upstream report to VACASK. |

## DISC-003 — PSP: residual omits the noise-correlation probe term

| | |
|---|---|
| Cases | `psp103`, `psp103_nqs`: Jacobian column `flow(NOII)` |
| Observation | ∂I(D)/∂I(NOII) = 0.099 in the Jacobian, 0 by finite differences of the residual. |
| Root cause | PSP models correlated gate/drain noise with `I(DI,SI) <+ migid·I(NOII)` where NOII carries only a noise source. The compiled residual drops the term (I(NOII) is zero at every DC point), the Jacobian keeps it for the noise analysis. |
| Decision | Accepted (no effect on DC/AC; noise agrees with VACASK to 1e-13). Column excluded from the VER-OSDI-02 finite-difference check. |
