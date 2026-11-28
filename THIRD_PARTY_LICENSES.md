# Third-party components and licences

pdkInspector is licensed under GPL-3.0-or-later (see [LICENSE](LICENSE), SPEC decision D-5).
This file lists every third-party component that is part of the repository or of a release
(NFR-09). It is reviewed before each release. Licence texts that are not kept next to the
component are in [licenses/](licenses/) (shipped with every release).

## Compact model source code (`models/va/`) and the compiled libraries (`models/osdi/`)

The `.osdi` files are compiled from these sources without modification (only preprocessor
defines, see `models/osdi/manifest.json`). The sources ship with every release.

| Component | Path | Origin | Copyright | Licence |
|-----------|------|--------|-----------|---------|
| PSP 103.8.2 + JUNCAP 200.6.2 (QS and NQS) | `models/va/ihp/psp103/` | IHP SG13G2 PDK (`libs.tech/verilog-a/psp103`), as in IIC-OSIC-TOOLS 2026.10 | NXP Semiconductors, CEA-Leti, Delft University of Technology, Arizona State University | Si2 Compact Model Coalition in-code statement (in `releasenotesPSP103.8.2.txt`, reproduced below): free modification and redistribution; no charge for the code itself; acknowledgement in the product documentation; notice kept in source and reproduced with binaries |
| VBIC 1.3 (3T/4T/5T) | `models/va/ihp/vbic_1p3/` | IHP SG13G2 PDK | see `LICENSE.txt` | Educational Community License 2.0 |
| R3_CMC | `models/va/ihp/r3_cmc/` | IHP SG13G2 PDK | Silicon Integration Initiative, Inc. | Educational Community License 2.0 (`LICENSE.txt`) |
| mosvar 1.3.0 (PSP-based MOS varactor) | `models/va/ihp/mosvar/` | IHP SG13G2 PDK | Arizona State University, Freescale Semiconductor, Silicon Integration Initiative, Inc. | ASU/Si2 licence in the file header: free modification and redistribution; no charge for the code itself; acknowledgement in the product documentation (below); copyright notices kept |
| cap_cmomi, cap_cmomf | `models/va/ihp/cap_cmom*/` | IHP SG13G2 PDK | IHP PDK Authors | Apache-2.0 ([licenses/Apache-2.0.txt](licenses/Apache-2.0.txt)) |
| bsim4v8, diode, bjt (generated from ngspice-47 by "Verilog-A Distiller") | `models/va/vacask/spice/` | VACASK `devices/spice` (commit fb8cc20) | Árpád Bűrmen | AGPL-3.0-or-later (compatible with GPL-3.0 via §13) |
| HICUM/L2 v2.4.0 | `models/va/hicum/l2/` | TU Dresden HICUM group, via `dwarning/VA-Models` commit 739f167 (`code/hicum2/vacode`) | Michael Schroter | HICUM/L2 licence in the file header: free use, modification and redistribution; no charge for the model code itself; the copyright notice and conditions are kept, and Michael Schroter is acknowledged as the developer of the model (below) |
| HICUM/L0 v2.1.0 (CMC release) | `models/va/hicum/l0/` | Si2 CMC release, via `dwarning/VA-Models` commit 739f167 (`code/hicum0/vacode`) | Michael Schroter | Educational Community License 2.0 (`LICENSE.txt`, `NOTICE.txt`); `constants.h`/`discipline.h` are two-line include shims added by pdkInspector |
| `constants.vams`, `disciplines.vams` | `models/va/hicum/*/` | Accellera Verilog-AMS standard header files, via `dwarning/VA-Models` | Accellera | Accellera standard headers, freely redistributable |
| Analytic test devices | `models/test_va/` | pdkInspector | pdkInspector authors | GPL-3.0-or-later |

**Models under their own terms.** The compiled models are separate libraries that pdkInspector
loads at run time through the OSDI interface; each one stays under the licence of its source
listed above. The "no charge for the code itself" condition of PSP 103, mosvar and HICUM/L2 is
not a GPL-3.0 term: pdkInspector and its releases are distributed free of charge, and anyone who
redistributes those models has to observe that condition as well.

## PDK model data

