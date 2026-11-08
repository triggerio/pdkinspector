# pdkInspector 0.0.1: validation summary

pdkInspector: 0.0.1  
date: 2026-11-08 18:54 UTC  
Python: 3.12.15  
platform: Windows 11  
ngspice (benches, noise): ngspice-47  
vacask (HB, circuits): This is vacask fb8cc20.  
ngspice (HB, circuits): ngspice-47  
xyce (HB, circuits): Xyce Release 7.10-opensource  
openvaf (HB, circuits): OpenVAF-Reloaded osdi_0.5_20260820-26-gdd05b5e-dirty  

**736 of 739 tests passed, 0 failed, 3 skipped.**

| Area | Requirements | Passed | Failed | Skipped |
|---|---|---|---|---|
| GUI smoke tests (offscreen) | FR-GUI | 11 | 0 | 0 |
| DC / AC benches vs. ngspice | VER-REF-DC/AC | 106 | 0 | 0 |
| Catalogue of the PDKs (frozen) | VER-CAT-01/02 | 16 | 0 | 0 |
| Hand-written circuits vs. VACASK | VER-REF-DC/AC | 14 | 0 | 0 |
| Model comparison on PDK devices | FR-CMP | 3 | 0 | 0 |
| Effects on the PDK devices | VER-EFF-01 | 10 | 0 | 0 |
| Harmonic balance vs. VACASK | VER-REF-HB | 13 | 0 | 0 |
| test_hicum_demo |  | 5 | 0 | 0 |
| Netlist front-end vs. ngspice | VER-PARSE | 121 | 0 | 0 |
| Diode vs. ngspice | VER-REF-DC | 1 | 0 | 0 |
| Noise vs. ngspice | VER-REF-NOISE | 33 | 0 | 0 |
| Single OSDI instances vs. VACASK | VER-OSDI-01…04 | 48 | 0 | 1 |
| Parse / elaborate the full PDKs | VER-PARSE-05 | 4 | 0 | 0 |
| Performance budgets | VER-PKG-02 | 3 | 0 | 0 |
| Behavioural R/C (expressions of node voltages) | VER-PARSE, DISC-016 | 22 | 0 | 0 |
| Device catalogue | VER-CAT | 19 | 0 | 0 |
| Linear circuits, analytic | VER-UNIT-LIN | 12 | 0 | 0 |
| Nonlinear DC/AC, analytic | VER-UNIT-LIN | 8 | 0 | 0 |
| Comparison, reports, reference netlists | VER-EXP-02/03 | 14 | 0 | 0 |
| Effects rules | VER-EFF-01…03 | 21 | 0 | 0 |
| Export and self-checks | VER-EXP-01, VER-SELF | 10 | 0 | 0 |
| Harmonic balance, closed forms | VER-UNIT-NL | 8 | 0 | 0 |
| test_hicum |  | 8 | 0 | 0 |
| test_markers_history |  | 7 | 0 | 0 |
| Linearity metrics | VER-UNIT-NL-06 | 12 | 0 | 0 |
| Expression language | VER-PARSE | 37 | 0 | 0 |
| Netlist front-end | VER-PARSE | 36 | 0 | 0 |
| Model mapping | VER-PARSE | 7 | 0 | 0 |
| Noise, analytic | VER-UNIT-NOISE | 9 | 0 | 0 |
| OSDI loader | VER-OSDI-01…04 | 62 | 0 | 0 |
| Folder scanner | VER-CAT | 15 | 0 | 2 |
| Installation self-test | VER-PKG-01 | 3 | 0 | 0 |
| Test benches and self-checks | VER-SELF | 31 | 0 | 0 |
| Two-port conversions | VER-UNIT-2P | 7 | 0 | 0 |

## Measured deviations from the reference simulators

Each line is the largest relative deviation of any point, as printed by the comparison test. The pass criterion of the test is |difference| <= rel * |reference| + abs (VERIFICATION §4), so small currents can deviate more in relative terms than the gate suggests, and cases with a documented model difference (BSIM4 4.8.3 vs. 4.5, VBIC, excess phase: see the discrepancy log) are compared against wider tiers.

