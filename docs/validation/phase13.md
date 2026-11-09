# Phase 13 gate report — one comparison model, devices of different PDKs (2026-11-09)

Decision D-8 (SPEC §8.1), requirements FR-CMP-01…06 (SPEC §4.6) and the changed FR-PDKV-02/03
(SPEC §4.9). Plan: IMPLEMENTATION_PLAN Phase 13, notes 69–80. Verification items:
VERIFICATION §3.14.

## Result

Gate passed: 777 tests pass, 3 skipped (as in phase 12); `ruff check`, `ruff format --check` and
`mypy` clean. The version tests (VER-PDKV-01…06) pass unchanged in substance; their A/B plots now
run through the general comparison.

| Item | Test | Result |
|------|------|--------|
| VER-CMP-01 device against itself | `tests/unit/test_comparison.py::test_same_device_in_two_folders_differs_by_nothing` (as another PDK and as a version) | counterpart found, the same instance parameters, curves bit-identical, every Δ curve and Δ scalar exactly 0 |
| VER-CMP-02 link rules | `test_physical_geometry_*`, `test_preset_and_own_geometry_links`, `test_transfer_geometry_clamps_*`, `test_bias_link_*` | 20/2 µm (scale 1u) → 20e-6/2e-6 m, R_lowf 1000 Ω on both sides (rel. 1e-9); clamping with note; presets and defaults per device; Vdd 1.8/1.2 V scaled, 1.8/1.8 V absolute |
| VER-CMP-03 normalisation | `test_normalised_mos_current_*`, `test_normalised_resistance_per_square` | per-µm Id at W = 1 and 2 µm within 5 %; Vth unchanged; gm/Id axis unchanged; R per square = rsh = 100 Ω; diode left alone with a note |
| VER-CMP-04 matching, corners, styles | `test_counterpart_*`, `test_corner_mapping`, `test_corner_sweep_*`, `test_devices_times_sweep_*` | `sg13_lv_nmos` first, pmos last; versions: same name only; user's choice wins; `tt`/`ff` → `typ`/`fast`; devices × sweep: colour = temperature, line style = device, Δ per temperature; > 12 runs refused |
| VER-CMP-05 report, CLI, GUI | `test_comparison_report_*`, `test_cli_compare`, `tests/gui/test_window.py` (all comparison tests, `test_devices_of_two_pdks`) | self-contained report with devices, effects, scalars, plots; CLI exit 2 on bad subjects; GUI: second PDK, counterpart by class, corner note, remembered choice (QSettings), report export, closing a folder removes its subjects; sweep, model alternative, fixed device and version B as one live comparison |
| VER-CMP-06 real PDKs | `tests/integration/test_compare_pdks.py::test_devices_of_three_open_pdks` | sky130A + IHP SG13G2 + gf180mcuD open, none taken as a version; nfet → `sg13_lv_nmos` / `nfet_03v3`, pfet → `sg13_lv_pmos` / `pfet_03v3`; W/L 1/0.15 µm → 1e-6/0.15e-6 m (IHP), gf180 L clamped to 0.28 µm; `tt` → `mos_tt` / `typical`; normalised on-currents 1e-6 … 2e-3 A/µm |

Real-PDK timing: the comparison report of sky130 `nfet_01v8`, IHP `sg13_lv_nmos` and gf180
`nfet_03v3` (7 standard MOS benches, normalised) takes 5 s from the CLI, page 775 kB. A live
three-PDK `mos.id_vgs` comparison takes 0.2–0.3 s.

Checked visually (offscreen render with the Windows fonts): the three-PDK window (tree with one
branch per folder, caption "compared with …, normalised per µm of width", per-µm scalars with
Δ in %) and the Compare tab. Found and fixed on the way: the lower clamp of the geometry link
was undone when the other device had no upper limit; the per-row counterpart choice boxes left a
stray widget when the table was rebuilt (replaced by one "Counterpart of the selected row" box);
the operating-point table stayed empty during a comparison of the OP bench.

Counterpart matching on the real PDKs, after tuning (note 71): every MOS direction between
sky130, IHP and gf180 gives the plain device of the same polarity and supply class (sky130's plain
`nfet_01v8`/`pfet_01v8` are internal helpers of its `special_*` forms, so helpers are candidates
too, with a small penalty; before that IHP `sg13_lv_pmos` matched sky130 `special_pfet_latch`).
One exception by necessity: sky130 has no plain 3.3 V nmos, so gf180 `nfet_03v3` maps to the
native `sky130_fd_pr__nfet_03v3_nvt`.
Passives have no common naming (IHP `rsil` → sky130 `mrcl1`, gf180 `efuse`): the user picks the
counterpart once ("Counterpart of the selected row") and it is remembered for the pair of folders.

Not done: a manual walk-through on a real display; BJTs and diodes have no unit size for the
normalisation (the catalogue knows no emitter or junction area).
