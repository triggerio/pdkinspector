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
| (a) Behavioural elements | Resolved 2026-11-08 (DISC-016): resistors and capacitors whose value is an expression of node voltages (sky130 `nfet_20v0*`, `cap_var*`, `res_high_po*`, `res_xhigh_po*`, `res_iso_pw`; gf180 poly/diffusion/metal resistors, MOS capacitors, `*_dss` and `*_10v0_asym` FETs; IHP `svaricap` and HV wells) are simulated. Before, 1803 warnings and the element was skipped. One `behavioral-element` warning remains in gf180 `res_statistical` (survey geometry). |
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
| Observation | Measured on ngspice-47 and implemented (all verified against it): (1) bin selection: a bin matches if `lmin - 1 nm <= l <= lmax + 1 nm` and the same for `w`; the *last* matching bin in file order wins at shared edges; `w` is the total width (`nf` is not divided out); (2) `.option scale` multiplies `l`, `w` (and `ad`, `as` by scale², `pd`, `ps` by scale) of MOS devices and `l`, `w` of resistors and capacitors; (3) a subcircuit header without `m` makes ngspice append `m={m}` to every inner device and call, replacing an explicit `m=` and without multiplying nested levels; (4) resistor `w_eff = w - 2*dw`, `l_eff = l - 2*dl`; (5) parameter scopes are dynamic (callee → caller → global); (6) `temper` is the circuit temperature in °C; (7) capacitor models accept `cox`/`capsw` for `cj`/`cjsw`, and `w=` on an R or C model card is the default width `defw` (sky130 wire models; probe `tools/refsim/work/bprobe2/capmod.cir`); (8) an R model card's `res=` is the resistance of an instance without value when the card has no `rsh` (sky130 contact resistors; `resmod.cir`). |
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

## DISC-010 — ngspice has no BSIM4 `TNOIMOD = 1`

| | |
|---|---|
| Cases | `sky_nfet_nf`, `sky_nfet_noise`, `sky_pfet_nf` (sky130 sets `tnoimod = 1`, `fnoimod = 1`) |
| Observation | The channel thermal noise differs by a factor of 6.5 (S_id 5.4e-23 A²/Hz in ngspice vs. 8.3e-24 A²/Hz here at Vgs = 1.0 V, Vds = 0.9 V, W/L = 10/0.5 µm). Flicker noise agrees to 0.9 % where it dominates (f ≤ 1 kHz). gf180mcu (`tnoimod = 0`, `fnoimod = 1`) agrees: Cy to 8e-4 of the largest entry, NFmin to 1e-7 dB, Rn to 0.3 %. |
| Root cause | ngspice prints "TNOIMOD=1 is not supported" (also with `version = 4.8`) and uses the `tnoimod = 0` formula; the OSDI model implements the holistic model. VACASK runs the same OSDI code (VER-OSDI-04 matches per source). |
| Decision | The three sky130 cases are compared in the flicker region only (3 %); thermal-noise correctness of `bsim4v8` with `tnoimod = 1` rests on VER-OSDI-04 (same code as VACASK) and on the gf180mcu agreement for the common code path. |

## DISC-011 — BJT flicker noise: ngspice built-in vs. `bjt.va`

| | |
|---|---|
| Cases | `sky_npn_noise` (sky130 `npn_05v5`, `kf = 6.2e-11`, `af = 1.52`) |
| Observation | White noise (shot, thermal) agrees to 2e-4. Flicker noise of the OSDI model is 12 % lower at 1 Hz (ratio 0.879, approaching 1 as thermal noise takes over). |
| Root cause | Not isolated; the two implementations use `kf·I_b^af/f` with slightly different base-current definitions. |
| Decision | Accepted (gate 15 % for different model code). The tool follows the OSDI model. |

## DISC-012 — built-in VBIC (ngspice): noise of `rbp`

