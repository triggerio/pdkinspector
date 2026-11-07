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
