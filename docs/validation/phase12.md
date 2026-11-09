# Phase 12 gate report — PDK version comparison (2026-11-09)

Decision D-7 (SPEC §8.1), requirements FR-PDKV-01…05 (SPEC §4.9). Plan: IMPLEMENTATION_PLAN
Phase 12, notes 62–68. Verification items: VERIFICATION §3.13.

## Result

Gate passed: 760 tests pass, 3 skipped (as in phase 11); `ruff check`, `ruff format --check` and `mypy` clean.

| Item | Test | Result |
|------|------|--------|
| VER-PDKV-01 matching and static diff | `tests/unit/test_versions.py` (libraries, corners, planned changes, self-diff, mirror image, pairing rules, round-off) | exactly the planned changes: 5 files, `npn_hicum` `ibeis` +10 %, nfet `vth0` + 10 mV, `res_poly` default `w`, `res_gone` missing, `res_new` new, corner `hbt_wcs` → `hbt_slow`; `cap_mim` identical despite its changed file |
| VER-PDKV-02 identical shortcut | `test_identical_devices_simulate_identically` | bench results of the three identical devices bit-identical in A and B |
| VER-PDKV-03 electrical level | `test_vth0_shift_appears_as_vth_shift`, `test_ibeis_change_lowers_beta`, `test_ab_result_*`, `test_curve_deviation_*` | ΔVth_cc = 10.0 mV at all three Vds (gate 10 ± 0.5 mV); Ib +6.1 %, β −5.8 %, Ic −0.03 %; Δ = 0 for equal results |
| VER-PDKV-04 HTML and CLI | `test_html_summary_*`, `test_cli_diff` | self-contained, all changed devices and files listed, A/B plots with text; exit code 2 on a missing folder or a bad threshold |
| VER-PDKV-05 GUI (offscreen) | `tests/gui/test_window.py::test_pdk_version_b_in_plots_tree_and_summary` | load B, tree badges and "New in version B", A/B Gummel plot, Δ plots, switch stays on across a device change, missing corner reported, summary table, HTML export, close B |
| VER-PDKV-06 real PDK | `tests/integration/test_compare_pdks.py` | `ihp-sg13g2` against itself: 35 devices, empty diff, nothing simulated, 0.04 s; sg13g2 against sg13cmos5l pairs `cornerHBT.lib` ↔ `cornerPNP.lib` (`pnpmpa` identical) and finds the changed MOM capacitors |

Real-PDK timing of the model level (self-comparison, no simulation): IHP sg13g2 0.04 s,
sky130A 0.9 s (218 devices; 4 fail in both versions as they do in the GUI: bins that cover no
preset, a PDK subcircuit error), gf180mcuD 0.1 s. IHP sg13g2 against sg13cmos5l with the
electrical level: 0.2 s (2 changed devices simulated), page 393 kB.

Found and fixed on the way: the plots of the HTML device report had no visible text in some
viewers (open defect D-1): text is now written as `<text>` elements. sky130's discrete bins do not
cover the typical preset of some devices: the summary falls back to the other presets (note 64).
The position of an extremum overstated changes (note 65).

Not done: a manual walk-through of the GUI on a real display; two real releases of one PDK
(only one copy of each PDK is in `.pdk/`; the related IHP processes stand in).
