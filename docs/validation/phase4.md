# Phase 4 gate report — scanner and catalogue (2026-11-07)

**Result: PASS.** VER-CAT-01…03 pass and NFR-02 is met by a factor of ~1000. `uv run pytest`: see
382 passed, 3 skipped (two need symbolic links, one device without noise sources); ruff, ruff format and mypy clean. Tests that need the PDK
copy (`.pdk/`, `tools/refsim/fetch_pdks.py`) are skipped in CI and run locally.

## What was built (P4-1 … P4-3)

| Task | Module |
|------|--------|
| P4-1 folder walker: depth, size and file limits, symlink loops, binary/permission handling, progress, cancellation, cache | `core/scan/scanner.py` |
| P4-2 PDK layout detection, entry points, corners, per-PDK hints | `core/scan/layouts.py`, `core/catalog/hints.py`, `core/catalog/pdk_hints/*.yaml` |
| P4-3 device discovery, classification, terminal roles, parameters, geometry, corners, variants, overrides | `core/catalog/structure.py`, `catalog.py`, `overrides.py` |
| CLI | `pdkinspector scan FOLDER`, `pdkinspector list FOLDER [--class --corner --entry --helpers --corners --json]` |

## Verification

| ID | Check | Result |
|----|-------|--------|
| VER-CAT-01 | scan finds exactly the frozen device list | 4 PDKs, 21 entry files, 415 devices (sky130A 249, gf180mcuD 105, ihp-sg13g2 37, ihp-sg13cmos5l 24) frozen in `tests/golden/catalog/` |
| VER-CAT-02 | class and terminal roles | frozen per device; plus 16 well-known devices asserted independently of the frozen file (e.g. `npn13g2`: `bn` → substrate through resistor and diode; gf180 `nplus_u`: port `3` → bulk) |
| VER-CAT-03 | scanner on fixtures | depth 0…10, extension and content sniffing (case-insensitive, line start only), oversized, binary, file limit, symbolic-link loop and directory link (simulated where Windows cannot create links), permission errors, progress and cancellation (also before start), cache hit/miss/invalidation/corrupt file |
| NFR-02 | scan IHP < 5 s | IHP SG13G2 3.7 ms scan + 7 ms entry detection; sky130 (809 files, depth 4) 78 ms + 0.56 s |

"Reviewed once by hand" (VER-CAT-01): the frozen lists were reviewed by sampling the class
distribution of every PDK and the roles of every non-MOS device of gf180mcuD, ihp-sg13g2 and
ihp-sg13cmos5l and the odd-role list of sky130A. Corrections that review caused: capacitors do not
count as connections for roles; weak structures defer to the name (sky130 MOM capacitors);
passive extra ports tied in through junction diodes are bulk (gf180 resistors); the IHP Schottky
diode class (hint); gf180mcu device families per corner (addons). Please re-review the golden lists
if a particular device matters to you; the sidecar file corrects roles and classes without code.

## Known limits (not defects)

- Exotic multi-plate sky130 `cap_vpp_*` devices with four ports get plausible but unverified
  roles (`c0`/`m4` → `n`/`p`, `c1` aux); override per PDK if needed.
- `special_pfet_pass` (sky130) is a PDK defect (DISC-005); it appears with class from its name and
  `aux` roles.
- Devices coming from a dependency section (gf180 `sm141064_mim.ngspice` loads `typical`) are
  listed again in that entry.
- Geometry limits come from model cards, bins or `lmin/wmin` parameters; PDKs that publish limits
  elsewhere (documentation only) show none.
