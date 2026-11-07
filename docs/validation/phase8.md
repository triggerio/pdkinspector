# Phase 8 gate — effects inspection

Date: 2026-11-07. Rule engine, six rule files, effects panel with "prove it", CLI `effects`.

| Requirement | Evidence |
|---|---|
| FR-EFF-01 status table | `core/effects/engine.py`: modelled / switched off / not in this model / unknown |
| FR-EFF-02 evidence | every row lists the effective parameter values (model card + instance + defaults read from the instantiated OSDI model); `~x` shows a PSP103 parameter family |
| FR-EFF-03 declarative rules | `core/effects/rules/{bsim4v8,psp103,vbic_1p3,r3_cmc,diode,bjt}.yaml` (+ `probes.yaml`); expressions are parsed with a whitelist (comparison, boolean, `+ - * / **`, `abs min max sqrt`, `fam()`), never `eval` |
| FR-EFF-04 perturbation | `perturb` block per rule; run by `prove()` (GUI "Prove it" / "Prove all", CLI `--prove`) |
| VER-EFF-01 | `tests/unit/test_effects.py` (sky130 fixture nfet, generic BJT, diode) and `tests/integration/test_effects_pdks.py` (8 devices: sky130 nfet/pfet fixture, GF180 nfet_03v3, IHP sg13_lv_nmos (PSP103), sky130 npn (SPICE BJT), IHP npn13g2 (VBIC 5t), IHP rsil (R3_CMC), sky130 diode): **all 131 provable rule/device pairs pass**; the status and evidence of every rule is frozen in `tests/golden/effects/*.json` |
| VER-EFF-02 | `tools/effects_sensitivity.py`: every given parameter ±10 % on 7–17 standard probes; the influential parameters no rule references are binning coefficients (automatic), or listed with a reason in `tests/golden/effects/ignored_parameters.yaml`; `test_influential_parameters_are_covered_or_ignored` fails if a new one appears |
| VER-EFF-03 | `docs/validation/effects_review.md`: automated part (every parameter a rule relies on is *used* in the Verilog-A source: `tools/effects_review.py`, test) and the checklist; **the manual sign-off against the printed manuals is still to be done by a person** (the manuals are not in the repository, the review used the normative Verilog-A sources) |

Rules: bsim4v8 26, psp103 21, vbic_1p3 20, bjt 18, r3_cmc 13, diode 11 (109 in total, 95 with a
perturbation block, 8 "not in this model").

## What the perturbations taught us (all recorded in the rule `note`s)

* **Defaults hide inside the model.** `get_param` before `setup_model` returns 0; after it, the
  defaults. The diode's recombination current only exists if `isr` is *given*
  (`$param_given`), whatever its default 1e-14: rules can test `given_<name>`.
* **PSP103 geometry scaling.** The cards give `themuo, themul, themuw …`, not `themu`; the local
  parameters are computed. Rules use `fam(themu)` / `"~themu"` (family `""`, `o`, `l`, `w`, `lw`).
* **PSP103 has no gate resistor** (`RG` is only an operating-point output), and the compiled
  `psp103` has no thermal node.
* **SPICE BJT `RTH0` is declared and never used** — no self-heating (found by VER-EFF-03 helper
  and by the perturbation having no effect).
* **IKF of level-3 diodes (sky130) has no effect on the DC current** in this build.
* **R3_CMC**: `ECRIT = 1000 V/µm` and `DP = 1000 V` (card values of IHP `rsil`) switch velocity
  saturation and depletion off in practice; self-heating needs the *instance* switch `sw_et`
  (IHP `rsil` sets it to 0); `DFINF = 1e-4` disables the depleted fraction.
* **BSIM4 stress parameters** (SA/SB), junction areas (AS/AD/PS/PD) are zero for the default
  instance; the proofs set them (`with`, only for modelled effects).
* **GIDL, breakdown, quasi-saturation** are invisible at nominal bias on most cards: the proof
  uses a documented stress setting (`with`) and says so.

## Not done / limits

* No manual comparison against the printed manuals (see VER-EFF-03).
* Passive R/C built-ins (ideal resistor with TC1/TC2, capacitors) and the capacitor models
  (`cap_cmomi`, `mosvar`) have no rule files yet.
* Effects of *netlist-level* features (subcircuit resistors around the model, mismatch/statistics
  switches) are outside the compact model and not listed.
* The effects panel is checked offscreen only.
