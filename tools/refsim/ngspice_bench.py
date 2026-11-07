# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden data for the test benches (VER-REF-DC / VER-REF-AC), simulated by ngspice.

``uv run python -m tools.refsim.ngspice_bench [case ...]`` writes, for every case of
:mod:`tools.refsim.bench_cases`, ``tests/golden/bench/<case>.npz`` (terminal currents of the DC
sweeps, Y matrices of the AC runs), ``<case>.cir`` (the exact deck) and updates ``meta.json``.
The deck contains the flat netlist the engine itself simulates (``core/export/ngspice.py``), the
ideal bias sources of ``DeviceUnderTest.source_plan`` and the sweeps of the case's plan.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

import numpy as np

from pdkinspector.core.export.reference import noise_vectors, reference_netlist
from pdkinspector.core.session import DeviceUnderTest

from .bench_cases import CASE_BY_NAME, CASES, Plan, RefCase, build_session, case_path, plan
from .docker import REPO, run_in_container, tool_versions

WORK = REPO / "tools" / "refsim" / "work" / "bench"
GOLDEN = REPO / "tests" / "golden" / "bench"
OSDI_FILES = ("psp103", "psp103_nqs", "mosvar", "cap_cmomi", "cap_cmomf", "r3_cmc")


def instantiate(case: RefCase) -> tuple[DeviceUnderTest, Plan]:
    session = build_session(case)
    dut = session.instantiate(case.device, case.params, temperature=case.temperature)
    return dut, plan(case, dut)


def deck(case: RefCase, dut: DeviceUnderTest, pl: Plan) -> str:
    """The complete ngspice deck of a case (the exported reference netlist)."""
    del pl  # the exported netlist plans the bench itself: exactly what a user gets (VER-EXP-02)
    return reference_netlist(case.bench, dut, case.settings)


def _table(path: Path) -> np.ndarray:
    rows = [ln.split() for ln in path.read_text(encoding="utf-8").splitlines()[1:] if ln.strip()]
    return np.array([[float(x) for x in r] for r in rows])


def run(cases: list[RefCase]) -> dict[str, dict[str, object]]:
    if WORK.exists():
        shutil.rmtree(WORK)
    GOLDEN.mkdir(parents=True, exist_ok=True)
    prepared: dict[str, tuple[DeviceUnderTest, Plan, str]] = {}
    script = []
    spiceinit = "".join(f"osdi /work/models/osdi/linux_x64/{n}.osdi\n" for n in OSDI_FILES)
    for case in cases:
        dut, pl = instantiate(case)
        text = deck(case, dut, pl)
        prepared[case.name] = (dut, pl, text)
        d = WORK / case.name
        d.mkdir(parents=True)
        (d / "deck.cir").write_text(text, encoding="utf-8", newline="\n")
        if case.osdi:
            (d / ".spiceinit").write_text(spiceinit, encoding="utf-8", newline="\n")
        rel = d.relative_to(REPO).as_posix()
        script.append(f"cd /work/{rel} && timeout 600 ngspice -b deck.cir > out.txt 2>&1")
    (WORK / "run.sh").write_text("\n".join(script) + "\ntrue\n", encoding="utf-8", newline="\n")
    res = run_in_container("bash /work/tools/refsim/work/bench/run.sh", REPO, timeout=7200)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-2000:])
    meta: dict[str, dict[str, object]] = {}
    for case in cases:
        dut, pl, text = prepared[case.name]
        d = WORK / case.name
        arrays: dict[str, np.ndarray] = {}
        for k, sw in enumerate(pl.sweeps):
            t = _table(d / f"sw_{k}.txt")
            if len(t) != len(sw.values):
                raise RuntimeError(f"{case.name}: sweep {sw.key} gave {len(t)} points")
            for n, r in enumerate(sw.out_roles):
                arrays[f"{sw.key}|i_{r}"] = -t[:, 2 * n + 1]  # current into the device
            arrays[f"{sw.key}|values"] = t[:, 0]
        for k, ac in enumerate(pl.ac):
            if ac.noise:
                t = _table(d / f"sp_{k}.txt")
                if len(t) != len(ac.freqs):
                    raise RuntimeError(f"{case.name}: sp run gave {len(t)} points")
                names_ = noise_vectors(len(ac.ports))
                for idx, nm in enumerate(names_):
                    arrays[f"{ac.key}|{nm}"] = t[:, 3 * idx + 1] + 1j * t[:, 3 * idx + 2]
                arrays[f"{ac.key}|freq"] = t[:, 0]
                nz = _table(d / f"nz_{k}.txt")
                if len(nz) != len(ac.freqs):
                    raise RuntimeError(f"{case.name}: .noise run gave {len(nz)} points")
                arrays[f"{ac.key}|onoise"] = nz[:, 1]  # V/sqrt(Hz) across 1 kohm
                continue
            y = np.zeros((len(ac.freqs), len(ac.ports), len(ac.ports)), dtype=complex)
            for j in range(len(ac.ports)):
                t = _table(d / f"ac_{k}_{j}.txt")
                if len(t) != len(ac.freqs):
                    raise RuntimeError(f"{case.name}: AC run gave {len(t)} points")
                for i in range(len(ac.ports)):
                    y[:, i, j] = -(t[:, 3 * i + 1] + 1j * t[:, 3 * i + 2])  # Y_ij = -i(v_i)
            arrays[f"{ac.key}|freq"] = t[:, 0]
            arrays[f"{ac.key}|y"] = y
        np.savez_compressed(case_path(case.name).with_suffix(".npz"), **arrays)
        case_path(case.name).with_suffix(".cir").write_text(text, encoding="utf-8", newline="\n")
        meta[case.name] = {
            "bench": case.bench,
            "device": case.device,
            "temperature": case.temperature,
            "deck_sha256": hashlib.sha256(text.encode()).hexdigest(),
        }
        print(f"{case.name:26s} ok")
    return meta


def main(argv: list[str]) -> int:
    cases = [CASE_BY_NAME[a] for a in argv] if argv else CASES
    new = run(cases)
    path = GOLDEN / "meta.json"
    old = json.loads(path.read_text(encoding="utf-8"))["cases"] if path.exists() else {}
    old.update(new)
    payload = {"simulator": tool_versions().get("ngspice"), "cases": old}
    path.write_text(json.dumps(payload, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
