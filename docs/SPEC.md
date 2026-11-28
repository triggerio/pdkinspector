# pdkInspector — Specification

| | |
|---|---|
| Status | Draft v0.1 |
| Date | 2026-11-07 |
| Origin | [pdkInspector.txt](../pdkInspector.txt) (first draft of functionality) |
| Related | [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md), [VERIFICATION.md](VERIFICATION.md) |

---

## 1. Purpose

pdkInspector is a standalone Windows application for inspecting the device compact models of a
semiconductor process design kit (PDK). The user points it at a folder, it finds the device models,
and for any selected device it shows:

- which physical effects the model covers and which it does not,
- the standard DC, small-signal RF, noise and linearity characteristics,
- comparisons between corners, temperatures, geometries and alternative models (e.g. VBIC vs. HICUM),
  between two versions of a PDK, and between devices of different PDKs.

It does this without an external circuit simulator. All numbers must nevertheless match what a
circuit simulator computes for the same model, bias and settings, and that agreement is measured and
published (see [VERIFICATION.md](VERIFICATION.md)).

## 2. Users and use cases

| ID | User | Use case |
|----|------|----------|
| UC-1 | Analog designer | Choose device type, size and bias: gm/Id, intrinsic gain, fT vs. Id, Vth, matching information. |
| UC-2 | RF designer | fT/fmax vs. bias, NFmin/Rn/Γopt, MAG, IP3/P1dB vs. bias, passive Q. |
| UC-3 | Model / PDK engineer | Quick QA of a model library: which effects are enabled, continuity across bin boundaries, symmetry, corner ordering, temperature behaviour. |
| UC-4 | Anyone | Compare two PDK versions, two models of the same device, devices of different PDKs (technology choice), or corners, and export the result for a report. |

**Primary user: the circuit designer (UC-1, UC-2)** — decision D-1. Default views, default plots and
wording are chosen for designers: gm/Id, fT, NFmin, IP3 and "what does this device do at my bias".
Model-QA features for UC-3 (symmetry tests, bin-edge continuity, parameter sensitivity) are available
in a separate "Model QA" tab and are not shown by default.

## 3. Scope

### 3.1 Version 1 (MVP + linearity)

| Area | In scope |
|------|----------|
| Platforms | Windows 10/11 x64. |
| PDKs used for development and acceptance | IHP SG13G2 (incl. SG13CMOS5L), SkyWater sky130A, GlobalFoundries gf180mcuD — as shipped in IIC-OSIC-TOOLS 2026.10. |
| Netlist dialect | ngspice dialect as used by those PDKs (incl. `.lib` sections, `.param`, `.func`, `.if/.elseif/.else/.endif`, subcircuits with parameters, binning, `N` instances for OSDI models). |
| Device classes | MOSFET, bipolar/HBT, resistor, capacitor (MIM, MOM, MOS-cap as capacitor). |
| Compact models | BSIM4 (v4.5–4.8 model cards), PSP 103 (QS and NQS, incl. JUNCAP200), VBIC 1.3 (3/4/5-terminal), HICUM/L2 v2.4.0 and HICUM/L0 v2.1.0 (ngspice `level=8` / `level=7`, 3/4/5 terminals; D-6), R3_CMC, SPICE diode / Gummel-Poon / simple R, C, L. |
| Analyses | DC operating point and sweeps, small-signal AC (Y/Z/S/H), noise (spot and swept, two-port noise parameters), weakly nonlinear (Taylor), harmonic balance (single- and two-tone). |
| Output | Interactive plots, data tables, effects report, export (CSV, PNG/SVG, HTML report, JSON, reference netlist). |

### 3.2 Later versions

In priority order:

1. Spectre dialect (decision D-2), incl. `inline subckt`, `section`/`library`, `simulator lang` switching,
   `parameters`, binned `model` groups, case sensitivity.
