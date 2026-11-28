# pdkInspector — Implementation Plan

| | |
|---|---|
| Status | Draft v0.1 |
| Date | 2026-11-07 |
| Related | [SPEC.md](SPEC.md), [VERIFICATION.md](VERIFICATION.md) |

---

## 1. Architecture overview

```
                 ┌──────────────────────── GUI (PySide6 + pyqtgraph) ────────────────────────┐
                 │ device tree │ plot tabs │ settings panel │ effects / OP / diagnostics │ export │
                 └───────┬───────────────────────────┬──────────────────────────────┬─────────┘
                         │                           │                              │
                ┌────────▼────────┐        ┌─────────▼─────────┐          ┌─────────▼────────┐
                │ scan + catalog  │        │ test benches +    │          │ effects engine   │
                │ (files, devices,│        │ metrics (fT, NF,  │          │ (YAML rules)     │
                │  corners)       │        │ IP3, Vth, …)      │          └─────────┬────────┘
                └────────┬────────┘        └─────────┬─────────┘                    │
                         │                           │                              │
                ┌────────▼───────────────────────────▼──────────────────────────────▼────────┐
                │ netlist front-end: lexer → parser → expression evaluator → elaborator      │
                │ (.lib/.include, .param/.func, .if, subckt, binning, m/nf, model mapping)    │
                └────────────────────────────────────┬────────────────────────────────────────┘
                                                     │ flat circuit (elements + parameters)
                ┌────────────────────────────────────▼────────────────────────────────────────┐
                │ circuit engine (MNA)                                                        │
                │  analyses: OP · DC sweep · AC · noise · Taylor · HB (1-tone, 2-tone)         │
                └────────────────────────────────────┬────────────────────────────────────────┘
                                                     │ ctypes
                ┌────────────────────────────────────▼────────────────────────────────────────┐
                │ OSDI loader → compiled models (*.osdi = DLL): bsim4v8, psp103(_nqs),        │
                │ vbic_1p3(_4t/_5t), r3_cmc, diode, bjt, mosvar, cap_cmom*, test devices      │
                └─────────────────────────────────────────────────────────────────────────────┘

  Development only:  tools/refsim  ──docker──▶  IIC-OSIC-TOOLS 2026.10 (ngspice, VACASK, Xyce)
                                               → golden reference data in tests/golden/
```

Design rules:

1. **One engine for everything.** Every characteristic is a small circuit (device + wrapper + test
   bench) solved by the same MNA engine. No per-device formulas. This is what makes linearity, noise,
   self-heating and wrapper parasitics work without special cases.
2. **Model code is never re-implemented.** Only OSDI libraries compiled from official Verilog-A.
3. **The core has no GUI dependency.** The core is a Python package with a CLI, used by the GUI, the tests and the validation report generator alike.
4. **Every result object carries its provenance:** settings, model hashes, tool version.

## 2. Technology choices

| Concern | Choice | Reason |
|---------|--------|--------|
| Language | Python 3.12 (installed via `uv`) | Fast development, numpy/scipy; matrices are small (≤ ~1000 unknowns), so dense linear algebra is fast enough. |
| Numerics | numpy, scipy (`linalg`, `fft`, `optimize`) | Standard, well tested. |
| Model ABI | `ctypes` against OSDI | No compiler needed at runtime. If call overhead becomes a bottleneck: move the inner evaluation loop to a small C/Rust extension (see risk R-6). |
| Model compiler | OpenVAF-Reloaded of the reference image (`osdi_0.5_20260820-26-gdd05b5e`), cross-compiling Windows DLLs inside Docker (`tools/osdi-build`, see §7) | The same compiler binary produces the Windows libraries and the Linux libraries used by the reference simulators: bit-comparable model code on both sides. |
| GUI | PySide6 (LGPL) + pyqtgraph (MIT) | Native look, fast interactive plots. |
| Static export plots | matplotlib | Publication-quality PNG/SVG for HTML reports. |
| Netlist parsing | Hand-written lexer + recursive-descent / Pratt parser for expressions | SPICE dialects are not context-free enough for generators; error messages with line numbers. |
| Config / rules | YAML (`ruamel.yaml` or `pyyaml`) | Human-reviewable effect rules and test-bench definitions. |
| Tests | pytest, hypothesis, pytest-benchmark | Unit, property-based and performance tests. |
| Quality | ruff (lint + format), mypy (strict for `core/`) | |
| Packaging | PyInstaller one-folder build, zipped. Nuitka as fallback. | |
| CI | GitHub Actions, `windows-latest`: lint, type check, tests against stored golden data, build | Docker image is 17 GB; reference data is regenerated locally, not in CI. |

## 3. Repository layout

```
pdkinspector/
├─ src/pdkinspector/
│  ├─ core/
│  │  ├─ scan/            folder walker, file sniffing, PDK layout detection, cache
│  │  ├─ netlist/
│  │  │  ├─ lexer.py      lines, continuation, comments, tokens with source positions
│  │  │  ├─ expr.py       expression parser + evaluator (+ ngspice function library)
│  │  │  ├─ parser.py     statements → AST (dialect: ngspice)
│  │  │  ├─ library.py    .lib/.include resolution, section selection (corners)
│  │  │  ├─ elaborate.py  parameter scoping, .if, subckt expansion, m/nf, binning
│  │  │  └─ modelmap.py   netlist model type/level → OSDI model + parameter mapping
│  │  ├─ catalog/         device discovery, classification, terminal roles, overrides
│  │  ├─ osdi/
│  │  │  ├─ abi.py        ctypes structs for the OSDI descriptor (versioned)
│  │  │  ├─ library.py    load DLL, read descriptors, parameter tables
│  │  │  └─ instance.py   model/instance memory, setup, eval, load residual/Jacobian/noise
│  │  ├─ circuit/
│  │  │  ├─ elements.py   R, C, L, V, I, VCVS, VCCS, port, ideal bias tee
│  │  │  ├─ mna.py        unknown numbering, node collapsing, assembly of f, q, G, C
│  │  │  └─ build.py      elaborated netlist + test bench → Circuit
│  │  ├─ analysis/
│  │  │  ├─ op.py         Newton + limiting + gmin/source stepping
│  │  │  ├─ dc.py         sweeps with continuation
│  │  │  ├─ ac.py         (G + jωC) solves, two-port extraction
│  │  │  ├─ noise.py      adjoint noise, correlation matrices
│  │  │  ├─ taylor.py     higher-order derivatives, weakly nonlinear metrics
│  │  │  └─ hb.py         harmonic balance (APFT / FFT), power continuation
│  │  ├─ twoport.py       Y/Z/S/H/ABCD conversions, U, MAG/MSG, K, noise parameters
│  │  ├─ testbench/       mos.py, bjt.py, res.py, cap.py + YAML definitions
│  │  ├─ metrics/         ft.py, fmax.py, vth.py, early.py, ip3.py, p1db.py, nf.py
│  │  ├─ effects/         engine.py, rules/{bsim4,psp103,vbic,r3_cmc,diode}.yaml
│  │  ├─ results.py       result objects with provenance
│  │  └─ export/          csv.py, image.py, report_html.py, json.py, refnetlist.py
│  ├─ app/                GUI (PySide6): main window, models, views, workers
│  └─ cli.py              `pdkinspector scan|list|run|report|selftest`
├─ models/
│  ├─ va/                 Verilog-A sources (pinned copies, with licences)
│  ├─ test_va/            analytic test devices (polynomial, exponential, nonlinear C, …)
│  ├─ osdi/               win_x64/*.osdi (committed), linux_x64/*.osdi (reference side), manifest.json
│  └─ build_models.py     compile both targets in Docker (tools/osdi-build)
├─ tools/osdi-build/      Docker image: reference image + MinGW-w64 linker shim for Windows DLLs
├─ tools/refsim/          reference simulation harness (Docker), case generators, raw-file reader
├─ tests/
│  ├─ unit/  integration/  golden/  fixtures/ (small PDK excerpts, Apache-2.0)
├─ docs/                  SPEC.md, IMPLEMENTATION_PLAN.md, VERIFICATION.md, validation/
└─ pyproject.toml
```

## 4. Key technical designs

