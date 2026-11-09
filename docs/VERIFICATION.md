# pdkInspector — Verification Plan

| | |
|---|---|
| Status | Draft v0.1 |
| Date | 2026-11-07 |
| Related | [SPEC.md](SPEC.md), [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) |

---

## 1. Goal

Every number pdkInspector shows must be traceable to evidence that it is right. "Right" means:

1. **Same as a circuit simulator** running the same model code with the same settings. This is the main requirement from the brief.
2. **Physically consistent**: conservation laws, reciprocity, noise theorems and slopes hold.
3. **Correctly defined**: metrics such as fT, NFmin and IIP3 follow documented textbook definitions.
4. **Correctly read from the PDK**: the parameters reaching the model are the ones the simulator would use.

No single check covers all four, so verification uses several independent methods. Each catches a different class of error.

## 2. Verification strategy at a glance

| Method | Catches | Example |
|--------|---------|---------|
| A. Analytic tests | Solver and metric bugs, common-mode errors shared with simulators | Polynomial device in HB has an exact closed-form spectrum. |
| B. Same model code, different solver (VACASK, ngspice+OSDI) | pdkInspector solver, assembly and ABI bugs | PSP103 Id–Vgs vs. VACASK on the same `.osdi`. |
| C. Different model code (ngspice built-ins, Xyce) | Model-mapping and parameter-translation errors, version effects | sky130 BSIM4 on `bsim4v8.osdi` vs. ngspice's built-in BSIM4. |
| D. Internal consistency | Bugs where all external references are unavailable or identical | AC at f→0 equals DC derivatives; HB at small signal equals AC. |
| E. Front-end checks | Wrong parameters, wrong bins, wrong corners | Flattened netlist re-simulated in ngspice gives identical results. |
| F. Perturbation tests | Wrong "effects" claims | Setting `rth = 0` must change high-power Ic if self-heating is claimed. |
| G. Plausibility vs. published data | Gross set-up errors (wrong terminal, wrong units) | IHP SG13G2 HBT peak fT in the published range. |
| H. Testing the tests | Checks that would never fail | Deliberately injected bugs must be caught. |

## 3. Verification items

IDs are used as phase gates in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) §5.

### 3.1 OSDI loader (method B + D)

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-OSDI-01 | Single instance with ideal voltages on all terminals: terminal currents and charges vs. VACASK (`op`) for ≥ 50 random bias points per model (bsim4v8, psp103, psp103_nqs, vbic_1p3/_4t/_5t, hicum_l2 (5 terminals, and 4 with internal thermal node), hicum_l0, r3_cmc, diode, bjt). | §4 tolerances "same model code". |
| VER-OSDI-02 | Resistive and reactive Jacobians vs. central finite differences of residuals and charges (step from Richardson analysis), at the same random points. | max relative error < 1e-4 (relative to the largest entry in the row); target 1e-6. |
| VER-OSDI-03 | Model op-vars agree with the engine (e.g. PSP `ids` = drain current, `gm` = ∂Id/∂Vg from our Jacobian, `cgg` from reactive Jacobian). | < 1e-6 relative; target 1e-8. |
| VER-OSDI-04 | Parameter access: defaults read back equal descriptor defaults; written values read back unchanged; noise PSDs (white and flicker at two frequencies) vs. VACASK `noise`. | exact for parameters; §4 for noise. |

### 3.2 Analytic unit tests (method A)

Linear and two-port (VER-UNIT-LIN, VER-UNIT-2P):

| ID | Circuit | Exact result |
|----|---------|--------------|
| VER-UNIT-LIN-01 | Resistive divider, current source into R network | Closed-form node voltages. |
| VER-UNIT-LIN-02 | RC low-pass, RLC series/parallel | H(jω) = 1/(1+jωRC); resonance f0 = 1/(2π√LC), Q. |
| VER-UNIT-LIN-03 | Nonlinear DC: diode + resistor | Lambert-W closed form. |
| VER-UNIT-2P-01 | Series impedance, shunt admittance, π- and T-networks | Known Y/Z/ABCD. |
| VER-UNIT-2P-02 | Conversions Y↔Z↔S↔H↔ABCD on random matrices (hypothesis) | Round trip identity < 1e-10 (pure linear algebra; only rounding). |
| VER-UNIT-2P-03 | Ideal unilateral transistor (VCCS gm with Cgs, Cgd = 0, Rg) | fT = gm/(2πCgs); U and MAG closed form. |