| | |
|---|---|
| Cases | `ihp_npn_nf`, `ihp_npn_nf_isothermal` (IHP `npn13g2`) |
| Observation | At 10 MHz ngspice's output noise is 1.98e-8 V/√Hz, the OSDI model gives 1.78e-8 (−10 %, −20 % in power). Per-source comparison: transport shot noise, `rbx`, `rbi`, `re` agree to 0.2 %; ngspice's `rbp` contributes as much as `rbx` (8.8e-9 V/√Hz) while the OSDI model gives 8e-14 V/√Hz, as expected for a resistor in the base of the (off) parasitic transistor. The difference is the same with `selft = 0`. |
| Root cause | The parasitic base resistance `rbp` couples to the output in ngspice's built-in VBIC noise although it carries no bias current. Believed to be an ngspice defect; not investigated further. |
| Decision | Accepted; IHP VBIC noise is gated at 30 % (Cy), 0.2 dB (NFmin), 35 % (Rn), 1.3 dB (NF at 50 ohm) up to 10 GHz. DISC-009 (self-heating) adds to the Y-parameter part below the thermal pole. |

## DISC-013 — ngspice `.noise` of resistors; ngspice reference conventions

| | |
|---|---|
| Observation | (1) For resistor models `.noise` through a current probe gives a value that differs by a constant factor (1.43 for sky130 `res_generic_po`, 25 for IHP `rsil`) from the `sp`-noise result, which equals 4kT·Re(Y) to 1e-7 (the Twiss/Bosma theorem). (2) ngspice's `sp` noise of built-in models contains no flicker noise (`.noise` does; OSDI models do in both). (3) ngspice defines NF, NFmin and Rn with the *circuit temperature* (300.15 K) as source temperature, the IEEE definition uses 290 K. |
| Decision | (1) Resistor references use `sp` only. (2) The `sp` comparison excludes flicker sources for built-in models; flicker is compared via `.noise`. (3) `noise_parameters(..., t0=300.15)` in the reference tests; the tool's default is 290 K. |

## DISC-014 — built-in HICUM/L2 (ngspice) vs. the HICUM/L2 v2.4.0 Verilog-A

| | |
|---|---|
| Cases | `hic_npn_*` (demo card, `examples/hicum_demo`) |
| Observation | (1) DC: 1.2e-5…4e-5 relative everywhere (physical constants); in addition the base current differs by up to 1e-12 A, visible only at pA base currents (0.9 % at Vbe = 0.5 V, 27 °C; 75 % where Ib crosses zero at −40 °C). (2) Y parameters agree to 9e-5 of the largest entry (1 MHz…1 THz, 4 and 5 terminals, with and without self-heating). (3) Noise: transport shot noise and the thermal noise of rbx, rbi, re agree to 0.1 %; ngspice's contributions of the base-emitter sources reach the collector with a different gain (ibei 50×, ibep 180×, avalanche 4× in power), so its 1/f noise is 50× higher (both use kf·|ibei+ibep|^af across bi-ei) and the total differs by 22 % at 10 GHz. VACASK on the same OSDI agrees with pdkInspector source by source (VER-OSDI-04, `hicum_l2`). |
| Root cause | (1) The Verilog-A adds `$simparam("gmin")` conductances on bi-ei, bi-ci, ci-ei and bp-si; ngspice's C code puts gmin on the four base-side junctions (measured: the difference is gmin·(1.5 V − Vb) at Vce = 1.5 V and vanishes with these branches). (3) Not isolated; ngspice's noise gain for sources between the internal base and emitter nodes does not match the circuit (a hand estimate gm·(rb + re) gives the OSDI value). |
| Decision | Accepted. HICUM DC gate 1e-4 + 2e-12 A; noise compared via Cy/NF (white) and the `.noise` total between 100 kHz and 1 GHz. The tool follows the Verilog-A. |

## DISC-015 — thermal runaway of the demo card; VACASK's TMAX-clamped solution

| | |
|---|---|
| Cases | `hicum_l0`, `hicum_l2_sh` (single device with self-heating, VER-OSDI-01) |
| Observation | With rth = 1.1 kK/W, Vbe ≥ 0.85 V and Vce = 2-3 V, VACASK returns an operating point with Ic = 152 mA (HICUM/L0) or fails (HICUM/L2); pdkInspector does not converge. An isothermal solution exists (Ic = 7 mA), but with self-heating each kelvin raises the current by about 8 % and the loop gain exceeds one: there is no stable operating point, and the model's temperature clamp (TMAX = 326.85 °C) creates the one VACASK finds. |
| Decision | Not a discrepancy of the engines. The self-heating golden cases use Vbe ≤ 0.82 V; the demo README states the limit. |