### 4.1 OSDI loader

- Read `OSDI_VERSION_MAJOR/MINOR`, `OSDI_NUM_DESCRIPTORS`, `OSDI_DESCRIPTORS` from the DLL. Refuse
  unknown major versions with a clear message.
- Build ctypes structures from the OSDI header of the pinned OpenVAF-Reloaded version. Use the
  ngspice (`src/spicelib/devices/osdi/`) and VACASK sources as reference implementations of the
  simulator side.
- Per descriptor, expose: parameter table (names, aliases, units, model vs. instance, type), op-vars,
  nodes and terminals, Jacobian entry list (resistive/reactive flags), collapsible node pairs, noise
  sources, state count, instance/model memory sizes and offsets.
- Model and instance memory are numpy byte buffers. Parameters are written through the descriptor's
  `access()` function. The Jacobian pointers inside the instance point into a per-instance dense
  numpy array; assembly scatters it into the global matrix.
- Call sequence: `setup_model` → `setup_instance(temperature, connected terminals)` → handle collapsed
  nodes → per Newton iteration `eval(flags)` → `load_residual_resist/react`,
  `load_jacobian_resist/react`; for noise `load_noise(freq)`.
- Limiting (`$limit`, pnjlim/fetlim): support `ENABLE_LIM`/`INIT_LIM` and `prev_solve`; feed limited
  RHS corrections (`load_limit_rhs_*`) into Newton.
- Error propagation: model `$error`/`$finish`/`$warning` messages surface in diagnostics.

### 4.2 Circuit engine (MNA)

- Unknowns: node voltages, branch currents of voltage sources/inductors, OSDI internal nodes
  (including thermal and NQS nodes). Typical size: 5–40.
- Equations in charge form: **f(x) + d/dt q(x) + u(t) = 0**. Resistive part f with Jacobian G,
  reactive part q with Jacobian C — exactly what OSDI provides.
- Dense matrices (numpy). LU with partial pivoting. Condition-number check with a diagnostic.
- Tolerances default tighter than SPICE: reltol 1e-6, vntol 1e-9 V, abstol 1e-15 A (configurable;
  the validation harness uses identical settings in the reference simulators).
- gmin: a configurable shunt conductance (default 1e-12 S, like ngspice) applied where ngspice
  applies it. It can be set to 0 for validation against VACASK.

### 4.3 Operating point and DC sweeps

1. Newton–Raphson with OSDI limiting and step damping (max ΔV per iteration).
2. On failure: gmin stepping (1e-3 → target), then source stepping (0 → 100 %), then pseudo-transient.
3. Sweeps: continuation from the previous point with linear extrapolation as the initial guess, with
   adaptive step halving when Newton fails.
4. Convergence: residual and update criteria both satisfied.

### 4.4 Small-signal AC and two-ports

- At the operating point, solve (G + jωC)·x = b for each frequency.
- Two-port Y directly: excite port 1 and port 2 with unit AC voltage while the other is AC-shorted;
  bias via ideal DC sources (ideal bias tees). Convert Y → Z/S/H/ABCD (`twoport.py`). For the device
  configurations common-source / common-emitter, the terminals are mapped by the test bench.
- Derived: |h21|, U (Mason), MAG/MSG, K, fT and fmax extraction (SPEC §4.5).

### 4.5 Noise

- OSDI noise sources (white and flicker; frequency-dependent PSD via `load_noise`) between node pairs.
  Correlated noise in models (e.g. PSP induced gate noise) is implemented in Verilog-A through
  internal nodes; it appears correlated at the terminals automatically.
- Adjoint method: one transposed solve per output per frequency gives transfer functions from all
  sources.
- Two-port noise: short-circuit noise current correlation matrix C_Y at the two ports → chain
  representation C_A → NFmin, Rn, Yopt (Hillbrand–Russer). NF(Ys) for any source admittance.

### 4.6 Weakly nonlinear (Taylor) analysis

- Goal: ∂ⁿI_k/∂V_j… and ∂ⁿQ_k/∂V_j… up to n = 3 at the operating point, w.r.t. controlling terminal
  voltages, with and without the thermal node frozen.
- OSDI returns the exact first derivatives (Jacobian). 2nd and 3rd order come from **central finite
  differences of the Jacobian** (one order of differentiation less than differencing currents) with
  Richardson extrapolation and automatic step selection. Cross-check: local Chebyshev fit of the
  Jacobian over a ±5·Vt window.
- The derivatives are taken of the full circuit response at the device terminals (wrapper included),
  using the "frozen thermal node" option for RF-relevant numbers.
- Outputs: gm, gm2, gm3, gds…, cross terms (e.g. ∂³Id/∂Vgs²∂Vds), HD2/HD3/IM3 at a given amplitude,
  VIP2/VIP3 / A_IIP3 vs. bias.

### 4.7 Harmonic balance

- Unknowns: Fourier coefficients of every circuit unknown at the spectral frequencies.
- Spectrum: single tone k·f1, k = 0…K. Two tone: m·f1 + n·f2 with |m| + |n| ≤ Q (diamond) plus the
  single-tone harmonics up to K (hybrid truncation, the same scheme as VACASK, to make comparisons
  1:1).
- Two-tone frequency handling by **artificial frequency mapping**: the nonlinear evaluation in the time
  domain is memoryless (OSDI is evaluated per time point; all dynamics are in q(x) and handled with the
  true frequencies in the frequency domain). The 2-D spectrum is mapped onto a 1-D harmonic grid for
  the FFT. This is valid because OSDI models contain no `absdelay`/`idt`. Models that do contain
  them are detected and rejected for HB.
- Residual: F(X) = Γ f(Γ⁻¹X) + jΩ Γ q(Γ⁻¹X) + Y_lin X + U = 0. Jacobian assembled from conversion matrices of G(t) and C(t) samples (FFT of the Jacobian samples).
  Oversampling factor ≥ 4 against aliasing.
- Sizes: (nodes ≈ 30) × (spectral lines ≈ 25) × 2 ≈ 1500 real unknowns → dense LU ≈ tens of ms. If
  needed: block-diagonal preconditioned GMRES (scipy).
- Robustness: initial guess from DC + AC (small-signal) solution; input-power continuation with
  adaptive steps; reuse of the previous power point.
- Test-bench layer: source/load impedances (frequency-dependent, at f0 and at harmonics/IM
  products — default: the same impedance at all frequencies, configurable), bias networks (ideal or
  RF-choke/DC-block), constant-voltage vs. constant-current bias.
- Outputs: phasors at all spectral lines → Pout(f), harmonics in dBc, IM products, gain, compression,
  AM-PM; IIP3/OIP3/IIP2 via slope-checked extrapolation; P1dB.

### 4.8 Netlist front-end

- **Lexer:** joins `+` continuation lines, strips `*` and `$`/`;` comments correctly (not inside
  expressions), lowercases identifiers, keeps source positions for diagnostics.
- **Expressions:** Pratt parser; ngspice operator precedence including `? :`, `&&`, `||`, `!`, `**`/`^`
  semantics as in ngspice; engineering suffixes (`meg`, `mil`, …); unit tails ignored like ngspice.
- **Library resolution:** `.lib file section` builds a section index per file; corners = sections
  reachable from the PDK's corner files (e.g. IHP `cornerMOSlv.lib` → `mos_tt/ss/ff/sf/fs`, sky130
  `sky130.lib.spice` → `tt/ss/ff/sf/fs/ll/hh/hl/lh`).
