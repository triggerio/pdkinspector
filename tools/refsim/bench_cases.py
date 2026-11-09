# SPDX-License-Identifier: GPL-3.0-or-later
# ruff: noqa: E501
"""Reference cases of the test benches (VER-REF-DC / VER-REF-AC): one table for generator and tests.

Each case runs one bench on one device with explicit settings. ``plan`` turns the case into explicit
sweeps/AC runs with absolute port voltages; the ngspice generator simulates exactly that on the
same flat netlist the engine uses, so the two sides cannot drift apart.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pdkinspector.core.export.reference import AcRun, Plan, Sweep, plan_bench
from pdkinspector.core.scan.layouts import EntryPoint, detect_entries
from pdkinspector.core.scan.scanner import ScanLimits, scan_folder
from pdkinspector.core.session import DeviceUnderTest, Session

from .parse_cases import PDK_DIR, REPO

OSDI_WIN = REPO / "models" / "osdi" / "win_x64"
FIXTURE = REPO / "tests" / "fixtures" / "sky130"
LIB_DIR = REPO / "tools" / "refsim" / "work" / "bench_lib"

SKY = "sky130A/libs.tech/ngspice/sky130.lib.spice"
GF = "gf180mcuD/libs.tech/ngspice/sm141064.ngspice"
GF_PRE = "gf180mcuD/libs.tech/ngspice/design.ngspice"
IHP_LV = "ihp-sg13g2/libs.tech/ngspice/models/cornerMOSlv.lib"
IHP_HBT = "ihp-sg13g2/libs.tech/ngspice/models/cornerHBT.lib"
IHP_RES = "ihp-sg13g2/libs.tech/ngspice/models/cornerRES.lib"
IHP_CAP = "ihp-sg13g2/libs.tech/ngspice/models/cornerCAP.lib"
IHP_HV = "ihp-sg13g2/libs.tech/ngspice/models/cornerMOShv.lib"
GF_BB = "gf180mcuD/libs.tech/ngspice/smbb000149.ngspice"
NFET = "sky130_fd_pr__nfet_01v8"
PFET = "sky130_fd_pr__pfet_01v8"
NPN = "sky130_fd_pr__npn_05v5_w1p00l1p00"

DC_ID_VGS = {"vgs": {"start": 0.0, "stop": "vdd", "points": 37}, "vds": [0.1, "0.5*vdd", "vdd"]}
DC_ID_VDS = {"vds": {"start": 0.0, "stop": "vdd", "points": 37}, "vgs": ["0.6*vdd", "vdd"]}
AC_FREQ = {"start": 1e6, "stop": 1e12, "points": 61, "log": True}  # 10 points/decade


@dataclass(frozen=True)
class RefCase:
    name: str
    bench: str
    device: str
    params: dict[str, float] = field(default_factory=dict)
    settings: dict[str, Any] = field(default_factory=dict)
    # "fixture": the committed sky130 excerpt, "pdk": the full PDK copy, "demo": a library under
    # examples/ (entry relative to examples/)
    source: str = "pdk"
    entry: str = ""  # relative to .pdk
    section: str = "tt"
    preamble: tuple[str, ...] = ()
    temperature: float = 27.0
    osdi: bool = False  # the netlist uses OSDI models

    @property
    def needs_pdk(self) -> bool:
        return self.source == "pdk"


def _fx(name: str, bench: str, device: str, params: dict[str, float], settings: dict[str, Any],
        temperature: float = 27.0) -> RefCase:  # fmt: skip
    return RefCase(name, bench, device, params, settings, "fixture", temperature=temperature)


def _pdk(name: str, bench: str, entry: str, section: str, device: str, params: dict[str, float],
         settings: dict[str, Any], *, pre: tuple[str, ...] = (), temperature: float = 27.0,
         osdi: bool = False) -> RefCase:  # fmt: skip
    return RefCase(
        name, bench, device, params, settings, "pdk", entry, section, pre, temperature, osdi
    )


def _demo(name: str, bench: str, device: str, params: dict[str, float], settings: dict[str, Any],
          *, section: str = "hbt_typ", temperature: float = 27.0) -> RefCase:  # fmt: skip
    """A case on the HICUM demonstration library (committed, runs everywhere)."""
    return RefCase(
        name, bench, device, params, settings, "demo", HICUM_DEMO, section, (), temperature
    )


HICUM_DEMO = "hicum_demo/hicum_demo.lib"
EXAMPLES = REPO / "examples"
HIC = "npn_hicum"
HIC_DC = {"vbe": {"start": 0.5, "stop": 1.0, "points": 26}, "vce": 1.5}
N15 = {"l": 0.15, "w": 1.0}
P15 = {"l": 0.15, "w": 3.0}
NF_FREQ = {"start": 1e7, "stop": 1e11, "points": 41, "log": True}  # 10 points/decade
NOISE_F = {"vgs": 1.0, "vds": 0.9, "freq": {"start": 1.0, "stop": 1e10, "points": 51, "log": True}}
NF_MOS = {"vgs": 1.0, "vds": 0.9, "freq": NF_FREQ}
BJT_AC = {"vbe": 0.8, "vce": 1.5, "freq": AC_FREQ}
B_RV = {"v": {"start": -3.0, "stop": 3.0, "points": 61}}
B_CV = {"v": {"start": -3.0, "stop": 3.0, "points": 31}, "freq": 1e6}

CASES: list[RefCase] = [
    # --- sky130 fixture: DC and AC, CI-safe -------------------------------------------------
    _fx("sky_nfet_id_vgs", "mos.id_vgs", NFET, N15, DC_ID_VGS),
    _fx("sky_nfet_id_vgs_125c", "mos.id_vgs", NFET, N15, DC_ID_VGS, 125.0),
    _fx("sky_nfet_id_vgs_m40c", "mos.id_vgs", NFET, N15, DC_ID_VGS, -40.0),
    _fx("sky_nfet_id_vds", "mos.id_vds", NFET, {"l": 0.5, "w": 2.0}, DC_ID_VDS),
    _fx("sky_pfet_id_vgs", "mos.id_vgs", PFET, P15, DC_ID_VGS),
    _fx("sky_pfet_id_vds", "mos.id_vds", PFET, {"l": 0.5, "w": 4.0}, DC_ID_VDS),
    _fx("sky_nfet_mag", "mos.mag", NFET, N15, {"vgs": 1.0, "vds": 0.9, "freq": AC_FREQ}),
    _fx("sky_nfet_mag_125c", "mos.mag", NFET, N15, {"vgs": 1.0, "vds": 0.9, "freq": AC_FREQ}, 125.0),
    _fx("sky_pfet_mag", "mos.mag", PFET, P15, {"vgs": 1.0, "vds": 0.9, "freq": AC_FREQ}),
    # --- PDK copy: all families ---------------------------------------------------------------
    _pdk("sky_npn_beta", "bjt.beta", SKY, "tt", NPN, {}, {"vbe": {"start": 0.4, "stop": 0.9, "points": 26}, "vce": 2.0}),
    _pdk("sky_npn_mag", "bjt.mag", SKY, "tt", NPN, {}, {"vbe": 0.8, "vce": 2.0, "freq": AC_FREQ}),
    _pdk("sky_nfet_ss", "mos.id_vgs", SKY, "ss", NFET, N15, DC_ID_VGS),
    _pdk("sky_nfet_ff", "mos.id_vgs", SKY, "ff", NFET, N15, DC_ID_VGS),
    _pdk("sky_res_z", "res.z_vs_f", SKY, "tt", "sky130_fd_pr__res_generic_po", {"l": 10.0, "w": 1.0},
         {"freq": {"start": 1e6, "stop": 1e11, "points": 51, "log": True}}),
    _pdk("gf_nfet_id_vgs", "mos.id_vgs", GF, "typical", "nfet_03v3", {"l": 0.5e-6, "w": 10e-6}, DC_ID_VGS, pre=(GF_PRE,)),
    _pdk("gf_pfet_id_vds", "mos.id_vds", GF, "typical", "pfet_03v3", {"l": 0.5e-6, "w": 10e-6}, DC_ID_VDS, pre=(GF_PRE,)),
    _pdk("gf_nfet_mag", "mos.mag", GF, "typical", "nfet_03v3", {"l": 0.5e-6, "w": 10e-6},
         {"vgs": 1.8, "vds": 1.65, "freq": AC_FREQ}, pre=(GF_PRE,)),
    _pdk("ihp_nmos_id_vgs", "mos.id_vgs", IHP_LV, "mos_tt", "sg13_lv_nmos", {"l": 0.13e-6, "w": 1e-6}, DC_ID_VGS, osdi=True),
    _pdk("ihp_nmos_id_vgs_125c", "mos.id_vgs", IHP_LV, "mos_tt", "sg13_lv_nmos", {"l": 0.13e-6, "w": 1e-6}, DC_ID_VGS, temperature=125.0, osdi=True),
    _pdk("ihp_pmos_id_vds", "mos.id_vds", IHP_LV, "mos_tt", "sg13_lv_pmos", {"l": 0.13e-6, "w": 1e-6}, DC_ID_VDS, osdi=True),
    _pdk("ihp_nmos_mag", "mos.mag", IHP_LV, "mos_tt", "sg13_lv_nmos", {"l": 0.13e-6, "w": 1e-6},
         {"vgs": 0.8, "vds": 0.6, "freq": AC_FREQ}, osdi=True),
    _pdk("ihp_npn_beta", "bjt.beta", IHP_HBT, "hbt_typ", "npn13g2", {}, {"vbe": {"start": 0.5, "stop": 0.95, "points": 24}, "vce": 1.5}),
    _pdk("ihp_npn_beta_m40c", "bjt.beta", IHP_HBT, "hbt_typ", "npn13g2", {}, {"vbe": {"start": 0.5, "stop": 0.95, "points": 24}, "vce": 1.5}, temperature=-40.0),
    _pdk("ihp_npn_mag", "bjt.mag", IHP_HBT, "hbt_typ", "npn13g2", {}, BJT_AC),
    _pdk("ihp_npn_mag_isothermal", "bjt.mag", IHP_HBT, "hbt_typ", "npn13g2", {"selft": 0.0}, BJT_AC),
    _pdk("ihp_rsil_z", "res.z_vs_f", IHP_RES, "res_typ", "rsil", {}, {"freq": {"start": 1e6, "stop": 1e11, "points": 51, "log": True}}),
    _pdk("ihp_rfcmim_q", "cap.q_vs_f", IHP_CAP, "cap_typ", "cap_rfcmim", {}, {"freq": {"start": 1e6, "stop": 1e11, "points": 51, "log": True}}),
    # --- noise (VER-REF-NOISE) ----------------------------------------------------------------
    _fx("sky_nfet_nf", "mos.nf", NFET, {"l": 0.5, "w": 10.0}, NF_MOS),
    _fx("sky_nfet_noise", "mos.noise", NFET, {"l": 0.5, "w": 10.0}, NOISE_F),
    _fx("sky_pfet_nf", "mos.nf", PFET, {"l": 0.5, "w": 20.0}, NF_MOS),
    _pdk("sky_npn_nf", "bjt.nf", SKY, "tt", NPN, {}, {"vbe": 0.75, "vce": 2.0, "freq": NF_FREQ}),
    _pdk("sky_npn_noise", "bjt.noise", SKY, "tt", NPN, {}, {"vbe": 0.75, "vce": 2.0, "freq": NOISE_F["freq"]}),
    _pdk("gf_nfet_nf", "mos.nf", GF, "typical", "nfet_03v3", {"l": 0.5e-6, "w": 10e-6}, {"vgs": 1.2, "vds": 1.65, "freq": NF_FREQ}, pre=(GF_PRE,)),
    _pdk("ihp_nmos_nf", "mos.nf", IHP_LV, "mos_tt", "sg13_lv_nmos", {"l": 0.13e-6, "w": 1e-6, "ng": 4.0}, {"vgs": 0.7, "vds": 0.6, "freq": NF_FREQ}, osdi=True),
    _pdk("ihp_nmos_noise", "mos.noise", IHP_LV, "mos_tt", "sg13_lv_nmos", {"l": 0.13e-6, "w": 1e-6}, {"vgs": 0.7, "vds": 0.6, "freq": NOISE_F["freq"]}, osdi=True),
    _pdk("ihp_npn_nf", "bjt.nf", IHP_HBT, "hbt_typ", "npn13g2", {}, {"vbe": 0.85, "vce": 1.5, "freq": NF_FREQ}),
    _pdk("ihp_npn_nf_isothermal", "bjt.nf", IHP_HBT, "hbt_typ", "npn13g2", {"selft": 0.0}, {"vbe": 0.85, "vce": 1.5, "freq": NF_FREQ}),
    _pdk("sky_res_noise", "res.noise", SKY, "tt", "sky130_fd_pr__res_generic_po", {"l": 10.0, "w": 1.0}, {"freq": NOISE_F["freq"]}),
    _pdk("ihp_rsil_noise", "res.noise", IHP_RES, "res_typ", "rsil", {}, {"freq": NOISE_F["freq"]}),
    # --- behavioural (voltage-dependent) resistors and capacitors: ngspice B sources ------------
    _pdk("sky_res_high_po_r", "res.r_vs_v", SKY, "tt", "sky130_fd_pr__res_high_po_0p35", {"l": 10.0}, B_RV),
    _pdk("sky_res_high_po_noise", "res.noise", SKY, "tt", "sky130_fd_pr__res_high_po_0p35", {"l": 10.0}, {"freq": NOISE_F["freq"]}),
    _pdk("sky_res_iso_pw_r", "res.r_vs_v", SKY, "tt", "sky130_fd_pr__res_iso_pw", {"l": 10.0}, {**B_RV, "vb": -1.0}),
    _pdk("sky_cap_var_c", "cap.c_vs_v", SKY, "tt", "sky130_fd_pr__cap_var_lvt", {}, B_CV),
    _pdk("sky_nfet_20v0_id_vds", "mos.id_vds", SKY, "tt", "sky130_fd_pr__nfet_20v0", {}, DC_ID_VDS),
    _pdk("gf_nfet_dss_id_vds", "mos.id_vds", GF, "typical", "nfet_03v3_dss", {"l": 0.5e-6, "w": 10e-6}, DC_ID_VDS, pre=(GF_PRE,)),
    _pdk("gf_nfet_asym_id_vds", "mos.id_vds", GF_BB, "typical", "nfet_10v0_asym", {}, DC_ID_VDS, pre=(GF_PRE,)),
    _pdk("gf_ppolyf_u_r", "res.r_vs_v", GF, "typical", "ppolyf_u", {"r_length": 10e-6, "r_width": 1e-6}, B_RV, pre=(GF_PRE,)),
    _pdk("gf_ppolyf_u_noise", "res.noise", GF, "typical", "ppolyf_u", {"r_length": 10e-6, "r_width": 1e-6}, {"freq": NOISE_F["freq"]}, pre=(GF_PRE,)),
    _pdk("gf_cap_nmos_c", "cap.c_vs_v", GF, "typical", "cap_nmos_06v0", {"c_length": 10e-6, "c_width": 10e-6}, B_CV, pre=(GF_PRE,)),
    _pdk("ihp_svaricap_c", "cap.c_vs_v", IHP_HV, "mos_tt", "sg13_hv_svaricap", {}, B_CV, osdi=True),
    # --- HICUM/L2 demonstration card: OSDI HICUM/L2 v2.4.0 vs ngspice's built-in level 8 -------
    _demo("hic_npn_beta", "bjt.beta", HIC, {}, HIC_DC),
    _demo("hic_npn_beta_isothermal", "bjt.beta", HIC, {"selft": 0.0}, HIC_DC),
    _demo("hic_npn_beta_125c", "bjt.beta", HIC, {"selft": 0.0}, HIC_DC, temperature=125.0),
    _demo("hic_npn_beta_m40c", "bjt.beta", HIC, {"selft": 0.0}, HIC_DC, temperature=-40.0),
    _demo("hic_npn_beta_wcs_nx4", "bjt.beta", HIC, {"nx": 4.0}, HIC_DC, section="hbt_wcs"),
    _demo("hic_npn_mag", "bjt.mag", HIC, {}, BJT_AC),
    _demo("hic_npn_mag_isothermal", "bjt.mag", HIC, {"selft": 0.0}, BJT_AC),
    _demo("hic_npn5t_mag", "bjt.mag", "npn_hicum_5t", {}, BJT_AC),
    _demo("hic_npn_nf", "bjt.nf", HIC, {"selft": 0.0}, {"vbe": 0.85, "vce": 1.5, "freq": NF_FREQ}),
    _demo("hic_npn_noise", "bjt.noise", HIC, {"selft": 0.0}, {"vbe": 0.8, "vce": 1.5, "freq": NOISE_F["freq"]}),
]  # fmt: skip
CASE_BY_NAME = {c.name: c for c in CASES}
#: cases without an ngspice reference (ngspice has no HICUM/L0); used by the effects matrix
OTHER_CASES = {c.name: c for c in (_demo("hic_l0_beta", "bjt.beta", "npn_hicum_l0", {}, HIC_DC),)}


# --- sessions ------------------------------------------------------------------------------------
def fixture_session() -> Session:
    """Session on the committed sky130 excerpt (binned BSIM4 nfet/pfet, ``.option scale=1u``)."""
    LIB_DIR.mkdir(parents=True, exist_ok=True)
    # includes relative to the library file: its text (and the SHA-256 the reference decks
    # record) does not depend on where the repository is checked out
    rel = Path(os.path.relpath(FIXTURE, LIB_DIR)).as_posix()
    inc = ".option scale=1.0u\n.param mc_mm_switch=0 mc_pr_switch=0\n"
    inc += f'.include "{rel}/lod.spice"\n'
    for dev in ("nfet_01v8", "pfet_01v8"):
        inc += f'.include "{rel}/sky130_fd_pr__{dev}__mismatch.corner.spice"\n'
        inc += f'.include "{rel}/sky130_fd_pr__{dev}__tt.pm3.spice"\n'
    (LIB_DIR / "fixture.lib").write_text(
        f".lib tt\n{inc}.endl tt\n", encoding="utf-8", newline="\n"
    )
    (entry,) = [e for e in detect_entries(scan_folder(LIB_DIR)) if e.kind == "corner-library"]
    return Session(entry, "tt", osdi_dir=OSDI_WIN)


def _entry(rel: str) -> EntryPoint:
    path = PDK_DIR / rel
    res = scan_folder(path.parent, ScanLimits(max_depth=0))
    return next(e for e in detect_entries(res) if e.path == path)


def build_session(case: RefCase) -> Session:
    if case.source == "fixture":
        return fixture_session()
    if case.source == "demo":
        path = EXAMPLES / case.entry
        res = scan_folder(path.parent, ScanLimits(max_depth=0))
        demo = next(e for e in detect_entries(res) if e.path == path)
        return Session(demo, case.section, osdi_dir=OSDI_WIN)
    entry = _entry(case.entry)
    if case.preamble:
        entry.preamble = [PDK_DIR / p for p in case.preamble]
    return Session(entry, case.section, osdi_dir=OSDI_WIN)


def case_path(name: str) -> Path:
    return REPO / "tests" / "golden" / "bench" / name


def plan(case: RefCase, dut: DeviceUnderTest) -> Plan:
    return plan_bench(case.bench, dut, case.settings)


__all__ = ["AcRun", "Plan", "Sweep", "plan"]
