# SPDX-License-Identifier: GPL-3.0-or-later
"""Device cases of the front-end verification (VER-PARSE-03/05): one table for generator and tests.

A case names a PDK library section, a subcircuit, its instance parameters, the DC bias at its
ports and the temperature. Ports not listed in ``bias`` are driven with 0 V.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
PDK_DIR = REPO / ".pdk"
CONTAINER_PDK = "/work/.pdk"

SKY = "sky130A/libs.tech/ngspice/sky130.lib.spice"
GF = "gf180mcuD/libs.tech/ngspice/sm141064.ngspice"
GF_PRE = "gf180mcuD/libs.tech/ngspice/design.ngspice"
IHP_LV = "ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib"
IHP_HV = "ihp-sg13g2/libs.tech/ngspice/models/cornerMOShv.lib"
IHP_HBT = "ihp-sg13g2/libs.tech/ngspice/models/cornerHBT.lib"
IHP5_LV = "ihp-sg13cmos5l/libs.tech/ngspice/models/cornerMOSlv.lib"


@dataclass(frozen=True)
class Case:
    name: str
    entry: str  # relative to .pdk
    section: str
    subckt: str
    params: dict[str, float] = field(default_factory=dict)
    bias: dict[str, float] = field(default_factory=dict)
    preamble: tuple[str, ...] = ()
    temperature: float = 27.0
    osdi: bool = False  # the netlist uses OSDI models (needs a .spiceinit in ngspice)

    def host_entry(self) -> Path:
        return PDK_DIR / self.entry

    def host_preamble(self) -> list[Path]:
        return [PDK_DIR / p for p in self.preamble]


N = {"d": 1.0, "g": 1.0}
P18 = {"s": 1.8, "b": 1.8, "d": 0.8, "g": 0.8}

CASES: list[Case] = [
    Case("sky_nfet_01v8", SKY, "tt", "sky130_fd_pr__nfet_01v8", {"l": 0.15, "w": 1.0}, N),
    Case(
        "sky_nfet_01v8_nf2_m2", SKY, "tt", "sky130_fd_pr__nfet_01v8",
        {"l": 0.5, "w": 2.0, "nf": 2.0, "m": 2.0}, {"d": 0.9, "g": 0.8},
    ),
    Case("sky_nfet_01v8_125c", SKY, "tt", "sky130_fd_pr__nfet_01v8",
         {"l": 0.15, "w": 1.0}, N, temperature=125.0),
    Case("sky_pfet_01v8", SKY, "tt", "sky130_fd_pr__pfet_01v8", {"l": 0.15, "w": 3.0}, P18),
    Case("sky_pfet_01v8_ff", SKY, "ff", "sky130_fd_pr__pfet_01v8", {"l": 0.15, "w": 3.0}, P18),
    Case("sky_nfet_01v8_ss", SKY, "ss", "sky130_fd_pr__nfet_01v8", {"l": 0.15, "w": 1.0}, N),
    Case("sky_nfet_01v8_lvt", SKY, "tt", "sky130_fd_pr__nfet_01v8_lvt",
         {"l": 0.35, "w": 1.0}, {"d": 0.8, "g": 0.6}),
    Case("sky_pfet_01v8_hvt", SKY, "tt", "sky130_fd_pr__pfet_01v8_hvt",
         {"l": 0.15, "w": 1.0}, P18),
    Case("sky_nfet_g5v0d10v5", SKY, "tt", "sky130_fd_pr__nfet_g5v0d10v5",
         {"l": 0.5, "w": 1.0}, {"d": 3.0, "g": 2.0}),
    Case("sky_pfet_g5v0d10v5", SKY, "tt", "sky130_fd_pr__pfet_g5v0d10v5",
         {"l": 0.5, "w": 1.0}, {"s": 5.0, "b": 5.0, "d": 2.0, "g": 3.0}),
    Case("sky_npn_05v5", SKY, "tt", "sky130_fd_pr__npn_05v5_w1p00l1p00", {}, {"c": 2.0, "b": 0.8}),
    Case("sky_diode_pw2nd", SKY, "tt", "sky130_fd_pr__diode_pw2nd_05v5", {}, {"p": 0.6}),
    Case("sky_res_generic_po", SKY, "tt", "sky130_fd_pr__res_generic_po",
         {"l": 10.0, "w": 1.0}, {"t1": 0.5}),
    Case("gf_nfet_03v3", GF, "typical", "nfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"d": 1.5, "g": 1.2}, (GF_PRE,)),
    Case("gf_nfet_03v3_125c", GF, "typical", "nfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"d": 1.5, "g": 1.2}, (GF_PRE,), temperature=125.0),
    Case("gf_pfet_03v3_ss", GF, "ss", "pfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"s": 3.3, "b": 3.3, "d": 1.8, "g": 1.8}, (GF_PRE,)),
    Case("gf_nfet_06v0", GF, "typical", "nfet_06v0", {"w": 10e-6, "l": 1e-6},
         {"d": 3.0, "g": 2.5}, (GF_PRE,)),
    Case("ihp_lv_nmos", IHP_LV, "mos_tt", "sg13_lv_nmos", {"w": 1e-6, "l": 0.13e-6},
         {"d": 0.8, "g": 0.8}, osdi=True),
    Case("ihp_lv_nmos_ng2_fs", IHP_LV, "mos_fs", "sg13_lv_nmos",
         {"w": 2e-6, "l": 0.2e-6, "ng": 2.0}, {"d": 0.6, "g": 0.7}, osdi=True),
    Case("ihp_lv_pmos", IHP_LV, "mos_tt", "sg13_lv_pmos", {"w": 1e-6, "l": 0.13e-6},
         {"s": 1.2, "b": 1.2, "d": 0.4, "g": 0.4}, osdi=True),
    Case("ihp_lv_nmos_125c", IHP_LV, "mos_tt", "sg13_lv_nmos", {"w": 1e-6, "l": 0.13e-6},
         {"d": 0.8, "g": 0.8}, temperature=125.0, osdi=True),
    Case("ihp_hv_nmos", IHP_HV, "mos_tt", "sg13_hv_nmos", {"w": 1e-6, "l": 0.45e-6},
         {"d": 1.5, "g": 1.5}, osdi=True),
    Case("ihp_hbt_npn13g2", IHP_HBT, "hbt_typ", "npn13g2", {}, {"c": 1.5, "b": 0.85}),
    Case("ihp_hbt_npn13g2_m40c", IHP_HBT, "hbt_typ", "npn13g2", {}, {"c": 1.5, "b": 0.85},
         temperature=-40.0),
    Case("ihp5_lv_nmos", IHP5_LV, "mos_tt", "sg13_lv_nmos", {"w": 1e-6, "l": 0.13e-6},
         {"d": 0.8, "g": 0.8}, osdi=True),
    Case("sky_nfet_01v8_ff", SKY, "ff", "sky130_fd_pr__nfet_01v8", {"l": 0.15, "w": 1.0}, N),
    Case("sky_pfet_01v8_ss", SKY, "ss", "sky130_fd_pr__pfet_01v8", {"l": 0.15, "w": 3.0}, P18),
    Case("gf_nfet_03v3_ff", GF, "ff", "nfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"d": 1.5, "g": 1.2}, (GF_PRE,)),
    Case("gf_nfet_03v3_ss", GF, "ss", "nfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"d": 1.5, "g": 1.2}, (GF_PRE,)),
    Case("gf_pfet_03v3", GF, "typical", "pfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"s": 3.3, "b": 3.3, "d": 1.8, "g": 1.8}, (GF_PRE,)),
    Case("gf_pfet_03v3_ff", GF, "ff", "pfet_03v3", {"w": 10e-6, "l": 0.5e-6},
         {"s": 3.3, "b": 3.3, "d": 1.8, "g": 1.8}, (GF_PRE,)),
    Case("ihp_lv_nmos_ss", IHP_LV, "mos_ss", "sg13_lv_nmos", {"w": 1e-6, "l": 0.13e-6},
         {"d": 0.8, "g": 0.8}, osdi=True),
    Case("ihp_lv_nmos_ff", IHP_LV, "mos_ff", "sg13_lv_nmos", {"w": 1e-6, "l": 0.13e-6},
         {"d": 0.8, "g": 0.8}, osdi=True),
    Case("ihp_lv_pmos_ss", IHP_LV, "mos_ss", "sg13_lv_pmos", {"w": 1e-6, "l": 0.13e-6},
         {"s": 1.2, "b": 1.2, "d": 0.4, "g": 0.4}, osdi=True),
    Case("ihp_lv_pmos_ff", IHP_LV, "mos_ff", "sg13_lv_pmos", {"w": 1e-6, "l": 0.13e-6},
         {"s": 1.2, "b": 1.2, "d": 0.4, "g": 0.4}, osdi=True),
]  # fmt: skip

CASE_BY_NAME = {c.name: c for c in CASES}


def fixture_deck(device: str) -> Deck:  # noqa: F821
    """Deck of a committed sky130 fixture device (``nfet_01v8`` or ``pfet_01v8``)."""
    from pdkinspector.core.netlist.library import DeckLoader

    d = REPO / "tests" / "fixtures" / "sky130"
    text = (
        ".option scale=1.0u\n.param mc_mm_switch=0 mc_pr_switch=0\n"
        f'.include "{(d / "lod.spice").as_posix()}"\n'
        f'.include "{(d / f"sky130_fd_pr__{device}__mismatch.corner.spice").as_posix()}"\n'
        f'.include "{(d / f"sky130_fd_pr__{device}__tt.pm3.spice").as_posix()}"\n'
    )
    return DeckLoader().load_text(text, "fixture.cir")
