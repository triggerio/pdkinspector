# Phase 5 gate — test benches, metrics, first GUI, export, reference overlay

Date: 2026-11-07. `uv run pytest`: 494 passed, 3 skipped (symlinks, no-noise device);
ruff and mypy clean.

| Requirement | Evidence |
|---|---|
| VER-REF-DC / VER-REF-AC | `tests/integration/test_bench_vs_ngspice.py`: 26 device/bench cases (sky130, gf180mcu, IHP; BSIM4, PSP, VBIC, Gummel-Poon, passives) against committed ngspice golden data (`tests/golden/bench`), 64 tests |
| VER-SELF-01…06 | `tests/unit/test_export_selfcheck.py`, wired into op/passive benches; margins large on real devices |
| Metrics | `tests/unit/test_metrics.py` (11), synthetic curves with known answers |
| Bench framework | `tests/unit/test_testbench.py` (23) |
| Export | CSV bit-identical round trip, JSON, PNG/SVG with caption |
| GUI | `tests/gui/test_window.py` offscreen: scan, tree, run, cache, export, bad settings |

Discrepancies: DISC-008 (BJT excess phase) and DISC-009 (IHP VBIC self-heating) in
`discrepancies.md`; all within the stated tolerances.

Limits: the GUI was only exercised offscreen; visual review on a real display is still open.
