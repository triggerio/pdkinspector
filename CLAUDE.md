# pdkInspector — notes for AI-assisted development

Spec, plan and verification plan: `docs/SPEC.md`, `docs/IMPLEMENTATION_PLAN.md` (§7 records
changes made during implementation), `docs/VERIFICATION.md`. Phase gates are hard.

## Commands

- `uv run pytest` — all tests (no Docker needed; compares against committed golden data)
- `uv run ruff check . && uv run ruff format --check . && uv run mypy` — must be clean (CI)
- `uv run python models/build_models.py` — recompile `models/va` → `models/osdi/{win_x64,linux_x64}`
  (Docker image `pdkinspector/osdi-build:2026.10`, built from `tools/osdi-build` on demand)
- `uv run python -m tools.refsim.osdi_single [case]` / `-m tools.refsim.ngspice_diode` —
  regenerate golden data in the IIC-OSIC-TOOLS container
- Netlist front-end: `uv run python -m tools.refsim.fetch_pdks` copies the PDK models to `.pdk/`
  (git-ignored; tests that need it skip without); golden data: `tools.refsim.ngspice_expr_golden`,
  `.ngspice_roundtrip [case ...]`, `.ngspice_bins_golden`; `uv run python -m tools.parse_pdks`
  surveys all PDKs; `uv run pdkinspector elaborate LIB -s SECTION -d SUBCKT -p w=1u --emit f.cir`
- Bench reference data: `uv run python -m tools.refsim.ngspice_bench` (container; golden in
  `tests/golden/bench`). GUI: `uv sync --extra gui`, then `uv run pdkinspector-gui [FOLDER]`.
- Effects: `uv run pdkinspector effects LIB -s SECTION -d DEVICE [--prove]`; rules in
  `core/effects/rules/*.yaml`. After changing a rule: `uv run python -m tools.effects_matrix`
  (refreezes `tests/golden/effects`, review the diff), `-m tools.effects_sensitivity` (VER-EFF-02;
  update `tests/golden/effects/ignored_parameters.yaml` only with a reason), `-m tools.effects_review`.
- Reports/export: `uv run pdkinspector report LIB -s SEC -d DEV -o dev.html`,
  `... reference LIB -s SEC -d DEV -b mos.id_vgs -o deck.cir` (ngspice deck). The golden bench data
  is produced by running exactly `reference_netlist`; `tools.refsim.ngspice_bench` regenerates it.
- HICUM: `level=8` → `hicum_l2`, `level=7` → `hicum_l0`; demo library `examples/hicum_demo`
  (no open PDK has a HICUM card); golden cases `hic_*` (ngspice), `hicum_*` (VACASK).
- PDK versions (phase 12): `uv run pdkinspector diff FOLDER_A FOLDER_B -o diff.html`;
  `core/versions.py`, `core/export/version_report.py`; test fixture `tests/versions_fixture.py`
- Comparisons (phase 13, D-8): one model, devices × one sweep with link rules
  (`core/compare.py`), open folders / counterparts / corner mapping (`core/workspace.py`),
  `uv run pdkinspector compare FOLDER:DEVICE FOLDER[:DEVICE] ... -o cmp.html`. A/B version plots
  are an ordinary comparison; do not add a separate comparison path.
- Scanner/catalogue: `uv run pdkinspector scan FOLDER`, `... list FOLDER --class mos --json`;
  `uv run python -m tools.catalog_golden` refreezes the device lists (review the diff first)

## Rules that are easy to get wrong

- OSDI DC evaluations must NOT set `CALC_REACT_JACOBIAN` (OpenVAF uses it to detect DC and pin
  `idt()` outputs). Use `OsdiInstance.DC_FLAGS` for solving, `AC_FLAGS`/`NOISE_FLAGS` at the
  solution for small-signal.
- Use `core.linalg.solve`/`Factorization` (equilibrated LU + refinement), not `np.linalg.solve`.
- VACASK lowercases identifiers; write netlist names in lower case.
- VACASK reference tolerances: `reltol=1e-10 vntol=1e-12 abstol=1e-14` (tighter does not converge).
- Every unexplained difference goes into `docs/validation/discrepancies.md` (DISC-nnn).
- Do not run downloaded executables on the host; use the tools inside the Docker image.
- On Windows, write text files with `encoding="utf-8"` (the default code page corrupts ω, §, …).
- ngspice semantics of the front-end are *measured*, not assumed (DISC-004, DISC-007): precedence,
  `m` rule, scopes, bin edges. Before changing `core/netlist/` re-run the golden comparisons.
- Effect rules: PyYAML reads `1e6` (no sign in the exponent) as a *string* (the loader converts
  perturbation values, write `1.0e+6` elsewhere); `is` is a Python keyword (the evaluator maps it);
  PSP103 cards use geometry families (`themuo`, `themul`, …): use `fam(x)` / `"~x"`.
- Thermal nodes declared `electrical` (HICUM `tnode`) must be listed in
  `osdi.library.ELECTRICAL_THERMAL_NODES`, or Newton damps temperature steps like voltages.
- Backslash escapes (newline, word boundary) inside Python source passed through shell heredocs
  get eaten; make such edits with the Edit/Write tools.
