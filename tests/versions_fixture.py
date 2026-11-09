# SPDX-License-Identifier: GPL-3.0-or-later
"""Two versions of a small PDK for the version comparison tests (VERIFICATION §3.13).

Version A: ``hicum/`` (copy of ``examples/hicum_demo``) and ``mos/`` (the sky130 nfet fixture,
a polysilicon resistor, a capacitor and a resistor that B drops). Version B has these planned
changes and no others:

* ``npn_hicum``: model parameter ``ibeis`` + 10 % (base current up, beta down);
* corner ``hbt_wcs`` renamed ``hbt_slow``;
* ``sky130_fd_pr__nfet_01v8``: ``vth0`` + 10 mV in every bin;
* ``res_poly``: default of the instance parameter ``w`` changed (the typical geometry sets ``w``,
  so the elaborated netlist stays the same);
* ``res_gone`` removed, ``res_new`` added;
* ``caps.spice``: a comment added (file changed, device ``cap_mim`` identical).
"""

from __future__ import annotations

import shutil
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HICUM = REPO / "examples" / "hicum_demo"
SKY = REPO / "tests" / "fixtures" / "sky130"

NFET = "sky130_fd_pr__nfet_01v8"
VTH0_SHIFT = 0.01
IBEIS_A = "+ ibeis = '1.328e-19*Nx'\n"
IBEIS_B = "+ ibeis = '1.4608e-19*Nx'\n"

MOS_LIB = """\
* version-comparison fixture: sky130 nfet with resistors and a capacitor
.lib tt
.option scale=1.0u
.param mc_mm_switch=0 mc_pr_switch=0
.include "models/lod.spice"
.include "models/sky130_fd_pr__nfet_01v8__mismatch.corner.spice"
.include "models/sky130_fd_pr__nfet_01v8__tt.pm3.spice"
.include "passives.spice"
.include "caps.spice"
.endl tt
"""
PASSIVES_A = """\
.model rpoly r rsh=300
.subckt res_poly p n w=1 l=10
r1 p n rpoly l=l w=w
.ends
.subckt res_gone p n
r1 p n 1k
.ends
"""
PASSIVES_B = """\
.model rpoly r rsh=300
.subckt res_poly p n w=2 l=10
r1 p n rpoly l=l w=w
.ends
.subckt res_new p n
r1 p n 2k
.ends
"""
CAPS = """\
.subckt cap_mim p n
c1 p n 100f
.ends
"""


def write_version(root: Path, *, b: bool) -> Path:
    """Write version A (``b=False``) or B into ``root`` and return it."""
    hic, mos = root / "hicum", root / "mos"
    (mos / "models").mkdir(parents=True, exist_ok=True)
    hic.mkdir(parents=True, exist_ok=True)
    lib = (HICUM / "hicum_demo.lib").read_text(encoding="utf-8")
    mod = (HICUM / "hicum_demo_mod.lib").read_text(encoding="utf-8")
    if b:
        assert mod.count(IBEIS_A) == 1
        mod = mod.replace(IBEIS_A, IBEIS_B)
        lib = lib.replace("hbt_wcs", "hbt_slow")
    (hic / "hicum_demo.lib").write_text(lib, encoding="utf-8", newline="\n")
    (hic / "hicum_demo_mod.lib").write_text(mod, encoding="utf-8", newline="\n")
    for name in ("lod.spice", f"{NFET}__mismatch.corner.spice"):
        shutil.copyfile(SKY / name, mos / "models" / name)
    card = (SKY / f"{NFET}__tt.pm3.spice").read_text(encoding="utf-8")
    if b:
        n = card.count("+ vth0 = {")
        assert n > 10, n
        card = card.replace("+ vth0 = {", f"+ vth0 = {{{VTH0_SHIFT}+")
    (mos / "models" / f"{NFET}__tt.pm3.spice").write_text(card, encoding="utf-8", newline="\n")
    (mos / "pdk.lib").write_text(MOS_LIB, encoding="utf-8", newline="\n")
    (mos / "passives.spice").write_text(
        PASSIVES_B if b else PASSIVES_A, encoding="utf-8", newline="\n"
    )
    caps = ("* capacitor of the fixture\n" + CAPS) if b else CAPS
    (mos / "caps.spice").write_text(caps, encoding="utf-8", newline="\n")
    return root


def write_versions(tmp: Path) -> tuple[Path, Path]:
    return write_version(tmp / "pdk_a", b=False), write_version(tmp / "pdk_b", b=True)