| Case | Result |
|---|---|
| test_bench_vs_ngspice::gf_cap_nmos_c | worst deviation 5.54e-15 |
| test_bench_vs_ngspice::gf_nfet_asym_id_vds | worst deviation 5.03e+09 |
| test_bench_vs_ngspice::gf_nfet_dss_id_vds | worst deviation 1.00e+00 |
| test_bench_vs_ngspice::gf_nfet_id_vgs | worst deviation 5.88e-02 |
| test_bench_vs_ngspice::gf_nfet_mag | worst deviation 1.96e-05 |
| test_bench_vs_ngspice::gf_pfet_id_vds | worst deviation 2.91e-04 |
| test_bench_vs_ngspice::gf_ppolyf_u_r | worst deviation 1.00e+00 |
| test_bench_vs_ngspice::hic_npn5t_mag | worst deviation 9.30e-05 |
| test_bench_vs_ngspice::hic_npn_beta | worst deviation 9.31e-03 |
| test_bench_vs_ngspice::hic_npn_beta_125c | worst deviation 4.18e-05 |
| test_bench_vs_ngspice::hic_npn_beta_isothermal | worst deviation 9.31e-03 |
| test_bench_vs_ngspice::hic_npn_beta_m40c | worst deviation 7.46e-01 |
| test_bench_vs_ngspice::hic_npn_beta_wcs_nx4 | worst deviation 3.03e-03 |
| test_bench_vs_ngspice::hic_npn_mag | worst deviation 9.30e-05 |
| test_bench_vs_ngspice::hic_npn_mag_isothermal | worst deviation 9.15e-05 |
| test_bench_vs_ngspice::ihp_nmos_id_vgs | worst deviation 9.80e-10 |
| test_bench_vs_ngspice::ihp_nmos_id_vgs_125c | worst deviation 6.30e-12 |
| test_bench_vs_ngspice::ihp_nmos_mag | worst deviation 5.73e-15 |
| test_bench_vs_ngspice::ihp_npn_beta | worst deviation 2.77e+00 |
| test_bench_vs_ngspice::ihp_npn_beta_m40c | worst deviation 9.03e+00 |
| test_bench_vs_ngspice::ihp_npn_mag | worst deviation 1.06e-02 |
| test_bench_vs_ngspice::ihp_npn_mag_isothermal | worst deviation 1.60e-06 |
| test_bench_vs_ngspice::ihp_pmos_id_vds | worst deviation 4.23e-15 |
| test_bench_vs_ngspice::ihp_rfcmim_q | worst deviation 1.48e-13 |
| test_bench_vs_ngspice::ihp_rsil_z | worst deviation 6.90e-16 |
| test_bench_vs_ngspice::ihp_svaricap_c | worst deviation 6.00e-16 |
| test_bench_vs_ngspice::sky_cap_var_c | worst deviation 1.65e-11 |
| test_bench_vs_ngspice::sky_nfet_20v0_id_vds | worst deviation 1.00e+00 |
| test_bench_vs_ngspice::sky_nfet_ff | worst deviation 3.86e-02 |
| test_bench_vs_ngspice::sky_nfet_id_vds | worst deviation 1.95e-06 |
| test_bench_vs_ngspice::sky_nfet_id_vgs | worst deviation 7.27e-02 |
| test_bench_vs_ngspice::sky_nfet_id_vgs_125c | worst deviation 1.70e-03 |
| test_bench_vs_ngspice::sky_nfet_id_vgs_m40c | worst deviation 8.91e-02 |
| test_bench_vs_ngspice::sky_nfet_mag | worst deviation 6.51e-06 |
| test_bench_vs_ngspice::sky_nfet_mag_125c | worst deviation 6.52e-06 |
| test_bench_vs_ngspice::sky_nfet_ss | worst deviation 8.46e-02 |
| test_bench_vs_ngspice::sky_npn_beta | worst deviation 3.80e-07 |
| test_bench_vs_ngspice::sky_npn_mag | worst deviation 6.57e-02 |
| test_bench_vs_ngspice::sky_pfet_id_vds | worst deviation 8.40e-07 |
| test_bench_vs_ngspice::sky_pfet_id_vgs | worst deviation 2.89e-03 |
| test_bench_vs_ngspice::sky_pfet_mag | worst deviation 2.93e-04 |
| test_bench_vs_ngspice::sky_res_high_po_r | worst deviation 1.00e+00 |
| test_bench_vs_ngspice::sky_res_iso_pw_r | worst deviation 1.00e+00 |
| test_bench_vs_ngspice::sky_res_z | worst deviation 2.21e-16 |
| test_circuits_vacask::bsim4_inverter | worst/gate V 4.9e-04, I 4.0e-08, Y 1.7e-12 |
| test_circuits_vacask::bsim4_inverter_125c | worst/gate V 6.0e-04, I 4.0e-08, Y 1.5e-07 |
| test_circuits_vacask::psp_cs | worst/gate V 4.5e-07, I 9.8e-06, Y 6.4e-12 |
| test_circuits_vacask::psp_cs_125c | worst/gate V 5.1e-07, I 5.8e-06, Y 2.0e-11 |
| test_circuits_vacask::rlc_ladder | worst/gate V 2.7e-12, I 1.3e-11, Y 9.9e-13 |
| test_circuits_vacask::vbic_ce | worst/gate V 2.5e-07, I 2.7e-05, Y 1.6e-07 |
| test_circuits_vacask::vbic_ce_m40c | worst/gate V 2.4e-08, I 3.7e-05, Y 1.8e-07 |
| test_netlist_vs_ngspice::nfet_01v8 | 184 bins agree with ngspice, 4 without bin, worst dI 2.46e-05 |
| test_netlist_vs_ngspice::pfet_01v8 | 144 bins agree with ngspice, 4 without bin, worst dI 1.29e-03 |
| test_ngspice_diode::diode vs ngspice built-in | worst relative difference 8.03e-05 |
| test_osdi_vacask::bjt | worst/gate current 1.02e-03, Y 1.78e-05, opvars 0.00e+00 |
| test_osdi_vacask::bsim4v8_n | worst/gate current 7.95e-01, Y 4.37e-13, opvars 1.21e-08 |
| test_osdi_vacask::bsim4v8_p | worst/gate current 2.88e-01, Y 4.83e-13, opvars 0.00e+00 |
| test_osdi_vacask::diode | worst/gate current 5.76e-02, Y 1.52e-09, opvars 1.89e-06 |
| test_osdi_vacask::hicum_l0 | worst/gate current 7.08e-03, Y 1.42e-04, opvars 0.00e+00 |
| test_osdi_vacask::hicum_l2 | worst/gate current 3.13e-03, Y 2.41e-09, opvars 0.00e+00 |
| test_osdi_vacask::hicum_l2_sh | worst/gate current 5.09e-03, Y 1.03e-04, opvars 0.00e+00 |
| test_osdi_vacask::psp103_n | worst/gate current 9.34e-12, Y 3.80e-13, opvars 7.44e-07 |
| test_osdi_vacask::psp103_nqs_n | worst/gate current 6.44e-13, Y 5.68e-13, opvars 0.00e+00 |
| test_osdi_vacask::psp103_p | worst/gate current 9.79e-12, Y 0.00e+00, opvars 0.00e+00 |
| test_osdi_vacask::r3_cmc | worst/gate current 0.00e+00, Y 0.00e+00, opvars 0.00e+00 |
| test_osdi_vacask::test_exp_diode | worst/gate current 7.38e-01, Y 0.00e+00, opvars 0.00e+00 |
| test_osdi_vacask::test_noisy_r | worst/gate current 3.59e-10, Y 0.00e+00, opvars 0.00e+00 |
| test_osdi_vacask::test_poly_g | worst/gate current 0.00e+00, Y 0.00e+00, opvars 0.00e+00 |
| test_osdi_vacask::vbic_3t | worst/gate current 4.07e-05, Y 2.27e-01, opvars 0.00e+00 |
| test_osdi_vacask::vbic_4t_sh | worst/gate current 4.35e-01, Y 2.27e-01, opvars 0.00e+00 |
| test_osdi_vacask::bjt | worst/gate noise 1.10e-09 |
| test_osdi_vacask::bsim4v8_n | worst/gate noise 0.00e+00 |
| test_osdi_vacask::bsim4v8_p | worst/gate noise 0.00e+00 |
| test_osdi_vacask::diode | worst/gate noise 9.34e-14 |
| test_osdi_vacask::hicum_l0 | worst/gate noise 1.05e-11 |
| test_osdi_vacask::hicum_l2 | worst/gate noise 4.75e-10 |
| test_osdi_vacask::hicum_l2_sh | worst/gate noise 1.38e-11 |
| test_osdi_vacask::psp103_n | worst/gate noise 5.44e-14 |
| test_osdi_vacask::psp103_nqs_n | worst/gate noise 6.57e-14 |
| test_osdi_vacask::psp103_p | worst/gate noise 4.08e-14 |
| test_osdi_vacask::r3_cmc | worst/gate noise 0.00e+00 |
| test_osdi_vacask::test_exp_diode | worst/gate noise 0.00e+00 |
| test_osdi_vacask::test_noisy_r | worst/gate noise 0.00e+00 |
| test_osdi_vacask::vbic_3t | worst/gate noise 4.56e-10 |
| test_osdi_vacask::vbic_4t_sh | worst/gate noise 2.07e-03 |
| test_osdi_loader::bjt | worst row-relative Jacobian error 1.5e-09 |
| test_osdi_loader::bsim4v8_n | worst row-relative Jacobian error 5.5e-09 |
| test_osdi_loader::bsim4v8_p | worst row-relative Jacobian error 3.0e-09 |
| test_osdi_loader::diode | worst row-relative Jacobian error 3.0e-12 |
| test_osdi_loader::hicum_l0 | worst row-relative Jacobian error 3.9e-09 |
| test_osdi_loader::hicum_l2 | worst row-relative Jacobian error 4.0e-09 |
| test_osdi_loader::hicum_l2_sh | worst row-relative Jacobian error 4.4e-09 |
| test_osdi_loader::psp103_n | worst row-relative Jacobian error 8.4e-06 |
| test_osdi_loader::psp103_nqs_n | worst row-relative Jacobian error 4.2e-09 |
| test_osdi_loader::psp103_p | worst row-relative Jacobian error 7.7e-05 |
| test_osdi_loader::r3_cmc | worst row-relative Jacobian error 2.5e-13 |
| test_osdi_loader::test_exp_diode | worst row-relative Jacobian error 5.3e-09 |
| test_osdi_loader::test_noisy_r | worst row-relative Jacobian error 1.8e-13 |
| test_osdi_loader::test_poly_g | worst row-relative Jacobian error 2.2e-13 |
| test_osdi_loader::vbic_3t | worst row-relative Jacobian error 9.2e-10 |
| test_osdi_loader::vbic_4t_sh | worst row-relative Jacobian error 1.8e-09 |

