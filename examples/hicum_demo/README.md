# HICUM demonstration library

Open this folder in pdkInspector (`pdkinspector-gui examples/hicum_demo`) to try the HICUM
support. **This is not a process model.**

* `hicum_demo.lib`: corner library with the sections `hbt_typ` (nominal), `hbt_bcs`, `hbt_wcs`.
* `hicum_demo_mod.lib`: the devices
  * `npn_hicum` (c b e bn): HICUM/L2 v2.4.0 (`level=8`), parameters `Nx` (emitter count,
    linear area scaling), `selft` (self-heating 0/1), `dtemp`, `m`;
  * `npn_hicum_5t` (c b e bn t): the same with the thermal node as a terminal;
  * `npn_hicum_l0` (c b e bn): a rough HICUM/L0 v2.1.0 counterpart (`level=7`), for
    model-to-model comparisons (Compare -> "Other device"). It is not an extraction: it
    follows the L2 card within about 15 % at low and medium current and differs more in high
    injection.

The HICUM/L2 parameter values are the example test set of ngspice
(`examples/hicum2/model-card-examples.lib`, HICUM group of TU Dresden). The corner factors
(`hic_is`, `hic_cj`, `hic_t0`, `hic_r`) and the Nx scaling are made up for the demonstration.

With self-heating and the card's thermal resistance (1.1 kK/W at Nx = 1) the device runs away
thermally above roughly Vbe = 0.85 V at Vce = 2-3 V; the benches use lower drive.

ngspice (built-in HICUM/L2, level 8) simulates `npn_hicum` and `npn_hicum_5t` directly; the
reference benches in `tests/golden/bench/hic_*` were produced that way.
