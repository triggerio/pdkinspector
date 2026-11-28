# Phase 10 gate — packaging and release

Date: 2026-11-08. Status: **release build and self-test done; clean-machine test and the manual
sign-offs open.**

| Task | State | Evidence |
|---|---|---|
| P10-1 PyInstaller build, bundled `.osdi` files and licences, versioned zip | done | `packaging/pdkinspector.spec`, `tools/package.py` → `build/pdkinspector-0.0.1-win64.zip` (128 MB, 277 MB unpacked; `pdkinspector.exe` console + `pdkinspector-gui.exe`; the 16 compiled models, licence texts, `THIRD_PARTY_LICENSES.md`, the Verilog-A sources of every compiled model, validation report and discrepancy log) |
| P10-2 `pdkinspector.exe --selftest` | done | `src/pdkinspector/selftest.py`: compiled models load; divider/RC analytic; two-port round trip; SPICE diode vs. Shockley; 4kTR; harmonic balance of a cubic conductance (closed form); sky130 nfet vs. ngspice (DC and Y, bundled excerpt and golden data); effects engine with a perturbation proof and an HTML report; the main window constructs (offscreen). 9 checks, about 5 s. Also `pdkinspector selftest` and `tests/unit/test_selftest.py` |
| P10-3 Clean-machine test in Windows Sandbox | **open** | The zip was unpacked into a fresh folder and `--selftest` was run with an environment that has no Python on `PATH` (`tools/package.py` does this for every build) and the GUI executable starts. That is not the same as a machine that never had a development environment: **please run the self-test in Windows Sandbox before publishing** |
| P10-4 Validation report | done | `uv run python -m tools.validation_report` → `docs/validation/0.0.1/{summary.md,report.html}` (612 tests, 0 failed, 3 skipped; measured deviations per reference case, overlay/error plots, performance, discrepancy log); linked from Help → About |

VER-PKG-01: `--selftest` passes in the built folder (see above; Windows Sandbox open).
VER-PKG-02: `tools/benchmarks.py` → `docs/validation/benchmarks.json`, `tests/perf/test_budgets.py`
(budgets with a factor 3 of slack): start-up 0.8 s (3 s), scan of all PDK copies 0.1 s (5 s),
200-point DC sweep 0.13 s (0.5 s), fT vs. Id 30 x 50 0.15 s (2 s), two-tone HB 25 points 5.4 s
(10 s). The IHP scan benchmark uses the 47-file model subset in `.pdk/`, not the complete PDK.

## Things found on the way

* `--selftest` of the first build failed in the frozen program (excluded `unittest`, missing
  `matplotlib.backends.backend_svg`): the self-test did what it is for.
* The linearity benches were 100 x slower on real BJTs than on the fixtures; fixed in Phase 7
  addendum (linear start of the HB Newton, chord iterations).
* `project_root()` of a frozen build is PyInstaller's `_MEIPASS`.

## Open before a public release

* Windows Sandbox run (P10-3); signing of the executables (not done, SmartScreen will warn).
* ~~SPEC OQ-6: terms of the PSP103/JUNCAP sources in the IHP copy~~ — resolved 2026-11-28 (Si2
  CMC in-code statement; notice, acknowledgements and the sky130/Apache-2.0 entries added to
  `THIRD_PARTY_LICENSES.md`, Apache-2.0 text in `licenses/`, shipped by `tools/package.py`).
* VER-EFF-03: manual review of the effect rules against the printed manuals.
* Xyce `.HB` reference (VER-REF-HB was closed with VACASK, same OSDI models).
* GUI behaviour was exercised offscreen only; a manual walk-through on a real display is due.