2. More device classes: varactors, diodes, inductors, transmission lines, substrate taps, ESD devices.
3. More models: Mextram, BSIM-CMG, BSIM-SOI, BSIM-BULK, HiSIM (HICUM/L2 and L0: added, D-6).
4. HSPICE dialect.
- Statistics: mismatch and Monte Carlo.
- Overlay of measurement data.
- Large-signal waveforms, load-pull-style sweeps.

### 3.3 Explicitly out of scope

- Circuit design, schematic entry, layout or parasitic extraction.
- Transient circuit simulation as a user feature (it is used internally only as a cross-check).
- Encrypted model files. They are detected and reported as "encrypted, cannot be evaluated"; nothing more.
- Changing PDK files. pdkInspector only reads them.

## 4. Functional requirements

Requirement IDs are referenced from the implementation plan and the verification plan.

### 4.1 Folder scanning (FR-SCAN)

| ID | Requirement |
|----|-------------|
| FR-SCAN-01 | The user selects a root folder via a folder dialog or drag & drop. Recently used folders are remembered. |
| FR-SCAN-02 | Sub-folders are scanned recursively to a configurable depth. Default depth: 3. Range: 0–10. |
| FR-SCAN-03 | Candidate files are recognised by extension (`.lib .spice .sp .mod .ngspice .inc .cir .l .scs .va .osdi`) and by content sniffing (first 64 kB contain `.model`, `.subckt` or `.lib`). |
| FR-SCAN-04 | Safety limits: files larger than 50 MB are skipped with a note; the total scan stops at 20 000 files with a warning; symbolic-link loops are detected. All limits are configurable. |
| FR-SCAN-05 | The scan runs in the background with progress, can be cancelled, and leaves the GUI responsive. |
| FR-SCAN-06 | Known PDK layouts (e.g. `libs.tech/ngspice/models`, `libs.ref/*/spice`) are recognised, and their corner/entry files are proposed as the library entry point. |
| FR-SCAN-07 | Scan results are cached per folder (keyed by path, size and modification time) so a re-open is fast. |

### 4.2 Netlist front-end (FR-PARSE)

| ID | Requirement |
|----|-------------|
| FR-PARSE-01 | Parse the ngspice dialect: comments, continuation lines, case-insensitivity, engineering suffixes, quoted and `{}` expressions. |
| FR-PARSE-02 | `.include` and `.lib file section` with relative and `$PDK_ROOT`-style paths; cycle detection. |
| FR-PARSE-03 | `.param` and `.func` with full expression support: arithmetic, comparison, logical and ternary operators, ngspice built-in functions (`min max abs sqrt exp log ln pow pwr floor ceil int sin cos tan atan …`). |
| FR-PARSE-04 | Statistical functions (`agauss gauss aunif unif limit`) evaluate to their nominal value. Mismatch/statistics switches are visible but stay off in v1. |
| FR-PARSE-05 | `.if/.elseif/.else/.endif` evaluated during elaboration with instance parameters (IHP uses these inside subcircuits). |
| FR-PARSE-06 | Subcircuit definitions with default parameters, nested instantiation, `m` multiplier and `nf`. |
| FR-PARSE-07 | Model cards, including binned model sets (`lmin/lmax/wmin/wmax`) with the same bin-selection rules as ngspice. |
| FR-PARSE-08 | Map every model type/level to an internal model implementation (Table 4.2-1). Unknown models are listed with a clear reason. |
| FR-PARSE-09 | Diagnostics: every unsupported construct, unresolved parameter or missing file is reported with file and line. Parsing is lenient; it does not abort on the first error. |
| FR-PARSE-10 | Detect encrypted or protected blocks and mark the affected devices as not evaluable. |

**Table 4.2-1 — Model mapping (v1)**

