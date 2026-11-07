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

## DISC-004 — ngspice expression evaluator: quirks not reproduced

| | |
|---|---|
| Cases | VER-PARSE-02 (`tests/golden/parse/expr.json`, generator `tools/refsim/ngspice_expr_golden.py`) |
| Observation | pdkInspector matches ngspice-47 on all curated and random expressions of the subset below. Outside it ngspice behaves inconsistently, so those forms are excluded from the golden set. |
| Root cause / list | (1) Function calls with the wrong number of arguments are accepted by ngspice (`pow(2)` = 1, `sqrt(4,5)` = 2.236); pdkInspector reports an error. (2) A prefix operator directly after a binary operator is rejected (`5 - +7g`, `7g <> -asin(7)`, `10 && -sin(1)`, `-+1`, `!-1`) or mis-evaluated (`0.5 > -tan(0) ? 1k : 5` returns the negated then-branch) by ngspice, except after `+ - * **`; consecutive prefix operators misbehave (`- - -1` = 1). pdkInspector parses them as written. (3) Unparenthesised nested ternary in the middle position: ngspice `1?0?5:6:7` = 5, pdkInspector 6 (C semantics). (4) Statistical functions: ngspice draws random numbers when the spread is non-zero; pdkInspector returns the nominal value by design (FR-PARSE-04). With spread 0 both agree (`agauss(1,0.038,0)` = 1). (5) ngspice scales some suffixes with a one-ulp error (`1n` = 9.99999999999999855e-10, `1meg` = 1000000.0000000001); relative effect ≤ 2e-16, visible only after cancellation. (6) `mil` is read as milli, as in ngspice's expression evaluator (not 25.4 µm). |
| Decision | Accepted. The PDKs use none of the excluded forms (checked by the VER-PARSE-01 run, which reports every expression that fails to evaluate). |

## DISC-005 — Diagnostics that remain after parsing and elaborating all PDK libraries

| | |
|---|---|
| Cases | VER-PARSE-01: `tests/golden/parse/pdk_summary.json`, test `tests/integration/test_parse_pdks.py`; 175 library sections, 8750 device subcircuits, 43 820 elements in sky130A, gf180mcuD, ihp-sg13g2, ihp-sg13cmos5l |
| Observation | No unexplained diagnostic. What remains is of four kinds. |
| (a) Behavioural elements | 1803 warnings (`behavioral-element`): resistors and capacitors whose value is an expression of node voltages (`r='…abs(v(d,s))…'`, `q='…v(c0)-v(p2)…'`). Affected: sky130 `nfet_20v0*`/`pfet_20v0` (drift resistor), `cap_var*` (varactors), `res_high_po*`/`res_xhigh_po*`/`res_iso_pw` (voltage-dependent body), gf180 `nplus_u`/`pplus_u`… resistors with `v(1,2)` (voltage coefficients) and MOS capacitors, IHP `svaricap` and HV MOS wells. The element is flagged and skipped by the circuit builder; the rest of the device is built. Supporting them needs nonlinear behavioural elements in the MNA engine (backlog). |
| (b) PDK defects reproduced by ngspice | `unknown-subckt` (51 = one defect in 51 section loads): sky130 `special_pfet_pass` has an instance line without the subcircuit name (`xsky130_fd_pr__special_pfet_pass d g s b l = {l} …`); `bad-param-value` for IHP `Rparasitic`: `R=r*res_rpara`, a parameter that only the extraction tool defines. |
| (c) Geometry without model bin | `no-bin` (112 = 14 distinct, repeated per section): RF wrapper subcircuits (`rf_pfet_01v8_mvt_af02w1p68l0p15`, `rf_nfet_01v8_lvt_…`) instantiate a core device at a width for which the corner's bins do not exist. ngspice-47 fails identically ("could not find a valid modelname"), verified for `rf_pfet_01v8_mvt_af02w1p68l0p15` (tt) and for `pfet_01v8 w=3.36 µm` in the `mc` section. |
| (d) Section dependencies | gf180 `cap_mim`, `cap_mim_new`, `moscap` and smbb000149 `statistical` only work together with a corner section (`typical`, `mimcap_typical`, `statistical`); the survey loads them as the PDK documentation prescribes (`DEPENDS` in `tools/parse_pdks.py`). |
| Decision | Accepted. `test_parse_pdks.py` fails on any other diagnostic. |

## DISC-006 — `bsim4v8` (BSIM 4.8.3) vs. ngspice's built-in BSIM4 v4.5 (risk R-3)