Noise (VER-UNIT-NOISE):

| ID | Circuit | Exact result |
|----|---------|--------------|
| VER-UNIT-NOISE-01 | Resistor at T | S_v = 4kTR (also at −40 °C and 125 °C). |
| VER-UNIT-NOISE-02 | RC low-pass, integrated output noise | kT/C (independent of R). |
| VER-UNIT-NOISE-03 | Diode at forward bias (test VA device) | S_i = 2qI (shot), plus KF·I^AF/f for flicker. |
| VER-UNIT-NOISE-04 | Matched resistive attenuator (loss L) at T0 = 290 K | F = L. |
| VER-UNIT-NOISE-05 | Noisy two-port with known correlation (VA device with explicit correlated sources) | NFmin, Rn, Yopt closed form (Hillbrand–Russer). |

Nonlinear and harmonic balance (VER-UNIT-NL). Test devices are written in Verilog-A
(`models/test_va/`) and compiled through the same OSDI path, so the loader is tested too.

| ID | Device / drive | Exact result |
|----|----------------|--------------|
| VER-UNIT-NL-01 | Polynomial conductance i = a1·v + a2·v² + a3·v³, v = A·cos ωt | DC: a2A²/2; fundamental: a1A + ¾a3A³; 2nd: a2A²/2; 3rd: a3A³/4. Finite spectrum → HB must match to < 1e-8 relative for K ≥ 3. |
| VER-UNIT-NL-02 | Same device, two tones v = A(cos ω1t + cos ω2t) | IM3 (2ω1−ω2): ¾a3A³; fundamental: a1A + (9/4)a3A³; IM2 (ω2−ω1): a2A². |
| VER-UNIT-NL-03 | Exponential diode i = Is·(exp(v/Vt) − 1), v = V0 + A·cos ωt | n-th harmonic amplitude: 2·Is·e^(V0/Vt)·I_n(A/Vt) (modified Bessel). Infinite spectrum → tests truncation convergence. |
| VER-UNIT-NL-04 | Nonlinear capacitor q = c1·v + c2·v² + c3·v³ | Harmonic currents = jnω × charge harmonics (as in NL-01). Tests the reactive path of HB. |
| VER-UNIT-NL-05 | Taylor analysis on NL-01/NL-03 devices | a1…a3 exact; Richardson FD error < 1e-6 (a3 < 1e-4). |
| VER-UNIT-NL-06 | Metric extraction on NL-01 | IIP3 = √(4a1/(3a3)) (amplitude), slope checks pass. |

### 3.3 Reference simulator comparison (methods B + C)

| ID | Analysis | Reference(s) |
|----|----------|--------------|
| VER-REF-DC | OP, DC sweeps, op-vars | VACASK (primary), ngspice (OSDI and built-in), Xyce (built-in) |
| VER-REF-AC | Y/S parameters, capacitances, fT/fmax | VACASK `ac`/`acsp`, ngspice `ac`/`sp` |
| VER-REF-NOISE | Output noise, noise contributions, NFmin/Rn/Yopt | VACASK `noise`, ngspice `noise`/`sp` noise, Xyce `.NOISE` |
| VER-REF-HB | Single- and two-tone HB spectra, compression, IM3 | VACASK `hb` (same OSDI, same truncation scheme), Xyce `.HB` (built-in models) |

Settings that must be identical on both sides (checked automatically from `meta.json`):