| Component | Path | Origin | Copyright | Licence |
|-----------|------|--------|-----------|---------|
| Excerpt of the sky130 model files (`nfet_01v8`, `pfet_01v8` typical corner, mismatch files, `lod.spice`), unmodified | `tests/fixtures/sky130/`, `src/pdkinspector/selftest_data/sky130/` (the latter ships with every release for `--selftest`) | SkyWater sky130 PDK, as in IIC-OSIC-TOOLS 2026.10 | 2020 The SkyWater PDK Authors | Apache-2.0 (header in each file; [licenses/Apache-2.0.txt](licenses/Apache-2.0.txt)) |
| Device catalogues, effect sensitivities and reference-simulator results of PDK devices | `tests/golden/`, `docs/validation/`, `src/pdkinspector/selftest_data/golden/` | Produced by pdkInspector and ngspice/VACASK from the SkyWater sky130, GlobalFoundries gf180mcu and IHP SG13G2/SG13CMOS5L PDKs (all Apache-2.0) | pdkInspector authors | GPL-3.0-or-later; derived measurements, no PDK file content |

## Example data (`examples/`)

| Component | Path | Origin | Licence |
|-----------|------|--------|---------|
| HICUM/L2 example parameter set ("hicumL2V2p40") | `examples/hicum_demo/` | ngspice `examples/hicum2/model-card-examples.lib` (commit a80f6e3), HICUM group of TU Dresden | ngspice: modified BSD licence. The corners, the Nx scaling and the HICUM/L0 counterpart are pdkInspector additions (GPL-3.0-or-later). Not a process model. |

## Acknowledgements

* **PSP and JUNCAP**: the PSP 103 and JUNCAP 200 compact models were developed by NXP
  Semiconductors, Delft University of Technology and CEA (CEA-Leti), and before 2012 by NXP
  Semiconductors and Arizona State University.
* **mosvar**: the MOS varactor model was developed by Arizona State University, Freescale
  Semiconductor and the Silicon Integration Initiative (Si2).
* **HICUM**: the HICUM compact model (HICUM/L2 and HICUM/L0) was developed by Michael Schroter
  and his team (TU Dresden, UC San Diego); see
  <https://www.iee.et.tu-dresden.de/iee/eb/hic_new/hic_intro.html>.

### PSP 103 / JUNCAP 200 notice

Reproduced from `models/va/ihp/psp103/releasenotesPSP103.8.2.txt` as its condition 4 requires
for redistribution in binary form (the compiled `psp103.osdi` and `psp103_nqs.osdi`):

```text
                      Silicon Integration Initiative (Si2)
                    Compact Model Coalition In-Code Statement

  Software is distributed as is, completely without warranty or service support. The
  Commissariat a l'energie atomique et aux energies alternatives (CEA), NXP
  Semiconductors, and Delft University of Technology, along with their employees are
  not liable for the condition or performance of the software.

  NXP Semiconductors, Delft University of Technology, and CEA own the copyright and
  grant users a perpetual, irrevocable, worldwide, non-exclusive, royalty-free license
  with respect to the software as set forth below.

  NXP Semiconductors, Delft University of Technology, and CEA hereby disclaim all
  implied warranties.

  NXP Semiconductors, Delft University of Technology, and CEA grant the users the right
  to modify, copy, and redistribute the software and documentation, both within the
  user's organization and externally, subject to the following restrictions:

    1. The users agree not to charge for the NXP Semiconductors, Delft University of
       Technology, and CEA-developed code itself but may charge for additions,
       extensions, or support.

    2. In any product based on the software, the users agree to acknowledge NXP
       Semiconductors, Delft University of Technology, and CEA that developed the
       software. This acknowledgement shall appear in the product documentation.

    3. Redistributions to others of source code and documentation must retain the
       copyright notice, disclaimer, and list of conditions.

    4. Redistributions to others in binary form must reproduce the copyright notice,
       disclaimer, and list of conditions in the documentation and/or other materials
       provided with the distribution.

  CMC In-Code Statement Revision: 103.8.2 (PSP), 2022/06/21
                                  200.6.2 (JUNCAP), 2021/04/21
```

Copyright notice of the source (`psp103.va`): since 2015 PSP has been co-developed by NXP
Semiconductors and CEA-Leti, from 2012 until 2015 by NXP Semiconductors and Delft University of
Technology, each claiming undivided ownership and copyrights for their part; until and including
2011 by NXP Semiconductors and Arizona State University, NXP Semiconductors claiming undivided
ownership and copyrights for that part.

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