| Netlist model (ngspice) | Internal implementation | Source of model code | Licence of model code |
|--------------------------|-------------------------|----------------------|-----------------------|
| `nmos/pmos level=54` (or 14), `version=4.5…4.8` | `bsim4v8.osdi` | VACASK `devices/spice/bsim4v8.va` (generated from ngspice-47 BSIM4 C code by "Verilog-A Distiller") | AGPL-3.0-or-later |
| `psp103va` | `psp103.osdi` | IHP `libs.tech/verilog-a/psp103` (PSP 103.8.2) | NXP / CEA-Leti copyright; licence terms to be confirmed |
| `pspnqs103va` | `psp103_nqs.osdi` | same | same |
| `npn/pnp level=9` (ngspice VBIC) | `vbic_1p3*.osdi` (3T/4T/5T) | IHP `verilog-a/vbic_1p3`, VACASK `vbic_1p3_4t/5t` | ECL-2.0 (IHP copy) |
| `r3_cmc` | `r3_cmc.osdi` | IHP `verilog-a/r3_cmc` | ECL-2.0 |
| `d` (level 1/3) | `diode.osdi` | VACASK `devices/spice/diode.va` | AGPL-3.0-or-later |
| `npn/pnp level=1` | `bjt.osdi` | VACASK `devices/spice/bjt.va` | AGPL-3.0-or-later |
| `r`, `c`, `l` elements and their models | built-in linear elements | pdkInspector | pdkInspector licence |
| other OSDI models referenced by the PDK (`mosvar`, `cap_cmomi`, `cap_cmomf`) | corresponding `.osdi` | IHP `verilog-a/*` | to be confirmed per model |

Note on `bsim4v8.va`: the instance parameters `acnqsmod, trnqsmod, rbodymod, rgatemod, geomod, rgeomod,
cgso, cgdo, cgbo, xgw, ngcon, rbdb, rbsb, rbpb, rbps, rbpd, min` are renamed with an `instance_` prefix,
`m` becomes `$mfactor`, and `off` is removed. The model mapping must apply these renames.

Parameter-name differences between an ngspice built-in model and its Verilog-A counterpart (notably VBIC
level 9 → VBIC 1.3) are handled by an explicit mapping table per model. Unmapped parameters are reported.

### 4.3 Device catalogue (FR-CAT)

| ID | Requirement |
|----|-------------|
| FR-CAT-01 | List all user-instantiable devices: top-level subcircuits and model cards. Hide internal helper subcircuits by default (toggle to show). |
| FR-CAT-02 | Classify each device (MOS, BJT/HBT, resistor, capacitor, other). Classification comes from the primitives inside the device (e.g. a subcircuit wrapping a PSP instance is a MOSFET), not only from its name. |
| FR-CAT-03 | Assign terminal roles (e.g. `d g s b`, `c b e bn t`, `plus minus bn`) from names and structure. The user can override them, and overrides are stored in a per-PDK sidecar file. |
| FR-CAT-04 | Show for each device: instance parameters with defaults, geometry limits (from bins or from the PDK), available corners, the model(s) inside, the wrapper structure (extra R/C/diodes), and file locations. |
| FR-CAT-05 | Group devices that have alternative models (e.g. `npn13G2` VBIC vs. a HICUM variant, `psp` vs. `psp_rf`) so they can be compared directly; any device can be compared with any other device of the same class from any open folder (FR-CMP-02). |

### 4.4 Effects inspection (FR-EFF)

| ID | Requirement |
|----|-------------|
| FR-EFF-01 | For the selected device, show a table of physical effects with status: **modelled**, **switched off**, **not in this model**, **unknown**. |
| FR-EFF-02 | Each status lists its evidence: the parameter(s) or flag(s) and their elaborated values (e.g. "Self-heating: modelled — RTH = 1.2e3 K/W, selft = 1"). |
| FR-EFF-03 | Effects are defined in declarative rule files per model (YAML), not in code, so they can be reviewed and extended. |
| FR-EFF-04 | Each rule carries a perturbation test (which parameter to change and which output must react). This is used to verify the rule (VER-EFF). |

Effect categories (v1, extended per model):

- **MOSFET:** threshold/short-channel/DIBL, mobility degradation, velocity saturation, channel-length
  modulation, series resistance (bias-dependent), GIDL/GISL, gate tunnelling, impact ionisation, junction
  diodes and capacitances, overlap/fringe capacitances, NQS / charge partitioning, gate resistance,
  substrate resistance network, self-heating, thermal noise model, flicker noise, induced gate noise,
  temperature scaling, layout effects (LOD/WPE/stress), binning, mismatch.