- temperature, `tnom`, device `dtemp`;
- `gmin` (set to 0 where the simulator allows, else equal values at the same places);
- tolerances (reltol ≤ 1e-7, vntol/abstol tight) so solver tolerance is not the limiting factor;
- same corner section and same `.lib` entry file;
- same frequency points; same port reference impedance; same noise units (one-sided PSD);
- HB: same spectrum truncation (hybrid, same `nharm`/`immax`), oversampling, tone frequencies, source/load impedances.

### 3.4 Internal consistency (method D)

These also run at runtime as cheap "sanity flags" in the GUI (warning icon on a plot if one fails).

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-SELF-01 | KCL: sum of device terminal currents = 0 | < 1e-9 relative to the largest current. |
| VER-SELF-02 | Charge conservation: rows and columns of the device capacitance matrix sum to 0 | < 1e-6 relative to the largest entry. |
| VER-SELF-03 | AC at low frequency equals DC derivatives (Re Y21 at 1 Hz = gm from DC finite difference) | < 1e-4 relative. |
| VER-SELF-04 | Scaling: `m = 2` doubles currents, capacitances and noise PSDs; `nf` vs. equivalent `w` as defined by the model | < 1e-6 relative (m); model-defined (nf). |
| VER-SELF-05 | MOS symmetry: Gummel symmetry test and AC symmetry test around Vds = 0 (CMC QA practice); derivatives continuous up to 3rd order | Odd/even symmetry as expected; no jumps above FD noise. |
| VER-SELF-06 | Passive devices: reciprocity Y12 = Y21; passivity eig(Y + Yᴴ) ≥ 0; |h21| slope −20 ± 1 dB/dec in the fT extraction window | < 1e-6 relative; slope rule. |
| VER-SELF-07 | Passive noise theorem (Twiss/Bosma): for a passive device at temperature T, C_Y = 2kT(Y + Yᴴ) (one-sided) | < 1e-3 relative. |
| VER-SELF-08 | NF(Ys) ≥ NFmin for a grid of source admittances; NFmin from the correlation matrix equals brute-force minimisation over Ys | ≤ 0.01 dB. |
| VER-SELF-09 | Noise temperature scaling: thermal noise of resistive parts scales with T; NF of a passive device at T0 equals its loss | < 1e-3 relative / < 0.01 dB. |
| VER-SELF-10 | HB fundamental at −80 dBm input equals AC gain | < 1e-3 relative (0.01 dB). |
| VER-SELF-11 | Low-power slopes: HD2 2 dB/dB, HD3 and IM3 3 dB/dB, fundamental 1 dB/dB | ± 0.1 dB/dB in the extraction window. |
| VER-SELF-12 | Taylor-predicted IIP3 equals HB-extrapolated IIP3 at low frequency (100 kHz), voltage drive, isothermal | ≤ 0.2 dB. |
| VER-SELF-13 | HB convergence in truncation: doubling `nharm` and oversampling changes reported quantities by less than the tolerance | < 0.02 dB for components > −80 dBc, < 0.1 dB down to −120 dBc. |
| VER-SELF-14 | HB power balance: P_DC + P_in = Σ P_out(harmonics) + P_dissipated | < 1e-4 relative. |

