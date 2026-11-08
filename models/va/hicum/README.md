# HICUM Verilog-A sources

Compiled by `models/build_models.py` into `models/osdi/*/hicum_l2.osdi` and `hicum_l0.osdi`
(no preprocessor defines). The netlist front-end binds ngspice BJT models of `level=8` to
HICUM/L2 (ngspice's built-in HICUM/L2 is the same version, 2.4.0) and `level=7` to HICUM/L0
(the level used by the ngspice ADMS/OSDI convention; the ngspice release has no HICUM/L0).

| Directory | Model | Origin | SHA-256 of the model file |
|-----------|-------|--------|---------------------------|
| `l2/` | HICUM/L2 v2.4.0, `hicumL2V2p4p0.va` | https://github.com/dwarning/VA-Models, commit 739f1674226e5d7fe781f6966592e27a7cbb97d2, `code/hicum2/vacode` (TU Dresden release with the ngspice/Xyce limiting blocks of that repository) | `cefc4a126524ed110960511c92a9269cf8aff7372878a17b8bcf60a06ce650a5` |
| `l0/` | HICUM/L0 v2.1.0 (CMC release 29.5.2023), `hicumL0_v2p1p0.va` | same commit, `code/hicum0/vacode` | `92d8b38e86582e1847d1939bd14912d89badd101230373962fb8ea3acf120897` |

The model files are unmodified. `l0/constants.h` and `l0/discipline.h` are include shims added
here (the CMC release includes these names; they include the `.vams` headers).

Licences: HICUM/L2 under the licence in its file header; HICUM/L0 under ECL-2.0
(`l0/LICENSE.txt`, `l0/NOTICE.txt`). The HICUM model was developed by Michael Schroter
(acknowledgement required by the HICUM/L2 licence; see also `THIRD_PARTY_LICENSES.md`).

Notes for users (see `docs/validation/discrepancies.md`, DISC-014 and DISC-015):

* HICUM declares its thermal node `tnode` with the electrical discipline; pdkInspector treats it
  as a temperature unknown for Newton damping (`ELECTRICAL_THERMAL_NODES`).
* Without self-heating (`flsh = 0`) the model collapses `tnode` to ground; on a five-terminal
  instance the external thermal net is then tied to ground through 1 mOhm.
