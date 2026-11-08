# SPDX-License-Identifier: GPL-3.0-or-later
"""Device matrix of the effects verification (VER-EFF-01) and the frozen effect table.

``uv run python -m tools.effects_matrix`` writes ``tests/golden/effects/<name>.json`` (status and
evidence of every rule per device, and the outcome of each perturbation). The statuses are a
review artefact: a change shows up as a test failure and has to be reviewed again.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from pdkinspector.core.effects import ProofResult, inspect_device, prove
from pdkinspector.core.session import DeviceUnderTest
from tools.refsim.bench_cases import (
    CASE_BY_NAME,
    OTHER_CASES,
    SKY,
    RefCase,
    build_session,
    fixture_session,
)

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "tests" / "golden" / "effects"
ALL_CASES = {**CASE_BY_NAME, **OTHER_CASES}


@dataclass(frozen=True)
class Target:
    name: str
    case: str = ""  # a case of tools.refsim.bench_cases (device, parameters, section)
    device: str = ""  # alternatively: a device of the sky130 PDK or of the fixture
    params: dict[str, float] = field(default_factory=dict)
    fixture: bool = False

    @property
    def needs_pdk(self) -> bool:
        if self.case:
            return ALL_CASES[self.case].needs_pdk
        return not self.fixture


TARGETS: tuple[Target, ...] = (
    Target(
        "sky130_nfet_fixture",
        device="sky130_fd_pr__nfet_01v8",
        params={"l": 0.15, "w": 1.0},
        fixture=True,
    ),
    Target(
        "sky130_pfet_fixture",
        device="sky130_fd_pr__pfet_01v8",
        params={"l": 0.15, "w": 3.0},
        fixture=True,
    ),
    Target("gf180_nfet_03v3", case="gf_nfet_id_vgs"),
    Target("ihp_sg13_lv_nmos", case="ihp_nmos_id_vgs"),
    Target("sky130_npn_05v5", case="sky_npn_beta"),
    Target("ihp_npn13g2", case="ihp_npn_beta"),
    Target("hicum_demo_l2", case="hic_npn_beta"),
    Target("hicum_demo_l0", case="hic_l0_beta"),
    Target("ihp_rsil", case="ihp_rsil_z"),
    Target(
        "sky130_diode_pw2nd",
        device="sky130_fd_pr__diode_pw2nd_05v5",
        params={"area": 1.0, "perim": 4.0},
    ),
)
TARGET_BY_NAME = {t.name: t for t in TARGETS}


def build(target: Target) -> DeviceUnderTest:
    if target.case:
        case = ALL_CASES[target.case]
        return build_session(case).instantiate(
            case.device, {**case.params, **target.params}, temperature=case.temperature
        )
    if target.fixture:
        return fixture_session().instantiate(target.device, target.params)
    session = build_session(RefCase(target.name, "diode.iv", "", {}, {}, entry=SKY, section="tt"))
    return session.instantiate(target.device, target.params)


def run(target: Target) -> tuple[list[dict[str, object]], list[ProofResult]]:
    """Effect table (JSON-ready) and the proof of every provable rule."""
    dut = build(target)
    view, table = inspect_device(dut)
    assert view is not None, target.name
    cache: dict[tuple[str, str], float] = {}
    rows: list[dict[str, object]] = []
    proofs: list[ProofResult] = []
    for st in table:
        row: dict[str, object] = {
            "id": st.id,
            "category": st.rule.category,
            "status": st.status,
            "evidence": [[n, v] for n, v in st.evidence],
        }
        if st.can_prove:
            res = prove(dut, view, st, cache=cache)
            proofs.append(res)
            row["proof"] = "ok" if res.ok else "FAILED"
        else:
            row["proof"] = "none"
        rows.append(row)
    return rows, proofs


def frozen(target: Target) -> dict[str, object]:
    dut = build(target)
    view, _ = inspect_device(dut)
    assert view is not None
    rows, proofs = run(target)
    return {
        "device": dut.device.name,
        "model": view.osdi,
        "effects": rows,
        "proofs_failed": [p.effect for p in proofs if not p.ok],
    }


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    pdk = (REPO / ".pdk").exists()
    for t in TARGETS:
        if t.needs_pdk and not pdk:
            print(f"skip {t.name} (no .pdk/)")
            continue
        data = frozen(t)
        (OUT / f"{t.name}.json").write_text(
            json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
        )
        print(
            t.name,
            data["model"],
            len(data["effects"]),  # type: ignore[arg-type]
            "FAILED:" if data["proofs_failed"] else "ok",
            data["proofs_failed"] or "",
        )


if __name__ == "__main__":
    main()