- **HBT/BJT:** Early effect, high injection / Kirk effect / quasi-saturation, avalanche, base-resistance
  modulation / current crowding, parasitic substrate transistor, substrate capacitance, excess phase /
  NQS, self-heating (thermal network), flicker noise, temperature scaling.
- **Resistor:** voltage coefficients, temperature coefficients, self-heating, velocity saturation (R3),
  parasitic capacitance to substrate, width/length bias, flicker noise.
- **Capacitor:** voltage coefficients, temperature coefficients, series resistance (Q), parasitic
  capacitance to substrate, leakage.

### 4.5 Analyses and standard characteristics (FR-ANA)

Every analysis takes these inputs: geometry (W, L, nf, m, emitter size, etc., as offered by the
device), terminal biases, temperature, corner, model variant. Sweeps can run over any of them.
Results are recomputed when the user changes an input, with a visible "computing" state.

| ID | Requirement |
|----|-------------|
| FR-ANA-01 | DC operating point with all terminal currents and the model's own operating-point variables (OSDI opvars, e.g. `gm`, `cgg`, `vth`). |
| FR-ANA-02 | DC sweeps (1-D, plus a family parameter). |
| FR-ANA-03 | Small-signal two-port AC: Y, Z, S (with reference impedance), H parameters, |h21|, Mason's U, MAG/MSG, Rollett K. |
| FR-ANA-04 | Noise: output noise spectral densities, contributions per noise source, two-port noise parameters (NFmin, Rn, Yopt/Γopt), NF for a given source impedance. |
| FR-ANA-05 | Weakly nonlinear analysis: Taylor coefficients of terminal currents and charges up to 3rd order, including cross terms, at the operating point; derived HD2/HD3/IM3/VIP2/VIP3 estimates. Isothermal option (thermal node frozen), which is the correct one at RF. |
| FR-ANA-06 | Harmonic balance, single tone: harmonics, gain compression, P1dB, AM-PM; input power sweep. |
| FR-ANA-07 | Harmonic balance, two tone: IM3, IM2 products, IIP3/OIP3 and IIP2 by extrapolation with slope checks; input power and bias sweeps. |
| FR-ANA-08 | Linearity test-bench settings are explicit and shown with every result: source impedance, load impedance, bias mode (fixed voltage / fixed current, e.g. constant Vbe vs. constant Ib), frequency, tone spacing, number of harmonics. |
| FR-ANA-09 | Temperature: global temperature plus device-level temperature offset where the model supports it (`dtemp`, `trise`, `dta`). |

**Standard characteristics per device class (each is a predefined "test bench"):**

| Class | DC | Small-signal / RF | Noise | Linearity |
|-------|----|-------------------|-------|-----------|
| MOSFET | Id–Vgs (lin/log, several Vds), Id–Vds (several Vgs), gm, gds, gm/Id vs. Id/(W/L), intrinsic gain gm/gds, Vth (constant-current and max-gm methods), body effect, ZTC point vs. temperature | Cgg/Cgs/Cgd/Cdb vs. Vgs, fT and fmax vs. Id, MAG vs. f, Rg_eff | Id noise PSD, flicker corner, NFmin/Rn/Γopt vs. f and vs. Id | gm2/gm3 vs. Vgs, VIP3 sweet spot, HD2/HD3 and IM3 vs. Pin, IIP3 vs. bias |
| HBT/BJT | Gummel plot, β vs. Ic, Ic–Vce (constant Ib and constant Vbe), Early voltage, avalanche region (if modelled), self-heating: Rth, Ic–Vce with/without SH | Cbe/Cbc vs. V, fT and fmax vs. Ic (several Vce), MAG vs. f | NFmin/Rn/Γopt vs. Ic and f, Ic/Ib noise PSD | IM3/IIP3 vs. Ic, HD2/HD3, P1dB, constant-Vbe vs. constant-Ib bias comparison |
| Resistor | R vs. W/L, R vs. V (voltage coefficient), R vs. T (TC1/TC2), self-heating vs. power | |Z| and phase vs. f, Q vs. f, parasitic C | thermal + flicker noise PSD | HD2/HD3 from voltage coefficient |
| Capacitor | C vs. V, C vs. T, C per area/perimeter, leakage | Q vs. f, ESR, self-resonance (if modelled) | — | HD2/HD3 from C(V) |