- **Elaboration:** lexical parameter scopes (global → library → subcircuit → instance), lazy evaluation
  with cycle detection, `.if` evaluation per instance, subcircuit expansion with hierarchical names,
  `m` propagation, binning (select model card by L and W of the instance with ngspice's boundary rules),
  `.option scale` handling.
- **Model mapping:** `modelmap.py` holds per model: OSDI file, terminal order, parameter rename table,
  parameters to drop (with a diagnostic), and version handling (e.g. BSIM4 `version`).
- **Debug output:** `pdkinspector elaborate <device> --corner tt --emit flat.cir` writes the flat netlist
  with all parameters resolved. This is used for verification (VER-PARSE-03).
- **Dialect-neutral from the start (decision D-2):** the ngspice parser produces a dialect-neutral
  intermediate representation (libraries/sections, parameter scopes, subcircuit masters, model cards
  and model groups, instances, conditional blocks, expressions as ASTs). Elaboration, binning and model
  mapping work only on that representation. The Spectre front-end later adds only a lexer, parser
  and expression-function table. Spectre differences to plan for: case-sensitive names,
  `simulator lang=spice|spectre` switching inside one file, `inline subckt`, `section`/`library`,
  `parameters` statements, binned `model` groups (`model name bsim4 { 1: … 2: … }`), `if` statements
  inside subcircuits, `paramset`, and different default scaling of some instance parameters.

### 4.9 Catalogue and classification

- Candidates: subcircuits not instantiated by other subcircuits of the library + standalone model cards.
- Class from content: the dominant compact-model instance inside (PSP/BSIM → MOS, VBIC/GP → BJT,
  R3/`r` → resistor, `c`/MIM/MOM → capacitor). Fallback to name heuristics, then "other".
- Terminal roles: match the inner device's terminals through the wrapper to the subcircuit pins.
- Geometry parameters and limits: from the subcircuit parameter list and model bins; PDK-specific
  overrides in `catalog/pdk_hints/*.yaml`.

### 4.10 Effects engine

Rule format (example):

```yaml
model: vbic_1p3
effects:
  - id: self_heating
    category: thermal
    label: Self-heating
    modelled_if: "rth > 0 and selft != 0"     # elaborated parameter values
    evidence: [rth, cth, selft]
    perturb: {set: {rth: 0}, expect_change: [ic_dc_highpower], expect_same: [ic_dc_lowpower]}
  - id: avalanche
    category: breakdown
    modelled_if: "avc1 > 0 and avc2 > 0"
    evidence: [avc1, avc2]
    perturb: {set: {avc1: 0}, expect_change: [ib_vcb_high]}
```

The `perturb` section is executed by the verification suite (VER-EFF-01) and optionally in the GUI
("prove it" button).

### 4.11 GUI

- Model/view: Qt models wrap the core catalogue and results; core calls run in a `QThreadPool` worker
  with cancellation tokens.
- Debounced recomputation (300 ms) on setting changes; results cached by a settings hash.
- Plot widgets: pyqtgraph with SI-unit axes, cursors, pinned curves, reference overlay.
- Comparisons (phase 13, D-8): one live comparison (devices × sweep) drawn by the same plot code;
  the run key of the result cache includes the comparison, so history entries are comparisons too.
- Settings persisted with `QSettings` (recent folders, window layout, defaults).

## 5. Phases

Effort estimates are for one developer working with an AI assistant, full time. Every phase ends
with a **gate**: its acceptance criteria (with verification IDs from [VERIFICATION.md](VERIFICATION.md))
must pass before the next phase depends on it.

### Phase 0 — Foundations (≈ 1 week)

| Task | Detail |
|------|--------|
| P0-1 | `uv init`, Python 3.12, `pyproject.toml`, ruff, mypy, pytest, pre-commit. |
| P0-2 | GitHub Actions on `windows-latest`: lint, type check, unit tests. |
| P0-3 | `tools/refsim`: PowerShell/Python runner that starts `hpretl/iic-osic-tools:2026.10` (`docker run --rm -v <repo>:/work`), runs a netlist in ngspice / VACASK / Xyce, converts output (raw files) to CSV + `meta.json` (simulator versions, PDK `versions.txt`, file hashes, options). |
| P0-4 | Reference case generators (Python) for test benches; first cases: single-device OSDI checks in VACASK, diode I–V in ngspice. |
| P0-5 | Windows `.osdi` via cross-compilation in Docker with the image's OpenVAF-Reloaded; `models/build_models.py`. |
| P0-6 | `LICENSE` file (GPL-3.0-or-later, SPEC D-5), `THIRD_PARTY_LICENSES.md` inventory (model sources, compiler, Python packages), SPDX headers. |

**Gate:** CI green; `refsim` produces golden data for the diode template from both simulators;
OpenVAF-Reloaded on Windows compiles `resistor.va` and `diode.va`.

### Phase 1 — OSDI feasibility spike (≈ 1.5 weeks) — GO/NO-GO

| Task | Detail |
|------|--------|
| P1-1 | ctypes ABI for the pinned OSDI version; descriptor dump tool (`pdkinspector osdi-info file.osdi`). |
| P1-2 | Compile `resistor, diode, bsim4v8, psp103, psp103_nqs, vbic_1p3(_4t/_5t), r3_cmc` to Windows `.osdi`. |
| P1-3 | Evaluate a single model instance at given terminal voltages (no circuit): currents, charges, Jacobians, op-vars, noise PSDs. |
| P1-4 | Reference: same instance and parameters as a VACASK netlist with ideal voltage sources at every terminal (`op` + `dcinc`/`ac` at low f for derivatives). |

**Gate (GO):** VER-OSDI-01…04 pass for PSP103 and VBIC at ≥ 50 bias points each. **NO-GO actions:** if the
Windows compiler path fails → evaluate WSL-built DLLs via MinGW cross-compilation; if the ABI is unstable →
pin the OpenVAF version and vendor the header.

### Phase 2 — Circuit engine: OP, DC, AC (≈ 2 weeks)

| Task | Detail |
|------|--------|
| P2-1 | Elements R, C, L, V, I, VCVS, VCCS; MNA assembly with OSDI devices, internal nodes, node collapsing. |
| P2-2 | OP solver with limiting, damping, gmin/source stepping; DC sweeps with continuation. |
| P2-3 | Temperature handling (global, per instance `dtemp`), `tnom`. |
| P2-4 | AC analysis and two-port extraction; `twoport.py` conversions. |
| P2-5 | Programmatic circuit builder API (used by test benches before the parser exists). |

**Gate:** VER-UNIT-LIN-*, VER-UNIT-2P-*, VER-REF-DC/AC for hand-written PSP and VBIC circuits vs. VACASK.

### Phase 3 — Netlist front-end, ngspice dialect (≈ 3 weeks)

| Task | Detail |
|------|--------|
| P3-1 | Lexer and expression evaluator incl. ngspice function library; property tests. |
| P3-2 | Parser: elements, `.subckt`, `.model`, `.param`, `.func`, `.lib`, `.include`, `.if`, `.option`. |
| P3-3 | Elaborator: scopes, `.if`, subckt expansion, `m`/`nf`, binning, statistics → nominal. |
| P3-4 | Model mapping incl. VBIC level-9 → VBIC 1.3 parameter table, BSIM4 level 54 → bsim4v8. |
| P3-5 | Diagnostics model and `elaborate --emit` debug output. |
| P3-6 | Run the full parse/elaborate over sky130A, gf180mcuD, ihp-sg13g2 in the container mount; fix every diagnostic or document it as unsupported. |

**Gate:** VER-PARSE-01…05.

### Phase 4 — Scanner and catalogue (≈ 1 week)

| Task | Detail |
|------|--------|
| P4-1 | Folder walker with depth limit, size limits, cancellation, cache. |
| P4-2 | PDK layout detection and entry-point proposal. |
| P4-3 | Device discovery, classification, terminal roles, corner list, overrides. |

**Gate:** VER-CAT-01…03; scan performance NFR-02.

### Phase 5 — Test benches, metrics, first GUI (≈ 3 weeks)

| Task | Detail |
|------|--------|
| P5-1 | Test-bench framework (YAML definitions + Python hooks). MOS, BJT, R, C DC/AC test benches from SPEC §4.5. |
| P5-2 | Metrics: Vth (2 methods), gm/Id, Early voltage, fT, fmax, MAG, Q, voltage/temperature coefficients. |
| P5-3 | GUI shell: device tree, settings panel, plot tabs, operating-point table, diagnostics, worker threads. |
| P5-4 | Export: CSV, PNG/SVG, JSON. |
| P5-5 | Reference overlay mode (loads golden data if present). |

**Gate:** VER-REF-DC/AC for the device matrix (VERIFICATION §5), VER-SELF-01…06, a usable MVP
(internal release 0.1).

### Phase 6 — Noise (≈ 1.5 weeks)

| Task | Detail |
|------|--------|
| P6-1 | Noise analysis (adjoint), source contribution table. |
| P6-2 | Two-port noise correlation and NFmin/Rn/Yopt; NF(Ys). |
| P6-3 | Flicker corner, noise test benches for all classes. |

**Gate:** VER-UNIT-NOISE-*, VER-REF-NOISE, VER-SELF-07…09.

### Phase 7 — Linearity (≈ 3.5 weeks)

| Task | Detail |
|------|--------|
| P7-1 | Taylor analysis with Richardson-extrapolated FD of Jacobians; frozen-thermal option. |
| P7-2 | HB single tone: spectrum, APFT/FFT, residual and Jacobian assembly, Newton, power continuation. |
| P7-3 | HB two tone: hybrid truncation, frequency mapping, IM product bookkeeping. |
| P7-4 | Linearity test benches (impedances, bias modes) and metrics (HDn, IM3, IIP3/OIP3, IIP2, P1dB, AM-PM). |
| P7-5 | GUI views for linearity; slope-check indicators. |

**Gate:** VER-UNIT-NL-*, VER-REF-HB, VER-SELF-10…14.

### Phase 8 — Effects inspection (≈ 1.5 weeks)

| Task | Detail |
|------|--------|
| P8-1 | Rule engine and rule files for bsim4v8, psp103, vbic_1p3, r3_cmc, diode, bjt. |
| P8-2 | Effects panel with evidence; "prove it" perturbation action. |

**Gate:** VER-EFF-01…03.

### Phase 9 — Comparison and reports (≈ 1 week)

| Task | Detail |
|------|--------|
| P9-1 | Overlays for corners/temperatures/geometries, pinned curves, model-vs-model and PDK-vs-PDK. |
| P9-2 | HTML device report; reference netlist export (ngspice; VACASK for HB). |

**Gate:** VER-EXP-01…03.

### Phase 10 — Packaging and release 1.0 (≈ 1 week)

| Task | Detail |
|------|--------|
| P10-1 | PyInstaller build with bundled `.osdi` files and licences; versioned zip. |
| P10-2 | `pdkinspector.exe --selftest` (bundled analytic tests + small golden subset). |
| P10-3 | Clean-machine test in Windows Sandbox. |
| P10-4 | Generate and publish the validation report (VERIFICATION §7). |

**Gate:** VER-PKG-01…02, full validation report without unexplained failures.

**Total v1: ≈ 20 weeks.** The MVP (phases 0–5) is ≈ 11.5 weeks.

### Phase 11 — HICUM, markers and history (2026-11-08, D-6)

| Task | Detail |
|------|--------|
| P11-1 | HICUM/L2 v2.4.0 and HICUM/L0 v2.1.0 Verilog-A compiled to OSDI; ngspice `level=8` / `level=7` mapping (3/4/5 terminals, polarity). |
| P11-2 | Demonstration library `examples/hicum_demo` (ngspice's HICUM/L2 example card, corners, Nx scaling, an L0 counterpart). |
| P11-3 | Golden data: single device vs. VACASK (DC, AC, noise), benches vs. ngspice's built-in HICUM/L2, HB vs. VACASK. |
| P11-4 | Effect rules `hicum_l2.yaml`, `hicum_l0.yaml` (proofs, sensitivity sweep, source review). |
| P11-5 | Comparison with another device of the same class (FR-CMP-02, FR-CAT-05). |
| P11-6 | GUI: taller plots, markers and delta markers (FR-GUI-02), result history (FR-GUI-06). |

**Gate:** VER-OSDI-01/03 for `hicum_l2`, `hicum_l2_sh`, `hicum_l0`; VER-REF-DC/AC/NOISE for the
`hic_*` cases; VER-REF-HB for `hicum_*`; VER-EFF-01…03 for the two demo targets; VER-HIC-01…03 and
VER-GUI-05/06 (VERIFICATION §3.12); full suite, ruff, mypy clean.

### Phase 12 — PDK version comparison (2026-11-09, D-7)

| Task | Detail |
|------|--------|
| P12-1 | `core/versions.py`: load a folder as a PDK version, pair libraries / corners / devices, canonical form of the elaborated netlist, file / model / electrical levels of the version diff. |
| P12-2 | `core/export/version_report.py`: self-contained HTML summary; CLI `pdkinspector diff A B -o diff.html`. |
| P12-3 | GUI: "Compare with PDK version..." (folder B), "Show version B" with Δ plots and Δ scalars, tree badges, "Versions" tab with the summary table and the HTML export. |
| P12-4 | Generated A/B fixture and tests (VERIFICATION §3.13). |

**Gate:** VER-PDKV-01…06; full suite, ruff, mypy clean.

### Phase 13 — One comparison model, devices of different PDKs (2026-11-09, D-8)

| Task | Detail |
|------|--------|
| P13-1 | `core/workspace.py`: several open folders (`PdkFolder`, formerly `versions.PdkVersion`), the version relation, library pairing, counterparts across PDKs (class, polarity, supply, name; user's choice), corner mapping. |
| P13-2 | `core/compare.py`: `Subject` × `Condition` sweep, `Link` (geometry, bias, normalisation), `resolve` / `run_all` / `merge` / `run_comparison`, one Δ implementation (`merge_results`); replaces `Variant`, `run_variants`, `versions.ab_result` / `run_ab`. |
| P13-3 | `core/export/compare_report.py` and `pdkinspector compare`. |
| P13-4 | GUI: several folders in the tree, live "Compare" panel (devices table, sweep, link, Δ, pins, report) replacing the former modes and the "PDK version B" box; version badges on both folders. |
| P13-5 | Tests VER-CMP-01…06; the version, comparison and GUI tests ported to the new API. |

**Gate:** VER-CMP-01…06 and the unchanged VER-PDKV-01…06; full suite, ruff, mypy clean.

### Phase 14+ — Extensions (backlog, in suggested order)

1. Spectre dialect (D-2), ≈ 3 weeks, verified per VERIFICATION §3.11.
2. Varactors, diodes, inductors, transmission lines, taps.
3. Mismatch and Monte Carlo (σ bands on plots).
4. Measurement data overlay (CSV, Touchstone `.s2p`).
5. HICUM model cards of a real process → VBIC-vs-HICUM comparison of the same transistor (the
   models are in since phase 11; the open PDKs have no HICUM card).
6. Mextram, BSIM-CMG, BSIM-SOI, BSIM-BULK (`bsimbulk106` already exists in VACASK).
7. HSPICE dialect.
8. Runtime compilation of PDK-supplied Verilog-A (bundled OpenVAF-Reloaded).

### Open defects (noted for later)

- ~~**D-1 (2026-11-09) Device-report plots show no text.**~~ Fixed in phase 12: `svg_of`
  writes text as `<text>` elements (`svg.fonttype = "none"`) instead of glyph shapes reused
  through `<use href>`; `test_report_plots_keep_their_text` checks axis and legend labels.
  The release build in `build/dist` predates both fixes: rebuild before re-checking.

## 6. Risks

| ID | Risk | Likelihood | Impact | Mitigation |
|----|------|-----------|--------|------------|
| R-1 | No usable Windows build of OpenVAF-Reloaded at the pinned version | Medium | High | Phase 0/1 checks it first; fallback: cross-compile in Linux (MinGW target) or build from source on Windows. |
| R-2 | OSDI ABI changes between versions | Medium | Medium | Pin compiler version; versioned ctypes structs; ABI tests (VER-OSDI-*). |
| R-3 | sky130/gf180 BSIM4 v4.5 cards behave differently on `bsim4v8` than in ngspice's built-in BSIM4 | Medium | Medium | Measure early (Phase 3 gate) against ngspice built-in; document; if needed implement version switches in the mapping. |
| R-4 | ngspice dialect corner cases in PDKs (expression semantics, binning edges) | High | Medium | Run the full PDKs through the parser early; compare elaborated parameters and round-trip results (VER-PARSE-*). |
| R-5 | HB convergence at high drive / strong compression | Medium | Medium | Power continuation, damping, fall back to transient-based initial guess; report non-convergence instead of showing wrong numbers. |
| R-6 | Python call overhead for HB (many OSDI evaluations) | Medium | Low | Measure in Phase 1; batch evaluations; C/Rust inner loop if NFR-03 is missed. |
| R-7 | Licensing: `bsim4v8.va`, `diode.va`, `bjt.va` (VACASK) are AGPL-3.0-or-later; PSP licence terms unconfirmed; OpenVAF-Reloaded is GPL-3.0 | Certain (AGPL found) | Medium | Resolved for AGPL by choosing GPL-3.0-or-later (SPEC D-5); ship model sources with releases; licence inventory per release (NFR-09); PSP terms confirmed (OQ-6, Si2 CMC in-code statement). |
| R-10 | No Spectre in the reference environment | High | Medium | Dual-dialect comparison (VERIFICATION §3.11); Spectre runs where a licence is available (OQ-7). |
| R-8 | Effects rules drift from model behaviour | Medium | Medium | Rules are verified by perturbation (VER-EFF). |
| R-9 | Reference simulators disagree with each other | Medium | Low | Documented in the known-discrepancies log; VACASK (same OSDI) is the primary reference. |

## 7. Implementation notes (changes against the original plan)

Recorded as they come up; each entry says what changed and why.

### Phase 0/1 (2026-11-07)

1. **Windows model compilation (R-1 retired).** Downloaded OpenVAF-Reloaded binaries are not run
   on the development PC. The image's own `openvaf-r` cross-compiles with
   `--target x86_64-pc-windows`; it then calls an MSVC-style `link.exe`. `tools/osdi-build` adds
   MinGW-w64 and a `link.exe` wrapper that links against an import library for `ucrtbase.dll`
   generated from the symbols actually needed, maps `__chkstk` to libgcc's `___chkstk_ms`, and
   exports exactly the `OSDI_*`/`osdi_log` symbols. Result: DLLs that depend only on the Windows
   UCRT. All 12 PDK models and 4 analytic test devices compile.
2. **Pinned compiler = image compiler** (`dd05b5e`). Its OSDI 0.5 descriptor has one more field
   (`jacobian_values`) than the tagged 0.5 header: 368 bytes. The loader checks
   `OSDI_DESCRIPTOR_SIZE` against the ctypes layout and refuses a mismatch.
3. **DC evaluation flags.** OpenVAF models treat an evaluation as DC when `CALC_REACT_JACOBIAN`
   is *not* set (or `ANALYSIS_IC` is set); only then are `idt()` integrators pinned to their
   initial condition. DC solves must not request the reactive Jacobian; small-signal matrices
   come from a separate evaluation at the solution. Without this, PSP-NQS is singular at DC.
4. **Collapsed-node pattern** must be cleared before every `setup_instance` call (the model only
   writes `true` entries).
5. **Linear algebra.** Device matrices mix ~1e-12 S (gmin) and ~1e3 S (zero-ohm parasitics).
   All solves use power-of-two row/column equilibration plus iterative refinement
   (`core/linalg.py`); plain LU lost two digits on a VBIC terminal admittance (DISC-001 context).
6. **Device-level Newton** uses damping on electrical nodes only, a backtracking line search on
   the row-scaled residual, and a zero-bias start with adaptive bias ramping as fallback.
7. **Golden data format:** `.npz` (exact doubles) + `meta.json` + the reference netlist, instead
   of CSV. Reference runs use `reltol=1e-10, vntol=1e-12 V, abstol=1e-14 A`; VACASK does not
   converge with tighter residual tolerances on some models.
8. **VACASK small-signal analyses reuse the DC Jacobian** (DISC-002). For `idt()`-based models
   (PSP-NQS) the VACASK AC/noise result is therefore not the model's linearization; the
   comparison reproduces VACASK's method and physics is checked separately (NQS → QS limit).

### Phase 2 (2026-11-07)

9. **OSDI limiting RHS sign.** With `ENABLE_LIM | CALC_*_LIM_RHS` the residual of the unlimited
   iterate is `f + lim_rhs` (the OSDI limit RHS equals `-J (v_lim - v)`). The opposite sign
   converges only while no junction is actually limited and diverges for the BJT at
   `vb >= 1.2 V`. `OsdiInstance.accept_state()` is called after every accepted Newton iterate,
   and the first evaluation of each Newton run uses `INIT_LIM`.
10. **Homotopy step cap.** gmin/source stepping stop after `Tolerances.max_homotopy_steps`
    (300) continuation steps. Without the cap a hopeless solve crept along at the edge of
    convergence for minutes (169 s in `test_homotopy_fallbacks_reach_same_point`).
11. **Convergence test** requires small updates *and* small residuals, the latter scaled by the
    magnitude of the row's contributions (`|G||x| + |f|`), twice in a row; an iteration in which
    the models reported limiting never counts as converged.
12. **`OsdiModel.params`** records the parameter values set so far; the VACASK netlist exporter
    (`core/export/vacask.py`) uses it to write reference netlists from the same `Circuit`.

### Phase 3 (2026-11-07)

13. **Expression semantics are ngspice's numparam, not C.** Determined by 1530 probes
    (`tools/refsim/ngspice_expr_golden.py`): comparisons share one precedence level; `!` binds
    tighter than `**` but prefix `-` looser; `**`/`^` use the magnitude of the base; `%` is
    `x - y*trunc(x/y)`; arithmetic is IEEE and only a non-finite *final* value is an error;
    statistical functions return the nominal value. Documented quirks that are not reproduced:
    DISC-004.
14. **Elaboration semantics measured with `listing expand`:** dynamic parameter scopes, instance
    parameters over body `.param` over header defaults, the automatic `m` rule, models local to a
    subcircuit per instance, hierarchical names `x1.x2.dev`. See DISC-007 and the module
    docstring of `core/netlist/elaborate.py`.
15. **`.include` inside a subcircuit** (IHP puts its model cards there) is inlined at load time
    into a copy of the subcircuit; the cached parse result is never modified.
16. **Bin selection** is *not* a half-open interval test: ±1 nm tolerance, last match wins (DISC-007).
    Verified at 328 geometries around every bin edge of `nfet_01v8` and `pfet_01v8`.
17. **Flat netlists are verified by ngspice itself.** `core/export/ngspice.py` writes a numeric
    netlist; ngspice simulating it reproduces the hierarchical original to 1e-9 (in practice
    1e-16) for 35 devices of all four PDKs (sky130, gf180mcu, IHP incl. PSP via OSDI and VBIC).
    The tests regenerate the flat netlist and compare it with the committed text, so an
    unchanged output inherits the proof without Docker.
18. **Mapping to OSDI** (`core/netlist/modelmap.py`): BSIM4 level 14/54 → `bsim4v8`, PSP103(NQS),
    mosvar, cap_cmom*, r3_cmc → their libraries, VBIC level 9 → `vbic_1p3_{3,4,5}t` by node
    count, level-1 BJT → `bjt`, diodes → `diode`; `nmos/pmos/npn/pnp` → `type=±1`, `m` →
    `$mfactor`, case-insensitive parameter names, model-card parameters that only exist as
    instance parameters are reported (`unmapped-*` warnings), never dropped silently.
19. **Test data for CI without Docker or PDK:** a 1.9 MB Apache-2.0 excerpt of sky130
    (`tests/fixtures/sky130`) for the bin tests; full-PDK tests use `.pdk/` (copied from the
    container by `tools/refsim/fetch_pdks.py`, git-ignored) and are skipped when it is missing.

### Phase 4 (2026-11-07)

20. **Entry points are derived, not listed.** `.lib` definitions that no other scanned file calls
    are the corners; files that other files call or include are parts of a library. Reading is
    regex-only (no parsing), so scanning IHP takes 4 ms and sky130 (809 files) 80 ms + 0.56 s for
    entry detection. Per-PDK knowledge that cannot be derived lives in
    `core/catalog/pdk_hints/*.yaml` (preamble, nominal switch values, nominal corner, statistical
    section patterns, explicit corner lists, section dependencies, per-corner device-family
    "addons", class overrides). gf180mcu needs `design.ngspice` first and loads
    `bjt_/diode_/res_/mimcap_/moscap_<corner>` with every corner; sky130 and IHP need nothing.
21. **Classification and terminal roles are static** (`catalog/structure.py`): the body is walked
    including every `.if` branch and nested call; the core primitive decides the class by weight
    (MOS/BJT/OSDI cores 100, modelled R/C 10, diode 3, plain R/C 1); when only passives are
    inside, the name arbitrates among the classes present (a MOM capacitor built from resistive
    fingers is a capacitor). Roles come from the cheapest path from each port to a core terminal
    (R/L cost 1, diode 2, C 4); ports tied to several terminals take the role their name suggests.
    No elaboration, hence no valid geometry needed.
22. **Overrides at three levels:** hint file (`classes:` per PDK, e.g. the IHP Schottky diode that
    contains a parasitic PNP), user sidecar `pdkinspector_overrides.yaml` in the scanned folder
    (class, roles, hidden), and the elaborator's `default_params` for parameters.
23. **Stand-alone model cards** (no subcircuit uses them) are devices of their own with bins
    collapsed to the base name (sky130 `res_generic_*`, `mc*` metal capacitors, gf180 diodes).

### Phase 5 (2026-11-07)

24. **Session / DUT** (`core/session.py`): `Session(entry, corner)` elaborates a catalogue device
    for given instance parameters and temperature into a `DeviceUnderTest` that builds the MNA
    circuit for a bias plan. Terminal polarity is handled by magnitudes (PMOS/PNP are driven
    negative); the thermal node `t` is left open. Provenance records sha256 of the model files and
    of the OSDI libraries, the polarity and the temperature.
25. **Benches** are YAML specs (`testbench/definitions/*.yaml`, defaults and units) plus Python
    hooks registered by decorator; settings may contain expressions in `vdd`. 24 benches for
    MOS, BJT, R, C and diode. Metrics (`core/metrics`) follow the definitions in the spec
    (Vth by constant current / max gm, Early voltage, ft by extrapolation with a validity flag).
26. **Self-checks VER-SELF-01…06** (`core/selfcheck.py`) run with the operating-point and
    passive benches; failures are shown as warnings, never hidden.
27. **Reference tolerances:** same model code 1e-4·|I|+1e-14 (Y: 1e-3 of the largest entry);
    different model code 2 %. Documented exceptions: DISC-008 (BJT excess phase, 8 %) and
    DISC-009 (IHP VBIC self-heating: 15 % low-frequency Y; DC at −40 °C 3 %).
28. **ngspice reference decks** use `.options reltol=1e-9 vntol=1e-12 abstol=1e-15 itl1=500
    itl2=500`; the default reltol produced false 5e-4 PSP deviations.
29. **GUI** (`app/`, PySide6 + pyqtgraph; optional extra `gui`): the core never imports it. All
    heavy work runs in a `QThreadPool` task with progress and cancel; one bench run at a time
    (a new request cancels the previous), 300 ms debounce, results cached per
    (device, corner, temperature, parameters, settings). Reference overlay reads
    `tests/golden/bench` (development aid). Offscreen smoke tests in `tests/gui`.

### Phase 6 (2026-11-07)

30. **Noise engine** (`core/analysis/noise.py`): noise sources are the OSDI sources (`load_noise`
    at the frequency, one-sided A²/Hz, nodes mapped through the instance's unknown map) plus 4kT/R
    of the linear resistors (temperature coefficients included). `output_noise` uses the adjoint
    (one transposed solve per frequency, contribution of every source from the adjoint vector);
    `port_noise_currents` returns Y and the short-circuit noise correlation `C_Y` of voltage-source
    ports with the per-source shares; `noise_parameters` converts to the ABCD form with
    `T = [[0, -1/Y21], [1, -Y11/Y21]]` and returns NFmin, Rn, Yopt, Ycor, Gu, F(Ys).
    `exclude=("flicker",)` leaves sources out; `t0` is the source temperature of F (290 K default).
31. **Benches:** `mos.noise|nf|nf_id`, `bjt.noise|nf|nf_ic`, `res.noise`, `cap.noise`,
    `diode.noise` (`testbench/noise.py`). Current noise is the short-circuit noise at the driven
    port; input-referred voltage noise divides by |Y21|; the flicker corner is the log-interpolated
    crossing of flicker and all other contributions; gamma_eff = S_white / (4kT |Re Y21|).
32. **Self-checks:** VER-SELF-07 (Twiss/Bosma, runs with res/cap noise), VER-SELF-08 (NF ≥ NFmin on
    a grid, equality at Yopt, runs with the NF benches), VER-SELF-04 extended to noise PSDs.
33. **ngspice reference for noise** (`ngspice_bench`, `sp ... 1` plus `.noise`): `sp` gives Y, Cy,
    NF, NFmin, Rn, Sopt (two ports required, hence `p`/`n` for passives); a current probe
    (F source into 1 kΩ, `noisy=0`) gives the flicker-complete drain/collector noise from `.noise`.
    Conventions and quirks of ngspice are in DISC-010…013.

### Phase 7 (2026-11-07)

34. **Harmonic balance** (`core/analysis/hb.py`): quasi-periodic, any number of tones, box or
    diamond truncation, peak-phasor representation, time-domain evaluation of f and q through
    `System.eval(x, "ac")` on a regular tone-phase grid (oversampling ≥ 2), explicit DFT
    projection. The Jacobian is assembled from Fourier coefficients of G(t), C(t) at the index
    differences/sums (exact derivative of the discrete residual, FD-checked). Thermal nodes
    (kind K) are frozen by default. Newton with line search and amplitude continuation
    (bisection on failure). Convergence uses per-row term magnitudes plus a *rounding floor*
    (64 ulp of the unknowns times conductances, and times ω for capacitances), because 1000 S
    internal shorts and 1 µF coupling capacitors give 1e-12 A of unavoidable noise.
35. **Taylor analysis** (`core/analysis/taylor.py`): exact admittance as first derivative,
    Richardson finite differences of Y for a2, a3. HD2/HD3/IM3/VIP3/VIP2.
36. **Linearity benches** (`testbench/linearity.py`): `*.taylor`, `*.hb` (single tone: spectrum,
    P1dB, AM-PM, HD), `*.im3` (two tone: IM3/IM2, IIP3/OIP3/IIP2 by extrapolation with slope
    check), `res/cap/diode.hd`. Set-up: source resistance behind an ideal bias tee, output AC
    short or load (also behind a tee); levels in dBm (rs > 0) or dBV. Checks VER-SELF-10, -11,
    -13 (top harmonics of the truncation are excluded), -14 (residual power on a 2x finer grid),
    -12 in `tests/unit/test_testbench.py`.

### Phase 8 (2026-11-07)

37. **Effects engine** (`core/effects/`): rule files per model (`rules/*.yaml`), safe expression
    language over the *effective* parameter values (card + instance + the model's own defaults read
    after `setup_model`), `given_<name>` flags (a few models use a parameter only if it was
    given), `osdi_<stem>` flags, `fam(x)` / `~x` for PSP103 geometry families. Status:
    modelled / switched off / not in this model / unknown.
38. **Probes and "prove it"** (`probes.py`, `prove.py`): declarative probes per device class
    (`rules/probes.yaml`: DC current, conductance, capacitance, |Y|/arg Y, noise PSD, at a bias,
    optionally another temperature or multiplier). A rule's `disable` (modelled) or `enable`
    (switched off) parameters are applied to a copy of the device (`with_parameters`: model card
    for model parameters, element for instance parameters); `expect_change` > 1 %, `expect_same`
    < 0.1 %. `with` is a stress setting for modelled effects that are invisible at nominal bias.
39. **Verification tooling** (`tools/effects_matrix.py`, `effects_sensitivity.py`,
    `effects_review.py`): device matrix + frozen effect tables, the ±10 % sweep (VER-EFF-02) with
    the reviewed ignore list, and the Verilog-A usage check (VER-EFF-03, automated part).
40. **GUI/CLI:** "Effects" tab in the details dock (status colours, evidence, tooltips with notes,
    Prove it / Prove all in a worker); `pdkinspector effects LIB -s SEC -d DEV [--prove] [--json]`.

### Phase 9 (2026-11-08)

41. **Reference export in the core** (`core/export/reference.py`): the sweep/AC plan of a bench
    (formerly in `tools/refsim/bench_cases.py`) and the ngspice deck generator (formerly
    `tools/refsim/ngspice_bench.py`) moved into the package; the tools call the same functions, so
    the golden data of the verification is produced by running the exported netlist (VER-EXP-02).
42. **Comparison** (`core/compare.py`): `Variant` (corner, temperature, instance parameters,
    library swap `osdi_map`, model parameters), `run_variants`, `overlay`, `difference`,
    `Pinboard`. `CircuitBuilder(osdi_map=…)` binds a model to another compiled library with the
    first nodes of the netlist element (PSP103 → psp103_nqs, VBIC 5T → 4T).
43. **HTML report** (`core/export/report.py`): inline SVG via matplotlib (`strip_svg`),
    effects table, provenance with hashes; `check_self_contained` is the VER-EXP-03 check.
44. **GUI/CLI:** "Compare / pin" tab, File menu entries for the report and the reference netlist
    (messages in the status bar, not modal: a modal box blocks unattended test runs);
    `pdkinspector report` and `pdkinspector reference`.

### Phase 10 (2026-11-08)

45. **Self-test** (`selftest.py`, `selftest_data/`): in-process checks on bundled files (analytic
    circuits, noise, closed-form HB, one golden case against ngspice, effects/report, main window);
    `pdkinspector.exe --selftest`, `pdkinspector selftest`.
46. **Packaging** (`packaging/`, `tools/package.py`): one PyInstaller folder with a console and a GUI
    executable; data via `collect_data_files("pdkinspector")` plus the `.osdi` files; `matplotlib`
    writers as hidden imports; licences, Verilog-A sources, validation report and discrepancy log
    are copied next to the programs; the build runs the self-test of the frozen program and writes the zip
    with its SHA-256.
47. **Validation report** (`tools/validation_report.py`): runs the suite with JUnit output, groups it
    by verification area, extracts the measured deviations printed by the comparison tests, adds two
    overlay/error plots, benchmarks and the discrepancy log; `summary.md` is committed per version.
48. **Benchmarks** (`tools/benchmarks.py`, `tests/perf/`): NFR-02/03 timings.

### Phase 11 (2026-11-08)

49. **HICUM sources** (`models/va/hicum/`): HICUM/L2 v2.4.0 (same version as ngspice's built-in
    level 8) and the HICUM/L0 v2.1.0 CMC release from `dwarning/VA-Models`, unmodified; the L0
    release includes `constants.h`/`discipline.h`, provided as two-line shims. Compiled without
    defines (like VBIC: the `__NGSPICE__` `$limit` blocks stay off).
50. **Binding:** `level=8` → `hicum_l2`, `level=7` → `hicum_l0` (ngspice ADMS/OSDI convention; the
    ngspice release has no HICUM/L0), both with 5 OSDI terminals and `type` from npn/pnp; a
    3-node instance gets the substrate at ground (as the Gummel-Poon binding), a 4-node instance
    leaves `tnode` unconnected (internal, as ngspice does).
51. **Electrical thermal node:** HICUM declares `tnode` with the *electrical* discipline. It was
    damped like a voltage (0.3/0.5 V per Newton step), which scaled the whole Newton step down
    when the temperature had to move by tens of kelvin, and Newton stalled.
    `OsdiDevice.node_units` reports such nodes (`ELECTRICAL_THERMAL_NODES`) as `K`; internal
    thermal unknowns are then undamped and, as VBIC's, held at their DC value in HB. Circuit nodes
    on a thermal *terminal* stay `V` (making them `K` changed the VBIC HB result by 2e-3).
52. **Model-made terminal shorts:** without self-heating HICUM writes `V(br_sht) <+ 0`, i.e. it
    collapses the thermal terminal to ground. A 5-terminal instance failed with "terminals collapsed
    together". `OsdiInstance` now records such pairs in `terminal_shorts` instead of merging
    external nets, and the circuit ties them with 1 mOhm (an ideal branch would be singular in
    parallel with a bench source on the same terminal).
53. **Effects-matrix targets with their own parameters:** `tools.effects_matrix.build` ignored
    `Target.params` for case-based targets, so the VBIC HB case (`selft = 0`) and its exported deck
    actually ran with self-heating (consistently on both sides). Fixed; `vbic_1tone` and
    `export_bjt_hb_vbic` regenerated.
54. **Demonstration library** (`examples/hicum_demo`, shipped in the zip): no open PDK has a HICUM
    card, so the ngspice HICUM/L2 example set is used with made-up corners and Nx scaling. With
    rth = 1.1 kK/W there is no stable operating point above about Vbe = 0.85 V at Vce = 2-3 V
    (VACASK returns a TMAX-clamped runaway solution there); the self-heating golden cases stay
    below 0.82 V.
55. **Comparison with another device** (`compare.device_variants`, `Variant.device/session`): the
    other device gets the base instance parameters it also has (e.g. `Nx`, `selft`); GUI mode
    "Other device" lists the devices of the same class from all loaded libraries.
56. **Markers and history** (`core/markers.py`, `core/history.py`, `app/plots.py`): markers snap
    to a curve (nearest in lin or log y), interpolate in log x on log-x curves, can be dragged
    along the curve, survive redraws and new results (dropped if their curve disappears); delta
    markers report Δx, Δy and 20 log10 of the ratio. The history keeps 30 results per bench (a
    re-run with the same key moves to the end); the last five others can be overlaid dotted.
    Plots are 400 px high (was 300), the window 1680 x 1020, the details dock starts at 200 px.

### Review (2026-11-08)

A sweep of every bench over sampled devices of all four PDK copies found the following; each is
fixed and tested.

57. **Behavioural R/C** (`core/netlist/behavioral.py`, `circuit.BehavioralBranch`): expressions
    of node voltages are reduced at elaboration (parameters folded, `v()` nodes mapped) and
    evaluated with forward-mode differentiation (exact Jacobians; Taylor and HB differentiate
    them further). `c='…'` gets an extra `dV/dt` unknown, `q='…'` stamps the charge. ngspice
    semantics measured in DISC-016 (B-source functions, noiseless unless `noisy=1`, the `m` bug
    on `c='…'`). Positional behavioural values (`rd2 d2 d1 'max(…)'`, gf180 `*_10v0_asym`) were
    silently dropped and replaced by 1 ohm; they are now kept.
58. **Undeclared instance parameters** are ignored like ngspice (DISC-017); the session refuses
    them and placeholder geometry defaults (`.param l = -1`) at the user's input.
59. **Catalogue:** a MOS core with drain tied to source is a MOS capacitor (IHP `sg13_moscap_*`,
    sky130 `cap_vpp_…_nhv`); the `mosvar` varactor gate plays role `p`.
60. **Passive benches:** `R0`/`C0` are the simulated value when the quadratic fit misses the
    curve by more than 2 % (the coefficients are then flagged); `res.r_vs_v` and `cap.c_vs_v`
    can be exported as ngspice reference decks.
61. **CLI:** bad values (`-p`, `--section`, `--bench`, missing files/folders, `--depth`) give a
    one-line error and exit code 2 instead of a traceback.

### Phase 12 (2026-11-09, D-7)

62. **Versions** (`core/versions.py`): a `PdkVersion` is a folder with one session per corner
    library, keyed by the library's path relative to the folder. Libraries are paired by that
    path, then by unique file name, then a single leftover on each side (IHP sg13g2 vs.
    sg13cmos5l: `cornerHBT.lib` ↔ `cornerPNP.lib`, whose `pnpmpa` is then identical).
63. **Identical without simulation:** `canonical(dut)` writes every element of the elaborated
    device (letter, nodes, value, instance and model parameters as `repr(float)`, model type,
    not the model-card name: bins may be renamed). Equal forms mean equal circuits, so the
    electrical level only runs devices whose form differs; VER-PDKV-02 checks this on the
    fixture (bit-identical bench results). A real PDK against itself takes 0.04 s (IHP,
    35 devices) and 0.9 s (sky130, 218 devices) at the model level.
64. **Summary geometry:** the typical preset, else minimum, large, default (sky130 bins do not
    cover the typical preset of some devices; the report says which geometry was used). A device
    that fails in both versions is reported (`failed`, "fails in A and B") but is no difference.
65. **Ranking:** a scalar's change is (B − A) / |A|; a curve's deviation is the largest |B − A|
    in % of its largest |A|, on log-y curves the largest pointwise relative deviation (a 10 mV
    Vth shift changes subthreshold current by ~ 10 %, the maximum current by ~ 3 %). Positions
    of an extremum (`Ic_at_beta_max`, `current_at_*`) are listed but not ranked: on a flat peak
    a +10 % `ibeis` moved the β peak by 26 %.
66. **A/B plots** (`ab_result`, `run_ab`): `overlay` with variants `A`/`B` (shared colours,
    dashed B), optional Δ curves from `difference` as extra plot groups, `Δ <scalar>` rows. The
    run key of the GUI cache and history includes B, the Δ mode and B's folder; B uses the same
    library and corner name as A and the instance parameters its device accepts (the dropped
    ones are named in the status line).
67. **GUI:** File → "Compare with PDK version (folder B)…" loads B and runs the model-level diff
    without effects (tree column "B": `=`, `changed`, `missing`, a group "New in version B");
    box "PDK version B" (show B, Δ mode); tab "PDK versions" (table, "Build summary",
    "Export HTML…", double-click shows the device with B). The summary and the HTML page are
    built in a worker.
68. **CLI:** `pdkinspector diff A B -o diff.html [--level files|model|electrical] [-d DEV]
    [--threshold %] [--plots N]`.

### Phase 13 (2026-11-09, D-8)

69. **One model** (`core/compare.py`): a `Comparison` is subjects × at most one sweep with a
    `Link` and a Δ mode. Former modes map onto it: corners / temperatures / geometry presets /
    instance parameter → sweeps (`corner_sweep`, `temperature_sweep`, `preset_sweep`,
    `parameter_sweep`); compact model → `Subject(osdi_map=…)` (`alternative_models`); other
    device → `Subject(device=…)`; version B → `Subject(folder="B")` (counterpart). `Variant`,
    `run_variants`, `device_variants`, `versions.ab_result`, `run_ab` and `params_for` are gone;
    `merge_results` is the only Δ code (the version report uses it for its A/B plots).
70. **Workspace** (`core/workspace.py`): `PdkFolder` (formerly `versions.PdkVersion`), `load_folder`,
    `pair_libraries`, `counterpart` moved here. `Workspace.version_of` marks a folder as a version
    of another; a second folder is taken as a version when at least half of the libraries pair
    and half of A's device names exist in B (`looks_like_version`).
71. **Counterparts across PDKs** (`find_counterpart`): versions: the same name in the paired
    library or nothing. Other folders: the user's choice, the same name, else the best score:
    4 × Jaccard of the name words (`nfet` = `nmos`, `pfet` = `pmos`) − |ln(Vdd_b / Vdd_a)| (nominal
    supply guessed from the name) − 100 for the other polarity − 0.5 per variant word of the
    candidate only (`rf`, `lvt`, `hvt`, `esd`, `dss`, `latch`, …; `special` 0.25) and per fixed
    geometry code (`w1p65l0p15`) − 0.3 for an internal helper (candidates include helpers: sky130's
    plain `nfet_01v8`/`pfet_01v8` are helpers of its `special_*` forms). MOS in all directions:
    sky130 `nfet_01v8` ↔ IHP `sg13_lv_nmos` ↔ gf180 `nfet_03v3`, pfet ↔ pmos, `g5v0d10v5` ↔
    `sg13_hv_*` (VER-CMP-06). Passives have no common naming (IHP `rsil` → sky130 `mrcl1`): the
    user chooses once and the choice is remembered.
72. **Corners** (`map_corner`): the same name; for another PDK the shortest corner of the same
    kind (tt/typ/typical/nom, ff/fast/bcs, ss/slow/wcs, fs, sf), else the nominal corner, with a
    note. For a version or a fixed corner only the same name (B without the corner: not run, noted).
73. **Geometry link** (`transfer_geometry`, `subject_params`): the length / width parameters of
    both devices (`geometry_names`: `l`/`w` or parameters whose default is `l`/`w`) are converted
    through each library's `.option scale` (sky130 µm, IHP and gf180 m) and clamped to the target's
    limits (gf180 L ≥ 0.28 µm). The same device at the same scale keeps the values bit for bit, so
    a device against itself in two folders gives Δ = 0 exactly (VER-CMP-01). Other instance
    parameters pass if the target declares them (IHP has `ng`, not `nf`: dropped with a note).
    "Own default" falls back to the typical preset when the default is a placeholder (sky130 l = -1).
74. **Bias link**: "scaled" passes the bench settings as they are (expressions in `vdd`, each device
    its own `nominal_supply`); "absolute" resolves them once with the selection's device and passes
    the numbers (including `vdd`) to all. Scalars named after a voltage (`Vth_cc (Vds = 0.9 V)`)
    only get a Δ when the names agree, i.e. in absolute mode or at equal supplies.
75. **Normalisation** (`normalise`, `unit_size`): by unit: A, S, F, C, A^2/Hz divided, ohm
    multiplied (MOS: per µm of W × m; resistors: ohm per square; capacitors: per µm²). Axes whose
    label already says `/(W/L)` (gm/Id chart) are left alone; voltages, frequencies, dB and ratios
    are intensive. BJTs and diodes have no unit size yet (no emitter area in the catalogue).
76. **Merge and styles**: a run label is the subject label (the parts in which the shown subjects
    differ: folder, device, model), the sweep value, or both. With devices and a sweep, curves get
    `Curve.series` (the sweep value): colour per curve and series, dash per device
    (`plotstyle.curve_styles`); `series` is kept in the JSON export. Δ: each run against the
    reference device at the same sweep value (without devices: the first sweep value). If only
    one run succeeds its plain result is shown with the reasons for the others.
77. **Run cache**: the GUI keeps up to 300 bench results keyed by folder, library, corner, device,
    instance parameters, temperature, settings and model swap; a comparison re-runs only what
    changed (e.g. adding a device runs one bench). The history key includes the comparison.
78. **Comparison report** (`core/export/compare_report.py`): devices side by side, effects matched
    by rule id across compact models (BSIM4 and PSP share ids such as `dibl`, `clm`; the row shows
    the effect name without the model's parameter list), standard benches with overlay plots (at
    most 4 groups + 4 Δ groups per bench) and a scalar table with the change against the
    reference. Three PDKs, 7 MOS benches: 5 s.
79. **GUI**: "Open PDK folder" adds a folder; the tree shows folder → class → device when more than
    one is open; File → "Open folder as a new version of the selected one", "Close the selected
    folder", "Export comparison report". The "Compare" tab holds the devices table (show, label,
    device — a choice box for a counterpart in another PDK —, folder, how it was chosen), "Add
    counterpart in", "Add device", "Add model alternative", "Remove", sweep, geometry, bias,
    normalise, Δ and its reference, pins and the report. Opening a version adds its counterpart
    subject (the former "Show version B" default). Counterpart choices persist in `QSettings`
    ("matches", keyed by the folder paths).
80. **CLI**: `pdkinspector compare FOLDER:DEVICE FOLDER[:DEVICE] ... -o cmp.html [-p NAME=VALUE]
    [-c CORNER] [--temp T] [--geometry physical|preset:…|own] [--bias scaled|absolute]
    [--normalise] [--delta …] [--temps …|--corners …] [--versions] [-b BENCH]`; the last colon
    separates the device, so Windows paths work.

### Release preparation (2026-11-28)

81. **Licence inventory before the public release.** OQ-6 is closed: the PSP 103/JUNCAP 200 terms
    are the Si2 CMC in-code statement in `releasenotesPSP103.8.2.txt`. `THIRD_PARTY_LICENSES.md`
    now reproduces that notice (required for the compiled `.osdi`), acknowledges the PSP, mosvar
    and HICUM developers, states that the run-time-loaded models keep their own terms (the "no
    charge for the code" clause of PSP, mosvar and HICUM/L2), and lists the sky130 excerpts
    (`tests/fixtures/sky130`, `selftest_data/sky130`, Apache-2.0) and the PDK-derived golden data.
    The Apache-2.0 text is in `licenses/` and `tools/package.py` ships it with the release.