| | |
|---|---|
| Cases | all sky130 and gf180mcu MOS cases of `tests/golden/parse/roundtrip.json` |
| Observation | DC drain current at a strong-inversion bias point differs from ngspice (built-in `BSIM4v5`, `version=4.5`) by 5e-8 … 7e-7 relative (sky130, 12 cases) and 3e-4 … 8e-4 (gf180mcu, 9 cases). The 328 bin-edge cases agree to 1.3e-3 at worst (low-current points of the PMOS). |
| Root cause | The cards say `version = 4.5` (gf180: 4.5 and 4.6). The Verilog-A model prints "unknown BSIM4 version. Working now with BSIM4.8.3." and evaluates them as 4.8.3, whose equations differ slightly (e.g. stress/geometry defaults). |
| Decision | Accepted: well inside the "different model code" gate (2 %, target 0.1 %). R-3 is retired for DC; AC/noise/HB comparisons follow in their phases. The warning is kept in the model log. |

## DISC-007 — ngspice-specific numeric details reproduced in the front-end

| | |
|---|---|
| Observation | Measured on ngspice-47 and implemented (all verified against it): (1) bin selection: a bin matches if `lmin - 1 nm <= l <= lmax + 1 nm` and the same for `w`; the *last* matching bin in file order wins at shared edges; `w` is the total width (`nf` is not divided out); (2) `.option scale` multiplies `l`, `w` (and `ad`, `as` by scale², `pd`, `ps` by scale) of MOS devices and `l`, `w` of resistors and capacitors; (3) a subcircuit header without `m` makes ngspice append `m={m}` to every inner device and call, replacing an explicit `m=` and without multiplying nested levels; (4) resistor `w_eff = w - 2*dw`, `l_eff = l - 2*dl`; (5) parameter scopes are dynamic (callee → caller → global); (6) `temper` is the circuit temperature in °C. |
| Open | The bin edge itself is sensitive to the last bit of the products `l*scale`: geometries within about 1e-12 of ±1 nm from an edge can fall on either side. Not used by any test. Capacitor geometry formulas (`cj`, `cjsw`, `narrow`) are not yet checked against ngspice (the DC golden only exercises the leakage resistor of MIM caps); they are verified with the AC tests of phase 5. |

## DISC-008 — BJT excess phase: ngspice's built-in BJT vs. the OSDI model

| | |
|---|---|
| Cases | `sky_npn_mag` (sky130 `npn_05v5`, `ptf = 20`), bench `bjt.mag`, tests/golden/bench |
| Observation | Y-parameters agree to 7e-8 at 1 MHz and to 8e-6 at 1 THz but differ by up to 6.6 % of the largest entry around 10 GHz (Y21 differs by 0.7 % at 1 GHz). DC agrees to 6e-11. |
| Root cause | `ptf` (excess phase): ngspice's AC analysis rotates the transconductance by `exp(-j ω td)`, `td = ptf·tf·π/180`; the OSDI model (`bjt.va`, distilled for time-domain use) realises the excess phase with a filter whose frequency response differs near ω·td ≈ 1. |
| Decision | Accepted. The tool follows the OSDI model (the same model code VACASK runs); the gate for this case is 8 % of the largest entry. A VACASK comparison for the same case is part of the phase-7 HB work. |

## DISC-009 — IHP VBIC (OSDI) vs. ngspice's built-in VBIC with self-heating

| | |
|---|---|
| Cases | `ihp_npn_beta`, `ihp_npn_beta_m40c`, `ihp_npn_mag`, `ihp_npn_mag_isothermal` |
| Observation | DC: 7e-5 (27 °C) and up to 2.3 % at −40 °C and high injection (Ic = 1.7 mA); the 2 % gate is exceeded only there. AC: with self-heating the low-frequency Y differs by up to 15 % of the largest entry below about 100 MHz, above 300 MHz both agree to 1e-2; with `selft = 0` the whole 1 MHz … 1 THz range agrees to 1.6e-6. |
| Root cause | The thermal network (rth/cth) is the difference: the built-in VBIC treats the self-heating feedback of the small-signal response differently from the compiled model below the thermal pole. pdkInspector's low-frequency Y equals the DC derivative including self-heating (VER-SELF-03 passes at 3e-10) and equals VACASK on the same model (phase 2), so the OSDI result is the self-consistent one. The 2.3 % at −40 °C is the temperature scaling of the VBIC parameters (also visible as 3.2e-3 at lower current in the phase-3 DC comparison). |
| Decision | Accepted. Gate for `ihp_npn_beta_m40c`: 3 % (documented, was 2 %); `ihp_npn_mag` is compared above 300 MHz, the isothermal variant over the full range. |