**Metric definitions** (fixed and documented; alternatives selectable):

- fT: frequency where |h21| = 1, extrapolated at −20 dB/decade from a chosen frequency (default: the
  lowest frequency where |h21| < 20 dB and the slope is −20 ± 1 dB/dec). Option: direct search.
- fmax: frequency where Mason's unilateral gain U = 1, extrapolated at −20 dB/decade, same rules.
- NFmin, Rn, Yopt: from the two-port noise correlation matrix (Hillbrand–Russer).
- Vth: (a) constant current Id = Icrit · W/L (Icrit configurable, default 100 nA); (b) linear extrapolation at max gm (Vds = 50 mV).
- Taylor coefficients: a_n = (1/n!) ∂ⁿI/∂Vⁿ. For a single input: HD2 = a2·A/(2a1), HD3 = a3·A²/(4a1),
  IM3 = 3a3·A²/(4a1), input-referred IP3 amplitude A_IIP3 = √(4|a1| / (3|a3|)).
- IIP3 from HB: intersection of the fundamental (slope 1) and IM3 (slope 3) lines, extrapolated from a
  power point whose local slopes are within ±0.1 dB/dB of 1 and 3. Results outside that condition are
  flagged.

### 4.6 Comparison (FR-CMP, decision D-8)

Every comparison is one model: the same bench runs for several **devices** (subjects) under at
most one **sweep**, and the results are overlaid. A subject is the selected device, its
counterpart in another open folder (another version of the PDK or another PDK), a fixed device of
any open folder, or the selected device with an alternative compact model. A sweep is a list of
corners, temperatures, geometry presets or values of one instance parameter. **Link** rules say
how the selection's geometry and bias carry over to the other devices.

