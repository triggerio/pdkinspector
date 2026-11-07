# pdkInspector

Standalone Windows tool for inspecting the device compact models of semiconductor PDKs:
which effects a model covers, and its DC, RF, noise and linearity behaviour — without an external
circuit simulator, yet verified against one.

Status: Phase 1 complete (OSDI model loading verified against VACASK and ngspice, see
[docs/validation/phase0-1.md](docs/validation/phase0-1.md)). Licence: GPL-3.0-or-later.

| Document | Content |
|----------|---------|
| [docs/SPEC.md](docs/SPEC.md) | What the tool does: scope, requirements, metric definitions |
| [docs/IMPLEMENTATION_PLAN.md](docs/IMPLEMENTATION_PLAN.md) | Architecture, technical design, phases with gates, risks |
| [docs/VERIFICATION.md](docs/VERIFICATION.md) | How correctness is proven: test methods, tolerances, reference data, validation report |
| [pdkInspector.txt](pdkInspector.txt) | Original first draft |

## Development setup

Requirements: Windows 10/11, [uv](https://docs.astral.sh/uv/), Docker Desktop with the image
`hpretl/iic-osic-tools:2026.10` (only for compiling models and generating reference data).

```powershell
uv sync                                   # Python 3.12 environment
uv run pytest                             # unit tests + comparisons against committed golden data
uv run pdkinspector osdi-info models/osdi/win_x64/psp103.osdi --params
uv run python models/build_models.py      # recompile models/va -> models/osdi (Docker)
uv run python -m tools.refsim.osdi_single # regenerate VACASK golden data (Docker)
```
