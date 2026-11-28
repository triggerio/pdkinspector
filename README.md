# pdkInspector

Standalone Windows tool for inspecting the device compact models of semiconductor PDKs:
which effects a model covers, and its DC, RF, noise and linearity behaviour — without an external
circuit simulator, yet verified against one.

Status: **0.0.1 pre-release.** All functional phases (0-9), HICUM support (phase 11), PDK
version comparison (phase 12) and comparisons of devices across PDKs (phase 13) are implemented
and verified; voltage-dependent (behavioural) resistors and capacitors of the PDKs are simulated
like ngspice does (DISC-016). The release build (phase 10) works and passes its own self-test; a
clean-machine test, a manual GUI walk-through and the manual review of the effect rules are still
open (see [docs/validation/phase10.md](docs/validation/phase10.md)). The executables are not
signed, so Windows SmartScreen warns on first start. Accuracy against the reference simulators:
[docs/validation/0.0.1/summary.md](docs/validation/0.0.1/summary.md).

Licence: GPL-3.0-or-later. The bundled compact models (PSP 103, JUNCAP 200, VBIC, R3_CMC, HICUM,
BSIM4 and others) keep their own licences and require acknowledgement of their developers; see
[THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

## Using it

Unzip the release (`pdkinspector-<version>-win64.zip`, no installation, no Python needed) and run
`pdkinspector-gui.exe` (drop a PDK folder onto the window) or `pdkinspector.exe`:

```text
pdkinspector.exe --selftest                          # check the installation
pdkinspector.exe scan  C:\pdk\ihp-sg13g2              # model files, entry points, corners
pdkinspector.exe list  C:\pdk\ihp-sg13g2 --class mos
pdkinspector.exe effects LIB.lib -s mos_tt -d sg13_lv_nmos --prove   # which effects, proven by perturbation
pdkinspector.exe report  LIB.lib -s mos_tt -d sg13_lv_nmos -o device.html
pdkinspector.exe reference LIB.lib -s mos_tt -d sg13_lv_nmos -b mos.id_vgs -o deck.cir   # ngspice deck
pdkinspector.exe diff  C:\pdk\ihp-old C:\pdk\ihp-new -o versions.html   # compare two PDK versions
pdkinspector.exe compare C:\pdk\sky130A:sky130_fd_pr__nfet_01v8 C:\pdk\ihp-sg13g2 -p w=1 -p l=0.15 --normalise -o nmos.html
                                                     # devices of different PDKs side by side
```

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
uv run python -m tools.validation_report  # validation report (docs/validation/<version>)
uv run python -m tools.package            # release zip (PyInstaller, build/)
uv run pdkinspector osdi-info models/osdi/win_x64/psp103.osdi --params
uv run python models/build_models.py      # recompile models/va -> models/osdi (Docker)
uv run python -m tools.refsim.osdi_single # regenerate VACASK golden data (Docker)
```