## DISC-016 — behavioural resistors and capacitors (ngspice B sources)

| | |
|---|---|
| Cases | `tests/unit/test_behavioral.py`; golden `sky_res_high_po_r`, `sky_res_high_po_noise`, `sky_res_iso_pw_r`, `sky_cap_var_c`, `sky_nfet_20v0_id_vds`, `gf_nfet_dss_id_vds`, `gf_nfet_asym_id_vds`, `gf_ppolyf_u_r`, `gf_ppolyf_u_noise`, `gf_cap_nmos_c`, `ihp_svaricap_c` (all within the same-model gate; C(V) to 1e-11 and better). Probes: `tools/refsim/work/bprobe*/` |
| Observation | Measured on ngspice-47: (1) `R a b r='f(v)'` is the B source `I = V(a,b)/f(v)` with exact derivatives; `m` multiplies the current, `tc1`/`tc2` (with `dtemp`) divide it. `C a b c='f(v)'` is `I = f(v)·dV(a,b)/dt` (not `dq/dt` of a charge), `C a b q='f(v)'` is `I = dq/dt`. (2) The B-source functions differ from `.param` arithmetic: `**`, `^`, `pow` are the real power (`(-2)**3 = -8`, `.param` gives +8), a negative base with a non-integer exponent gives 0, `exp` saturates at 1e99, `limit(x,lo,hi)` clamps, `u()`/`uramp()` exist, `sqrt`/`ln` of a negative number are errors. (3) A behavioural resistor is **noiseless** unless its line says `noisy=1` (then 4kT/R at the operating point). Consequence for the PDKs: sky130 `res_high_po*`/`res_xhigh_po*` have no thermal noise at all in ngspice, gf180 poly resistors only that of their two terminal resistors. (4) ngspice-47 mistranslates `m` on `C c='…'`: the capacitance comes out 1e-9 × m too small in a flat deck, and inside a subcircuit whose header has no `m` (ngspice then appends `m=` itself) the generated line `g… 1.000000000000000e+00 e9` is a netlist error. **The gf180 MOS capacitors (`cap_nmos_*`, `cap_pmos_*`) therefore do not simulate in ngspice-47 at all.** The `q='…'` form takes `m` correctly. |
| Decision | The engine follows (1)–(3); a note on noise benches names the noiseless behavioural resistors. For (4) the engine multiplies by `m` (the physical meaning); the exported ngspice decks fold `m` into the `c='…'` expression so they reproduce the engine. |

## DISC-017 — undeclared subcircuit instance parameters are ignored by ngspice

| | |
|---|---|
| Cases | `tests/unit/test_behavioral.py::test_undeclared_instance_parameters_are_ignored_like_ngspice`, `tests/unit/test_netlist_modelmap.py::test_emit_is_plain_numeric_ngspice`; probe `tools/refsim/work/bprobe2/undecl*.cir` |
| Observation | ngspice-47 silently ignores an instance parameter of `x… subckt name=value` unless the subcircuit declares `name` in its header or in a body `.param` (`m` always applies). With `.param l=5` and `.subckt s1 a b cl=l`, `x1 1 0 s1 l=2` uses `l = 5`. pdkInspector used to define every instance parameter in the callee's scope. Consequences found: gf180 resistors and MOS capacitors declare `r_length=l r_width=w` / `c_length=l c_width=w`, so `l=`/`w=` on their instance line does nothing in ngspice (and `c_length=l` is then undefined); the effects target `sky130_diode_pw2nd` passed `pj` instead of the declared `perim` and silently ran at the default perimeter (1e6). |
| Decision | The elaborator follows ngspice and reports `undeclared-param`; the session refuses an undeclared parameter typed by the user (with the list of declared ones), and refuses a placeholder geometry default such as sky130's `.param l = -1` until the user sets it. |