### 3.5 Netlist front-end (method E)

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-PARSE-01 | Parse and elaborate all model libraries of sky130A, gf180mcuD, ihp-sg13g2, ihp-sg13cmos5l (all corners) | Zero unexplained diagnostics; every remaining one listed in the known-limitations log. |
| VER-PARSE-02 | Expression evaluator vs. ngspice: batches of random expressions (hypothesis-generated, incl. precedence, ternary, functions, suffixes) evaluated by ngspice via `.param` + `echo`/`print` | Identical to 1e-12 relative (limited by ngspice's printed precision) or identical error. |
| VER-PARSE-03 | Round trip: `pdkinspector elaborate --emit flat.cir` for each golden device; ngspice simulates both the original hierarchical test bench and the flat netlist | Identical results (< 1e-9 relative; both runs use ngspice, so any larger difference is a front-end error). This proves the elaborator resolves the hierarchy, `.if`, binning and parameters exactly like ngspice. |
| VER-PARSE-04 | Bin selection: devices at both sides of every bin edge (L and W), plus exact edges; compare chosen bin and DC current with ngspice | Same bin; currents per §4. |
| VER-PARSE-05 | Corners: same section selection as ngspice; Id ordering ff > tt > ss for NMOS/PMOS at nominal bias | Exact selection; ordering holds (a failed ordering is reported as a PDK observation, not as a tool bug, if ngspice shows the same). |

### 3.6 Catalogue and scanning

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-CAT-01 | Golden device list per PDK (reviewed once by hand, then frozen) | Scan finds exactly this list. |
| VER-CAT-02 | Class and terminal roles for every golden device | Matches the reviewed list. |
| VER-CAT-03 | Scanner behaviour on fixtures: depth limits, symlink loops, oversized files, binary files, permission errors, cancellation | As specified in FR-SCAN. |

### 3.7 Effects inspection (method F)

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-EFF-01 | Run every rule's `perturb` block for every golden device: a "modelled" effect must change its `expect_change` outputs by > 1 % and leave `expect_same` outputs unchanged (< 0.1 %). A "switched off" effect must start to matter when enabled. | All rules pass. |
| VER-EFF-02 | Sensitivity sweep: perturb every model parameter by ±10 % and list parameters with > 1 % influence on any standard characteristic that no rule references | List reviewed; either covered by a new rule or recorded as intentionally ignored. |
| VER-EFF-03 | Manual review of the rule files against the model manuals (BSIM4, PSP 103.8, VBIC 1.3, R3_CMC) | Signed-off checklist in `docs/validation/effects_review.md`. |

### 3.8 Export, packaging, performance

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-EXP-01 | CSV export → re-import | Bit-identical values (full-precision `repr`). |
| VER-EXP-02 | Exported reference netlist run in the container (ngspice/VACASK) reproduces the plotted curve | §4 tolerances. This closes the loop: a user can reproduce every plot externally. |
| VER-EXP-03 | HTML report is self-contained (no external URLs) and contains settings, versions and model hashes | Automated HTML check. |
| VER-PKG-01 | `pdkinspector.exe --selftest` on a clean Windows Sandbox (no Python, no Docker) | All bundled tests pass. |
| VER-PKG-02 | Performance benchmarks for NFR-02/03 on the reference PC | Within budget; tracked over time (pytest-benchmark). |

### 3.9 Plausibility (method G)

Loose bands against published values, only to catch gross set-up errors (wrong terminal order,
unit slip, wrong corner). Sources are recorded next to each value in `tests/plausibility.yaml`.
Example entries: IHP SG13G2 npn13G2 peak fT/fmax in the range published by IHP for the technology
(≈ 350/450 GHz class, band ±25 %); sky130 `nfet_01v8` Vth at nominal geometry within the
PDK documentation range. Values are filled from the PDK documentation during Phase 5.

### 3.10 Testing the tests (method H)

- **Bug injection:** a script applies known mutations to the core (sign flip in reactive Jacobian,
  wrong FFT normalisation, off-by-one in harmonic index, missing `m` scaling, wrong bin edge
  comparison `<` vs. `<=`, Boltzmann constant typo). Each mutation must make at least one VER test
  fail. Run before each release; `mutmut` on `core/analysis` and `core/twoport.py` occasionally.
- **Differential fuzzing:** a nightly local job draws random devices, geometries (inside limits),
  biases, temperatures and corners, runs pdkInspector and VACASK, and stores any mismatch as a
  new regression case.

### 3.12 HICUM, markers and history (phase 11, D-6)

HICUM is verified on the demonstration card `examples/hicum_demo` (no open PDK has one).

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-HIC-01 | HICUM/L2 benches vs. ngspice's built-in HICUM/L2 v2.4.0 (same model version, separately written code): `hic_*` cases in `tests/golden/bench` (beta at -40/27/125 °C, with and without self-heating, worst corner with Nx = 4; Y at 1 MHz…1 THz for 4 and 5 terminals; noise). | DC 1e-4 relative + 2e-12 A (DISC-014: Gmin branches), Y 1e-3 of the largest entry; noise: Cy 3 %, NFmin 0.05 dB, white output noise 0.5 % between 100 kHz and 1 GHz (base-emitter noise sources excluded, DISC-014). |
| VER-HIC-02 | HICUM/L2 and L0 on the same OSDI vs. VACASK: VER-OSDI-01/04 cases `hicum_l2`, `hicum_l2_sh`, `hicum_l0`; HB cases `hicum_1tone`, `hicum_2tone`, `hicum_l0_1tone` and the exported deck `export_bjt_hb_hicum`. | §4 "same model code"; HB as VER-REF-HB. |
| VER-HIC-03 | Mapping and robustness: `level=8`/`7` binding, npn/pnp mirror symmetry, 3/4/5-node instances, the electrical thermal node is a temperature unknown, the 5-terminal instance without self-heating builds and agrees with the 4-terminal one, a cold start with a large temperature rise converges (`tests/unit/test_hicum.py`); demo library scan, corners, Nx scaling, L2 vs. L0 comparison (`tests/integration/test_hicum_demo.py`). | All pass. |
| VER-GUI-05 | Markers / delta markers: snapping, log-x interpolation, nearest curve in lin/log y, Δx/Δy/ratio, survival of redraws and new results (`tests/unit/test_markers_history.py`, `tests/gui/test_window.py`). | All pass. |
| VER-GUI-06 | History: ordering, de-duplication by run key, limit, overlay; back/forward in the window; compare results are recorded. | All pass. |

### 3.13 PDK version comparison (phase 12, D-7)

The fixture is generated per test run: two folders with copies of `examples/hicum_demo` and the
sky130 nfet fixture, B with planned changes (one model parameter, `vth0` + 10 mV in every bin, one
device added, one removed, one corner renamed, one instance-parameter default changed, one
comment-only file change).

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-PDKV-01 | Matching and static diff: the planned changes are found and nothing else; diff(A, A) is empty; diff(B, A) is the mirror image of diff(A, B) (added ↔ removed, a ↔ b). | Exact. |
| VER-PDKV-02 | The "identical" shortcut is sound: for every device reported identical (including the one behind the comment-only file change), the benches of both versions agree. | Bit-identical results. |
| VER-PDKV-03 | Electrical level: `vth0` + 10 mV gives ΔVth of the `mos.id_vgs` bench of 10 mV; the changed HICUM parameter gives a β change above the threshold; unchanged scalars have Δ = 0. | ΔVth within 0.5 mV of 10 mV. |
| VER-PDKV-04 | HTML summary: self-contained (`check_self_contained`), lists every changed device and file, contains the A/B plots; CLI `pdkinspector diff` writes it and exits with 2 on bad folders. | All pass. |
| VER-PDKV-05 | GUI (offscreen): open B as a new version, the counterpart in B is compared and stays on across a device and a setting change (D-8: an ordinary comparison), Δ plots, tree badges on both folders, a corner B lacks is reported, summary dock builds and exports, closing B removes its badges and subject. | All pass. |
| VER-PDKV-06 | A real PDK copy (`.pdk/ihp-sg13g2`) against itself: every device identical, no simulation, run time recorded (skipped without `.pdk/`). | Empty diff. |

### 3.14 Comparisons and devices of different PDKs (phase 13, D-8)

Fixtures: the same library (sky130 nfet fixture and generic devices) in two folders; a polysilicon
resistor in two synthetic "PDKs", one in µm (`.option scale=1u`, corners `tt`/`ff`), one in metres
(corners `typ`/`fast`), with different supply names; the real PDK copies in `.pdk/` for VER-CMP-06.

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-CMP-01 | A device against itself in two folders, as other PDK and as version: the counterpart is found, gets the same instance parameters, and every curve, Δ curve and Δ scalar agrees. | Bit-identical; Δ = 0 exactly. |
| VER-CMP-02 | Link rules: same physical W/L through two scales (instance values 20/2 µm → 20e-6/2e-6 m, the same R); clamping to the other device's limits with a note; each device's preset or default; bias scaled (Vdd 1.8 / 1.2 V) or absolute (1.8 / 1.8 V). | R equal within 1e-9; exact parameter values. |
| VER-CMP-03 | Normalisation: the per-µm drain current of the sky130 nfet at W = 1 and 2 µm; voltages (Vth) unchanged; gm/Id's x axis (already per W/L) unchanged; resistance per square = rsh; a class without unit size is left alone with a note. | Within 5 % (W); exact otherwise. |
| VER-CMP-04 | Matching and corners: name words, polarity, ranking (sky130 nfet → `sg13_lv_nmos` before `sg13_hv_nmos`, pmos last); a version gives only the same name; the user's choice wins; corner kinds and mapping (`ff` → `mos_ff`, exact for versions); devices × sweep: colour per sweep value, line style per device, Δ against the reference device at the same sweep value, the run limit (12). | All pass. |
| VER-CMP-05 | Comparison report and CLI: self-contained, devices, effects, scalars and plots of both devices; `pdkinspector compare` writes it and exits with 2 on bad subjects; GUI (offscreen): a second PDK folder, counterpart by class, corner mapping in the notes, remembered choice, report export, closing the folder removes its subjects; the former modes (sweep, model alternative, fixed device, version B) as one live comparison. | All pass. |
| VER-CMP-06 | Real PDKs (skipped without `.pdk/`): sky130, IHP SG13G2 and gf180 open together, none taken as a version; counterparts of the sky130 nfet/pfet (`sg13_lv_nmos`/`pmos`, `nfet_03v3`/`pfet_03v3`); the same physical W/L in µm (sky130) and m (IHP), gf180 L clamped to 0.28 µm; corners `tt` → `mos_tt` / `typical`; normalised on-currents in a plausible range. | All pass. |

### 3.11 Spectre front-end (post-v1, decision D-2)

Spectre is not available in the IIC-OSIC-TOOLS container, so the reference has to come from elsewhere:

| ID | Check | Pass criterion |
|----|-------|----------------|
| VER-SPECTRE-01 | **Dual-dialect PDKs:** for PDKs that ship the same models as Spectre and ngspice decks, parse both with pdkInspector and compare the elaborated parameters of every device and corner. | Identical parameter values (1e-12 relative); every difference explained (it may be a PDK inconsistency). |
| VER-SPECTRE-02 | **Same results through both front-ends:** run the standard test benches on the Spectre-parsed and the ngspice-parsed version of the same device. | §4 "same model code" gate. |
| VER-SPECTRE-03 | **Spectre reference runs** where a Spectre licence is available (OQ-7): the case YAML generates Spectre netlists as a third template. | §4 "same model code" gate where Spectre uses the same Verilog-A model, else "different model code". |
| VER-SPECTRE-04 | Spectre syntax unit tests: case sensitivity, `simulator lang` switching, `inline subckt`, `section`/`library`, `parameters`, binned `model` groups, `if` inside subcircuits, Spectre expression functions. | All pass. |

## 4. Tolerances

Two tiers:

- **Gate**: must pass for a phase gate or a release. Chosen so an error is far below anything a
  circuit designer would notice (well under 1 % / 0.1 dB in most cases), while leaving room for
  solver-tolerance differences, output precision of the reference simulators and platform
  differences (Windows vs. Linux builds of the same model).
- **Diagnostic target**: not blocking. Reported in the validation report. If same-model-code results
  miss it, that is an early hint of a subtle bug (e.g. a missing small term) and is worth a look,
  but it does not stop the work.

| Comparison | Quantity | Gate | Diagnostic target |
|------------|----------|------|-------------------|
| **Analytic** | DC, AC, noise | 1e-6 relative | 1e-9 |
| | HB on polynomial devices (exact spectrum) | 1e-8 relative | 1e-10 |
| | HB on exponential/other devices (truncated spectrum) | 1e-4 relative or 0.001 dB | 1e-8 |
| **Same model code** (VACASK, ngspice + same `.osdi`) | DC terminal currents | \|Δ\| ≤ 1e-4·\|I\| + 1e-14 A | 1e-6 |
| | charges / capacitances | 1e-3 relative | 1e-5 |
| | Y/S parameters | 1e-3 relative to the largest matrix entry | 1e-5 |
| | fT, fmax | 0.2 % | 1e-4 |
| | noise PSD, NFmin | 1 % / 0.02 dB | 1e-4 / 0.001 dB |
| | HB components > −80 dBc | 0.05 dB, 0.5° | 0.01 dB |
| | HB components −80 … −120 dBc | 0.3 dB | 0.05 dB |
| | IIP3/OIP3, P1dB | 0.1 dB | 0.02 dB |
| **Different model code** (ngspice built-in BSIM4/VBIC, Xyce) | DC, C, Y | 2 % (flag > 1 %) | 0.1 % |
| | noise | 10 % / 0.5 dB (flag > 5 %) | 1 % |
| | HB components > −80 dBc, IIP3 | 0.5 dB (flag > 0.3 dB) | 0.1 dB |

Rules:

- "Flag" means the case passes but must have an explanation in the discrepancy log (§8).
- Changing a gate tolerance requires a discrepancy-log entry with the reason. Gates are not
  loosened just to make a failing test pass.
- Currents below the absolute floor (e.g. sub-threshold leakage in the fA range) are compared in
  log space (≤ 1 % gate) instead of with an absolute floor that would make them always pass.
- The absolute current floor is never below the resolution of a double-precision solution:
  one ulp of each node voltage times the conductances attached to that node (DISC-001). For most
  devices this is far below 1e-14 A; with zero-ohm parasitics (1e3 S) it reaches ~1e-13 A.

## 5. Reference test matrix

Case definitions live in `tests/cases/*.yaml`. **The same YAML drives both sides:** it generates the
reference netlists (ngspice/VACASK/Xyce templates) and configures the pdkInspector test bench, so
the two set-ups cannot drift apart.

| Dimension | Values |
|-----------|--------|
| PDK / devices (golden list, examples) | **IHP SG13G2:** `sg13_lv_nmos`, `sg13_lv_pmos`, `sg13_hv_nmos`, `sg13_hv_pmos` (PSP), `npn13G2`, `npn13G2_5t`, `npn13G2l`, `npn13G2v`, `pnpMPA` (VBIC), `rsil`, `rppd`, `rhigh`, `cap_cmim`, `cap_rfcmim`, `cap_cmomi`. **sky130A:** `nfet_01v8`, `pfet_01v8`, `nfet_01v8_lvt`, `pfet_01v8_hvt`, one 5 V device, one poly resistor, `cap_mim_m3_1`. **gf180mcuD:** 3.3 V and 6 V NMOS/PMOS, one poly resistor, one MIM capacitor, one bipolar device. Final list frozen in VER-CAT-01. |
| Corners | DC: all corners at one bias; otherwise tt, ff, ss. |
| Temperature | −40, 27, 125 °C. |
| Geometry | minimum, typical, large; for binned models additionally both sides of two bin edges. |
| Analyses | DC: all cases. AC: tt × 3 temperatures × 2 geometries. Noise: tt, 27 °C, 2 geometries. HB: tt, 27 °C, 2 geometries, 2 bias points, single- and two-tone. |

Expected size: ≈ 500 DC cases, ≈ 150 AC cases, ≈ 60 noise cases, ≈ 40 HB cases. Golden data
compressed: < 50 MB.

## 6. Golden data workflow

```
tests/cases/*.yaml ──▶ tools/refsim/generate.py ──▶ netlists (ngspice .cir, VACASK .sim, Xyce .cir)
                                                      │
                     docker run --rm -v repo:/work hpretl/iic-osic-tools:2026.10 …
                                                      │
                                                      ▼
                    tests/golden/<group>/<case>/{<sim>.npz, netlist, meta.json}
                                                      │
       pytest (Windows, CI) ── pdkInspector runs the same case ──▶ compare with §4 tolerances
```

- `meta.json` records simulator versions (ngspice-47, Xyce 7.10, VACASK commit), OpenVAF-Reloaded
  version, PDK `versions.txt`, SHA-256 of every model file read, and all options.
- Golden data is regenerated manually (`uv run python -m tools.refsim.<generator>`) when the image, the PDKs or the
  cases change. The regeneration prints a diff report against the previous golden data. Changes are
  reviewed and committed together with the reason.
- CI never runs Docker; it compares against the committed golden data.
- The Docker image tag is pinned. Moving to a new image is a deliberate change with its own diff report.

## 7. Validation report

`pdkinspector validate --out docs/validation/<version>/` produces:

- an HTML report: summary table (device × analysis × reference → max error, pass/flag/fail), per-case
  overlay and error plots, environment information, known discrepancies;
- `summary.md`, committed to the repository, which serves as the documented accuracy reference the brief asks for;
- the report is attached to every release and linked from the application's About dialog.

## 8. Known discrepancies and limitations log

`docs/validation/discrepancies.md`, one entry per finding:

| Field | Content |
|-------|---------|
| ID | DISC-nnn |
| Cases | affected devices / analyses |
| Observation | size of the difference, plots |
| Root cause | e.g. "ngspice built-in VBIC is v1.2-based; `vbic_1p3` differs in …" |
| Decision | accepted / fixed / reported upstream |

Expected early entries: BSIM4 v4.5 cards on `bsim4v8` code vs. ngspice built-in; ngspice built-in VBIC
(level 9) vs. VBIC 1.3 Verilog-A; Xyce's own PSP/VBIC implementations.

## 9. Traceability

| Requirement | Verified by |
|-------------|-------------|
| FR-SCAN-01…07 | VER-CAT-03, VER-PKG-02 |
| FR-PARSE-01…10 | VER-PARSE-01…05 |
| FR-CAT-01…05 | VER-CAT-01, VER-CAT-02 |
| FR-EFF-01…04 | VER-EFF-01…03 |
| FR-ANA-01, -02 | VER-OSDI-01…04, VER-REF-DC, VER-SELF-01, -04, -05 |
| FR-ANA-03 | VER-UNIT-2P-*, VER-REF-AC, VER-SELF-02, -03, -06 |
| FR-ANA-04 | VER-UNIT-NOISE-*, VER-REF-NOISE, VER-SELF-07…09 |
| FR-ANA-05 | VER-UNIT-NL-05, VER-SELF-12 |
| FR-ANA-06, -07, -08 | VER-UNIT-NL-01…04, -06, VER-REF-HB, VER-SELF-10…14 |
| FR-ANA-09 | VER-REF-* (temperature dimension), VER-UNIT-NOISE-01 |
| FR-CMP-01…06 (D-8) | VER-CMP-01…06, VER-REF-* (same engine, overlays only), VER-HIC-03 (other device), VER-GUI-06 |
| FR-GUI-02, -06 | VER-GUI-05, VER-GUI-06 |
| HICUM (D-6) | VER-HIC-01…03 |
| FR-PDKV-01…05 (D-7) | VER-PDKV-01…06 |
| FR-EXP-01…05 | VER-EXP-01…03 |
| NFR-01 | VER-PKG-01 |
| NFR-02, -03 | VER-PKG-02 |
| NFR-04 | §7 validation report |

## 10. Working rules during development

1. **Test first for numerics.** The analytic test for an analysis is written before the analysis.
2. **No plot without a reference during development.** The GUI reference overlay (FR-GUI-05) is on
   by default in developer builds.
3. **Every bug becomes a regression case.**
4. **Phase gates are hard.** A phase is complete only when its VER items pass (see the plan).
5. **Definitions are cited.** Each metric's implementation cites its source (e.g. Hillbrand & Russer
   for noise parameters, Mason for U, the CMC QA guidelines for the symmetry tests, Maas for HB/Volterra)
   in the docstring and in the user documentation.
6. **Unexplained differences are not "close enough".** If a difference exceeds the tolerance, it is fixed
   or logged with its root cause.