## Performance (VER-PKG-02)

| Budget | Budget [s] | Measured [s] |
|---|---|---|
| startup | 3.0 | 0.837 |
| scan_ihp_sg13g2 | 5.0 | 0.003 |
| scan_all_pdks | 5.0 | 0.077 |
| dc_sweep_200_points | 0.5 | 0.134 |
| ft_vs_id_30x50 | 2.0 | 0.151 |
| two_tone_hb_25_points | 10.0 | 5.422 |

Reference machine: Intel64 Family 6 Model 183 Stepping 1, GenuineIntel / Windows 11, Python 3.12.15.

## Known discrepancies

* **DISC-001** — Current resolution limit of double precision
* **DISC-002** — VACASK AC/noise reuse the DC Jacobian (idt-based models)
* **DISC-003** — PSP: residual omits the noise-correlation probe term
* **DISC-004** — ngspice expression evaluator: quirks not reproduced
* **DISC-005** — Diagnostics that remain after parsing and elaborating all PDK libraries
* **DISC-006** — `bsim4v8` (BSIM 4.8.3) vs. ngspice's built-in BSIM4 v4.5 (risk R-3)
* **DISC-007** — ngspice-specific numeric details reproduced in the front-end
* **DISC-008** — BJT excess phase: ngspice's built-in BJT vs. the OSDI model
* **DISC-009** — IHP VBIC (OSDI) vs. ngspice's built-in VBIC with self-heating
* **DISC-010** — ngspice has no BSIM4 `TNOIMOD = 1`
* **DISC-011** — BJT flicker noise: ngspice built-in vs. `bjt.va`
* **DISC-012** — built-in VBIC (ngspice): noise of `rbp`
* **DISC-013** — ngspice `.noise` of resistors; ngspice reference conventions
* **DISC-014** — built-in HICUM/L2 (ngspice) vs. the HICUM/L2 v2.4.0 Verilog-A
* **DISC-015** — thermal runaway of the demo card; VACASK's TMAX-clamped solution
* **DISC-016** — behavioural resistors and capacitors (ngspice B sources)
* **DISC-017** — undeclared subcircuit instance parameters are ignored by ngspice

Skipped tests need the PDK copy in `.pdk/` or system features not present here.