| ID | Requirement |
|----|-------------|
| FR-CMP-01 | Overlay any plot for several devices and/or one sweep (corners, temperatures, geometry presets, values of one instance parameter), at most 12 runs. The comparison is live: it stays on while settings, tabs, corner, temperature and the selected device change; subjects that follow the selection (its counterparts, model alternatives) follow it. Corresponding curves share a colour and devices differ by line style; with several devices *and* a sweep, the colour is the sweep value and the line style the device. Optional Δ (absolute or relative) against a chosen reference device (without devices: the first sweep value) as extra plots, and Δ of every common scalar. The plot caption names the compared devices. |
| FR-CMP-02 | Subjects: alternative compiled models of the same device (e.g. PSP QS vs. NQS, VBIC 4T vs. 5T), any device of the same class of any open folder (e.g. VBIC vs. HICUM; shared instance parameters such as `Nx` are passed on), and the counterpart of the selection in another open folder (FR-CMP-04). A subject can be hidden without removing it. |
| FR-CMP-03 | "Pin" a curve and keep it while changing settings, including after switching to another device or folder. |
| FR-CMP-04 | Several PDK folders can be open at the same time; each has a short name. A folder is marked as a *version* of another one when the user opens it so (or automatically when most libraries pair and most device names match); then libraries are paired by path and devices by name only (FR-PDKV). Otherwise the counterpart of a device is the device of the same name in the paired library if there is one, else the best match of the same class: polarity, nominal supply, name. The user can choose another counterpart; the choice is remembered for that pair of folders. Corners map by name, then by kind (`tt` ↔ `mos_tt` ↔ `typical`, `ff` ↔ `fast`, ...), else the nominal corner; every mapping is reported in the plot notes. |
| FR-CMP-05 | Link rules. **Geometry:** the same physical L and W (converted through `.option scale` of each library and clamped to the other device's limits, with a note), each device's own minimum / typical / large preset, or each device's default geometry. **Bias:** bench settings written in `vdd` are evaluated with each device's supply, or the selection's absolute voltages are used for all devices. **Normalise to unit size:** size-proportional quantities (currents, conductances, capacitances, charges, current-noise PSD; resistance inversely) are divided by the unit size: MOS per µm of width, resistors per square, capacitors per µm²; classes without a unit size are left as they are, with a note. Instance parameters a device does not accept are dropped with a note. |
| FR-CMP-06 | Export a comparison as one self-contained HTML page (as FR-EXP-03): the devices side by side (folder, library, corner, compact model, terminals, instance parameters, geometry limits, supply), which effects each compact model covers (rows matched by effect across compact models), and the standard benches of the class with overlay plots and the scalars of every device next to each other (change against the reference in %). From the GUI and with `pdkinspector compare FOLDER:DEVICE FOLDER[:DEVICE] ... -o cmp.html`. |

### 4.7 Export (FR-EXP)

| ID | Requirement |
|----|-------------|
| FR-EXP-01 | Export the data behind the current plot as CSV (SI units, header with metadata). |
| FR-EXP-02 | Export the plot as PNG and SVG. |
| FR-EXP-03 | Export a self-contained HTML device report: device info, effects table, all standard plots, settings, tool version, and SHA-256 of the model files used. |
| FR-EXP-04 | Export settings and results as JSON (machine-readable). |
| FR-EXP-05 | Export a ready-to-run reference netlist (ngspice; VACASK for HB) that reproduces the current plot in an external simulator. |

### 4.8 GUI (FR-GUI)

| ID | Requirement |
|----|-------------|
| FR-GUI-01 | Layout: left — device tree (open folder → class → device; several folders can be open, FR-CMP-04); centre — plot tabs per characteristic; right — settings (geometry, bias, temperature, corner, model variant, sweep); bottom — effects, operating point, diagnostics, log. |
| FR-GUI-02 | Plots: zoom/pan, lin/log axes, cursors with read-out, SI-prefixed units, legend, copy to clipboard. Markers that sit on a curve (placed by click or double-click, draggable along the curve) and delta markers relative to a reference marker (Δx, Δy, ratio in dB), listed in a table. Plots are at least 400 px high. |
| FR-GUI-03 | Long computations run in a worker thread with progress and cancel. |
| FR-GUI-04 | Every plot shows its settings (bias, temperature, corner, test-bench conditions) in a caption so a screenshot is self-explanatory. |
| FR-GUI-05 | A "reference overlay" toggle shows stored reference-simulator data for the same case when available (development and validation aid). |
| FR-GUI-06 | History: every bench keeps its last 30 results (runs and comparisons) with a short label (device, corner, temperature, changed parameters); earlier results can be shown again (back/forward, list) or overlaid on the current one. |

### 4.9 PDK version comparison (FR-PDKV, decision D-7)

Two releases of the same PDK are two open folders (FR-CMP-04): **A** (baseline) and **B**
(candidate), B marked as a version of A.

| ID | Requirement |
|----|-------------|
| FR-PDKV-01 | Open a second folder as a new version (or have it recognised as one). Libraries are paired by their path relative to the folder (then by file name), corners and devices by name; added, removed and changed items are listed. |
| FR-PDKV-02 | The A/B plots are a comparison (FR-CMP-01) with the counterpart in B as second device, added when B is opened: the same device, the current settings (geometry, temperature, bench settings; the corner only if B has the same name), A solid, B dashed, optional Δ B−A and Δ of every scalar, live while settings, tabs and devices change; it can be combined with a sweep (e.g. A and B at every corner). A device or corner missing in B, or instance parameters B does not know, are reported in the plot. |
| FR-PDKV-03 | After B is opened the device tree marks every device of A as identical, changed or missing in B and every device of B as changed or new. |
| FR-PDKV-04 | Version summary at the nominal corner, the "typical" geometry preset and 27 °C. **Files:** model files added, removed or changed (SHA-256); libraries and corners added or removed. **Model:** per device, changes of the interface (class, ports and roles, instance parameters and defaults, geometry limits), of the model and element parameters after elaboration (ranked by relative change), effects whose status changed and the effects whose rules use a changed parameter. **Electrical:** for every device whose elaborated netlist differs, the standard benches of its class on both versions: scalars A, B, Δ and the largest curve deviation, sorted by size. A device whose elaborated netlist is identical is reported identical without simulation. |
| FR-PDKV-05 | The summary is exported as one self-contained HTML page (as FR-EXP-03) with A/B plots of the largest changes, from the GUI and with `pdkinspector diff A B -o diff.html`. |

## 5. Non-functional requirements

| ID | Requirement |
|----|-------------|
| NFR-01 | Ships as a self-contained Windows application (zip with one folder, optional installer). No Python, simulator, Docker or compiler required on the target PC. |
| NFR-02 | Start-up < 3 s. Scanning the IHP SG13G2 model folder < 5 s. |
| NFR-03 | DC sweep with 200 points < 0.5 s. fT vs. Id (30 bias points × 50 frequencies) < 2 s. Two-tone HB power sweep (25 points) < 10 s. Reference PC: current mid-range laptop. |
| NFR-04 | Accuracy against reference simulators as defined in [VERIFICATION.md](VERIFICATION.md) §4, published in a validation report with every release. |
| NFR-05 | Works fully offline. No telemetry. PDK content never leaves the PC (NDA-safe). |
| NFR-06 | Reproducibility: every result carries the tool version, settings and model file hashes. |
| NFR-07 | PDK files are opened read-only. |
| NFR-08 | Memory < 1 GB for the reference PDKs. |
| NFR-09 | Open source (D-3). Every bundled third-party component (model code, compiler, libraries) ships with its licence text and, where required, its source code. A licence inventory is part of every release. |

## 6. Accuracy philosophy

1. pdkInspector does not re-implement compact model equations. It runs the official Verilog-A model
   code, compiled with OpenVAF-Reloaded into OSDI libraries. These are the same libraries ngspice and
   VACASK use.
2. Any difference from VACASK on the same OSDI library is therefore a pdkInspector bug, and the
   tolerances for that comparison are tight.
3. Differences from simulators that use their own built-in model code (ngspice built-in BSIM4/VBIC,
   Xyce) are expected to be small but non-zero. They are measured and documented, not hidden.

## 7. Constraints and assumptions

- Development reference environment: Docker image `hpretl/iic-osic-tools:2026.10` (ngspice-47, Xyce
  7.10, VACASK, OpenVAF-Reloaded, PDKs). It is used to produce reference data, never at runtime.
- The `.osdi` files in the container are Linux libraries. The Windows build compiles the Verilog-A sources
  with a Windows build of OpenVAF-Reloaded of the same version.
- sky130A and gf180mcuD model cards are BSIM4 `version = 4.5` and run on the `bsim4v8` code (as in
  ngspice). Version-dependent differences are part of the validation.
- The open IHP SG13G2 PDK models its HBTs with VBIC only. No open PDK of the reference set has a HICUM card; HICUM is verified with a demonstration card (`examples/hicum_demo`, D-6).

## 8. Decisions and open questions

### 8.1 Decisions

| ID | Date | Decision | Consequences |
|----|------|----------|--------------|
| D-1 | 2026-11-07 | Primary user is the circuit designer. | Designer-oriented defaults; model-QA features in a separate tab (§2). |
| D-2 | 2026-11-07 | Next netlist dialect after ngspice is Spectre. | The front-end is built dialect-neutral from the start (IMPLEMENTATION_PLAN §4.8); Spectre is the first post-v1 item. |
| D-3 | 2026-11-07 | pdkInspector is open source, as long as that does not compromise the goals of this spec. Licence problems are raised with the project owner. | Licence choice: D-5. |
| D-4 | 2026-11-07 | HICUM later. | Superseded by D-6. |
| D-6 | 2026-11-08 | HICUM/L2 v2.4.0 and HICUM/L0 v2.1.0 are added (owner's request), compiled from the official Verilog-A like the other models. Verified with a demonstration card (ngspice's HICUM/L2 example parameter set) against ngspice's built-in HICUM/L2 v2.4.0 and against VACASK on the same OSDI. | VBIC-vs-HICUM comparison by adding the other device to the comparison (FR-CMP-02); real-process comparison needs a HICUM card (not in the open PDKs). HICUM/L0 has no ngspice reference (VACASK only). |
| D-7 | 2026-11-09 | PDK version comparison (owner's request): two folders (a git repository with two tags may follow later); the summary is computed at the nominal corner and the typical geometry only; HTML export only. ~~No combination with the other comparison modes~~ (superseded by D-8: the A/B plots are a comparison and combine with a sweep). | FR-PDKV-01…05, VERIFICATION §3.13. |
| D-8 | 2026-11-09 | One comparison model for everything (owner's request: compare devices of different PDKs, consolidate the comparison modes): several folders open at once; a comparison is N devices (selection, counterparts in other folders, fixed devices, model alternatives) × at most one sweep (≤ 12 runs), live like the former "Show version B"; link rules for geometry (same physical W/L by default), bias (scaled to each device's supply by default) and optional normalisation to unit size; one Δ implementation; a comparison report and `pdkinspector compare`. Pins and the history overlay stay as they are (frozen curves). | FR-CMP-01…06 replace the former "Compare / pin" modes and the "PDK version B" box; FR-PDKV-02 becomes a comparison; VERIFICATION §3.14. |
| D-5 | 2026-11-07 | pdkInspector licence: **GPL-3.0-or-later**. | Combination with the AGPL-3.0 model code (`bsim4v8`, `diode`, `bjt` from VACASK) is allowed by GPLv3 §13; their source ships with each release. Compatible with bundling OpenVAF-Reloaded (GPL-3.0) later. ECL-2.0 models (VBIC, R3_CMC) and LGPL PySide6 are compatible. Others cannot embed pdkInspector code in closed-source tools. |

### 8.2 Open questions

| ID | Question | Default until answered |
|----|----------|------------------------|
| OQ-5 | Should pdkInspector compile PDK-supplied Verilog-A at runtime (needs a bundled OpenVAF-Reloaded, GPL-3.0), or only use pre-compiled models? | Pre-compiled in v1; runtime compilation in v2. |
| OQ-6 | Licence terms of PSP 103 (no licence text in the IHP copy; CMC/CEA-Leti release terms to be checked). | **Resolved 2026-11-28**: the IHP copy carries the Si2 CMC in-code statement in `releasenotesPSP103.8.2.txt` (free modification and redistribution, no charge for the code itself, acknowledgement in the documentation, notice reproduced with binaries). Met in `THIRD_PARTY_LICENSES.md`. |
| OQ-7 | Reference results for the Spectre front-end need access to Spectre (not in IIC-OSIC-TOOLS). Is a Spectre licence available, e.g. at work? | Without Spectre: verification via PDKs that ship both Spectre and ngspice decks (see VERIFICATION §3.11). |

## 9. Glossary

| Term | Meaning |
|------|---------|
| OSDI | Open Source Device Interface — C ABI for compiled compact models (used by ngspice, VACASK). |
| OpenVAF(-Reloaded) | Verilog-A compiler producing OSDI libraries. |
| VACASK | Verilog-A circuit simulator using OSDI models; supports DC, AC, noise, HB, PSS. |
| HB | Harmonic balance: steady-state solution of a circuit with periodic/quasi-periodic excitation in the frequency domain. |
| Test bench | A predefined small circuit around the device (sources, impedances, bias) used for one characteristic. |
| Wrapper subcircuit | The PDK subcircuit around a compact model instance (extra resistors, diodes, parameter formulas). |
