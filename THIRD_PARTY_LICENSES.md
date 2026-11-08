# Third-party components and licences

pdkInspector is licensed under GPL-3.0-or-later (see [LICENSE](LICENSE), SPEC decision D-5).
This file lists every third-party component that is part of the repository or of a release
(NFR-09). It is reviewed before each release.

## Compact model source code (`models/va/`) and the compiled libraries (`models/osdi/`)

The `.osdi` files are compiled from these sources without modification (only preprocessor
defines, see `models/osdi/manifest.json`). The sources ship with every release.

| Component | Path | Origin | Copyright | Licence |
|-----------|------|--------|-----------|---------|
| PSP 103.8.2 + JUNCAP 200.6.2 (QS and NQS) | `models/va/ihp/psp103/` | IHP SG13G2 PDK (`libs.tech/verilog-a/psp103`), as in IIC-OSIC-TOOLS 2026.10 | NXP Semiconductors, CEA-Leti, TU Delft, Arizona State University | No licence text in the IHP copy. Redistributed by IHP under the PDK; terms to be confirmed (SPEC OQ-6) before the first public release. |
| VBIC 1.3 (3T/4T/5T) | `models/va/ihp/vbic_1p3/` | IHP SG13G2 PDK | see `LICENSE.txt` | Educational Community License 2.0 |
| R3_CMC | `models/va/ihp/r3_cmc/` | IHP SG13G2 PDK | Silicon Integration Initiative, Inc. | Educational Community License 2.0 (`LICENSE.txt`) |
| mosvar (PSP-based MOS varactor) | `models/va/ihp/mosvar/` | IHP SG13G2 PDK | Arizona State University, Si2 and others | Si2/ASU permissive licence in the file header |
| cap_cmomi, cap_cmomf | `models/va/ihp/cap_cmom*/` | IHP SG13G2 PDK | IHP PDK Authors | Apache-2.0 |
| bsim4v8, diode, bjt (generated from ngspice-47 by "Verilog-A Distiller") | `models/va/vacask/spice/` | VACASK `devices/spice` (commit fb8cc20) | Árpád Bűrmen | AGPL-3.0-or-later (compatible with GPL-3.0 via §13) |
| HICUM/L2 v2.4.0 | `models/va/hicum/l2/` | TU Dresden HICUM group, via `dwarning/VA-Models` commit 739f167 (`code/hicum2/vacode`) | Michael Schroter | HICUM/L2 licence in the file header: free use, modification and redistribution; no charge for the model code itself; the copyright notice and conditions are kept, and Michael Schroter is acknowledged as the developer of the model (below) |
| HICUM/L0 v2.1.0 (CMC release) | `models/va/hicum/l0/` | Si2 CMC release, via `dwarning/VA-Models` commit 739f167 (`code/hicum0/vacode`) | Michael Schroter | Educational Community License 2.0 (`LICENSE.txt`, `NOTICE.txt`); `constants.h`/`discipline.h` are two-line include shims added by pdkInspector |
| `constants.vams`, `disciplines.vams` | `models/va/hicum/*/` | Accellera Verilog-AMS standard header files, via `dwarning/VA-Models` | Accellera | Accellera standard headers, freely redistributable |
| Analytic test devices | `models/test_va/` | pdkInspector | pdkInspector authors | GPL-3.0-or-later |

## Example data (`examples/`)

| Component | Path | Origin | Licence |
|-----------|------|--------|---------|
| HICUM/L2 example parameter set ("hicumL2V2p40") | `examples/hicum_demo/` | ngspice `examples/hicum2/model-card-examples.lib` (commit a80f6e3), HICUM group of TU Dresden | ngspice: modified BSD licence. The corners, the Nx scaling and the HICUM/L0 counterpart are pdkInspector additions (GPL-3.0-or-later). Not a process model. |

### Acknowledgement

The HICUM compact model (HICUM/L2 and HICUM/L0) was developed by Michael Schroter and his team
(TU Dresden, UC San Diego); see <https://www.iee.et.tu-dresden.de/iee/eb/hic_new/hic_intro.html>.

## Interface header

| Component | Path | Origin | Licence |
|-----------|------|--------|---------|
| OSDI 0.5 C header | `src/pdkinspector/core/osdi/osdi_0_5.h` | OpenVAF-Reloaded commit dd05b5e (reference only; mirrored in `abi.py`) | part of OpenVAF-Reloaded (GPL-3.0) |

## Code linked into the compiled `.osdi` libraries

| Component | Licence |
|-----------|---------|
| `___chkstk_ms` from MinGW-w64 libgcc (stack probe) | GPL-3.0 with GCC Runtime Library Exception |
| Windows Universal C Runtime (`ucrtbase.dll`, imported, not shipped) | part of Windows |

## Python packages (runtime)

| Package | Licence |
|---------|---------|
| numpy | BSD-3-Clause |
| scipy | BSD-3-Clause |
| PyYAML | MIT |
| PySide6 (GUI) | LGPL-3.0 |
| pyqtgraph (GUI) | MIT |
| matplotlib (reports) | matplotlib licence (PSF-based) |

## Development tools (not shipped)

| Tool | Licence |
|------|---------|
| IIC-OSIC-TOOLS Docker image (ngspice, VACASK, Xyce, OpenVAF-Reloaded, PDKs) | various; Apache-2.0 for the image scripts |
| OpenVAF-Reloaded | GPL-3.0 |
| MinGW-w64 binutils/gcc (in `tools/osdi-build`) | GPL-3.0 / runtime exception |
| pytest, hypothesis, ruff, mypy, Jinja2 | MIT / MPL-2.0 / MIT / MIT / BSD-3-Clause |
