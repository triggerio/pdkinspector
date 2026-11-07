# Phase 3 gate report — netlist front-end, ngspice dialect (2026-11-07)

**Result: PASS.** VER-PARSE-01…05 pass. `uv run pytest`: 341 passed, 1 skipped (device without
noise sources); ruff, ruff format and mypy clean. Tests that need the full PDK copy (`.pdk/`) are
skipped in CI and run locally; everything else, including the bin tests, runs from committed data.

Reproduce: `uv run python -m tools.refsim.fetch_pdks` (once), then
`uv run pytest tests/unit tests/integration/test_netlist_vs_ngspice.py tests/integration/test_parse_pdks.py`.
Regenerate the golden data in the container with `tools.refsim.ngspice_expr_golden`,
`tools.refsim.ngspice_roundtrip`, `tools.refsim.ngspice_bins_golden`; survey with
`uv run python -m tools.parse_pdks`.

## What was built (P3-1 … P3-5)

| Task | Module |
|------|--------|
| P3-1 lexer, expression evaluator | `core/netlist/lexer.py`, `expr.py` |
| P3-2 parser (elements, `.subckt`, `.model`, `.param`, `.func`, `.lib`, `.include`, `.if`, `.option`) | `parser.py`, `ir.py` (dialect-neutral IR, D-2), `library.py` |
| P3-3 elaborator: scopes, `.if`, subcircuits, `m`, binning, scale | `elaborate.py` |
| P3-4 model mapping | `modelmap.py`, `passives.py` |
| P3-5 diagnostics, `elaborate --emit` | `diagnostics.py`, `core/export/ngspice.py`, `pdkinspector elaborate` |
| P3-6 all PDKs | `tools/parse_pdks.py` |

## Verification items

| ID | Check | Result |
|----|-------|--------|
| VER-PARSE-01 | all libraries of sky130A, gf180mcuD, ihp-sg13g2, ihp-sg13cmos5l, all corners | 175 sections, 8750 device subcircuits, 43 820 elements; every remaining diagnostic explained (DISC-005) |
| VER-PARSE-02 | evaluator vs. ngspice-47 | 1530 expressions (curated + seeded random, 101 error cases): all identical to 1e-12 or identical error; quirks outside the subset in DISC-004 |
| VER-PARSE-03 | flat netlist vs. hierarchical original, both in ngspice | 35 devices (sky130 MOS/BJT/diode/resistor, gf180mcu MOS, IHP PSP/VBIC, 27 °C, −40 °C, 125 °C, `nf`, `m`): worst port-current difference 7e-18 A (1e-14 relative) |
| VER-PARSE-04 | bin selection at all edges | 328 geometries (every bin edge of sky130 `nfet_01v8`, `pfet_01v8`: exact, ±0.5 nm, ±2 nm; interior; `nf`; `m`): same bin as ngspice in all, worst DC current difference 1.3e-3 |
| VER-PARSE-05 | corners | same selection as ngspice for ff/tt/ss of NMOS and PMOS in all three PDKs (the round trip would differ otherwise); ff > tt > ss holds in ngspice and in pdkInspector, 6 groups |

## DC of the mapped circuits vs. ngspice (risk R-3 measured)

Worst port-current difference over largest current, 35 cases:

| Devices | Model code | Difference | Gate |
|---------|-----------|-----------:|------|
| IHP PSP103 (10 cases: LV/HV, NMOS/PMOS, corners, 125 °C, `ng`) | same OSDI | ≤ 2e-13 | 1e-4 |
| sky130 diode, resistor, GP BJT | distilled from ngspice / formula | ≤ 6e-11 | 1e-6 |
| sky130 BSIM4 (12 cases) | bsim4v8 vs. built-in v4.5 | 5e-8 … 7e-7 | 2 % |
| gf180mcu BSIM4 (8 cases) | bsim4v8 vs. built-in v4.5/4.6 | 3e-4 … 8e-4 | 2 % (target 0.1 %) |
| IHP HBT VBIC (27 °C / −40 °C) | OSDI VBIC 1.3 vs. built-in VBIC | 7e-5 / 3.2e-3 | 2 % (flag > 1 %) |

R-3 ("sky130/gf180 BSIM4 v4.5 cards behave differently on `bsim4v8`") is retired for DC: the
difference is far below the gate (DISC-006).

## Findings that shaped the implementation

Several ngspice behaviours are neither documented nor obvious; each was measured and then locked in
by tests (DISC-004, DISC-007, IMPLEMENTATION_PLAN §7 notes 13–19): expression precedence and
IEEE handling, dynamic parameter scopes, the automatic `m` rule, `.include` inside subcircuits,
the ±1 nm / last-match bin rule, `scale` on R/C geometry, `w − 2·dw` for resistors.

## Open items carried forward

- Behavioural elements (value depends on node voltages) are flagged and skipped (DISC-005 a).
- Capacitor geometry formulas are not yet compared with ngspice (needs AC, phase 5).
- Catalogue (phase 4) must decide the library entry/corner/preamble per PDK; `tools/parse_pdks.py`
  contains the working configuration (`ENTRIES`, `DEPENDS`) as the starting point.
- Statistical switches (`sw_stat_mismatch`, `mc_mm_switch`) are plain parameters here; the
  catalogue sets them to 0 (nominal) via `defines`.
