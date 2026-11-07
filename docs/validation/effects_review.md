# Effects rules review (VER-EFF-03)

Scope: `src/pdkinspector/core/effects/rules/*.yaml` against the models as implemented.
Reviewer's note: the printed manuals (BSIM4 4.8, PSP 103.8, VBIC 1.3, R3_CMC 1.0) are not in the
repository and were not available offline. The review below is therefore against the *normative
Verilog-A sources* in `models/va` (which the manuals describe) plus measured behaviour
(perturbation). A person still has to tick the manual column.

## Automated part (runs in CI)

* every parameter a rule uses (evidence, `modelled_if`, `available_if`, perturbations) exists in the
  compiled OSDI descriptor (`test_rule_parameters_exist_in_the_compiled_models`);
* every such parameter is used (not only declared) in the Verilog-A source
  (`tools/effects_review.py`, `test_rule_parameters_are_implemented_in_the_verilog_a_sources`);
* every probe named by a rule exists for its device class; every rule has an `expect_change`;
* every perturbation reacts as stated on the 8 golden devices (VER-EFF-01);
* influential parameters without a rule are covered or explicitly ignored (VER-EFF-02).

## Findings that changed rules

| Model | Finding | Change |
|---|---|---|
| bjt | `RTH0` declared, never used (no thermal node) | self-heating is "not in this model" |
| bjt | no avalanche current in Gummel-Poon | "not in this model" |
| diode | ISR only used if given | `given_isr` in the condition |
| diode | IKF no effect on DC current at level 3 | `available_if: level == 1` |
| psp103 | geometry scaling: `themuo, themul, …` are the card parameters | parameter families (`fam`, `~`) |
| psp103 | `RG` only an operating-point output; no thermal node | "not in this model" |
| psp103 | NQS only in `psp103_nqs` library | rule on `osdi_psp103_nqs` |
| vbic_1p3 | self-heating needs instance `sw_et` (5t/4t have the `dt` node) | `rth > 0 and sw_et > 0` |
| r3_cmc | `ecrit`/`dp` at their bounds switch effects off; `sw_et` instance switch; `dfinf` | conditions `ecrit < 100`, `dp < 100 and dfinf > 0.001`, `sw_et > 0` |
| bsim4v8 | sensitivity sweep found DVT0/DVT1, NFACTOR/CDSC*, KETA/A0 uncovered | rules `short_channel`, `subthreshold`, `bulk_charge` |
| psp103 | CT/CTG, NP/LP1/LP2 uncovered | rules `interface_traps`, `pocket_implant` |

## Checklist (to be signed off against the manuals)

Per model: the effect list is complete for the characteristics the tool shows; each effect's
parameters are those the manual names for it; the switch semantics (what turns it off) match.

| Model | Rules | Verilog-A cross-check | Manual cross-check | Reviewer / date |
|---|---|---|---|---|
| bsim4v8 | 26 | done (automated) | open | |
| psp103 | 21 | done (automated) | open | |
| vbic_1p3 | 20 | done (automated) | open | |
| r3_cmc | 13 | done (automated) | open | |
| diode | 11 | done (automated) | open | |
| bjt | 18 | done (automated) | open | |

Known simplifications to confirm in the manual review: BSIM4 `thermal_noise` is always
"modelled" (TNOIMOD 0/1/2 all have channel thermal noise); BSIM4 `mobility_degradation` counts
UA/UB/UC only (MOBMOD 1/2/3 use other parameters too); VBIC `quasi_saturation` is the epilayer
resistance RCI (the bias dependence needs VO, GAMM, HRCF); R3 `substrate_junction_leakage` has no
visible effect on the golden device (ISA, ISP are zero).
