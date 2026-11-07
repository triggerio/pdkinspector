# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden data: diode I-V and small-signal from ngspice's built-in diode (method C).

The OSDI ``diode`` model (VACASK ``devices/spice/diode.va``) is generated from the ngspice
diode C code, so ngspice-47's built-in diode with the same parameters is an independent
implementation of the same equations.

Usage::

    uv run python -m tools.refsim.ngspice_diode
"""

from __future__ import annotations

import json
import shutil
import sys

import numpy as np

from .docker import REPO, run_in_container, tool_versions
from .rawfile import read_raw

GOLDEN = REPO / "tests" / "golden" / "ngspice_diode"
WORK = REPO / "tools" / "refsim" / "work" / "ngspice_diode"

MODEL = {
    "is": 1e-14,
    "n": 1.05,
    "rs": 5.0,
    "cjo": 1e-12,
    "vj": 0.7,
    "m": 0.4,
    "tt": 1e-11,
    "bv": 10.0,
    "ibv": 1e-6,
}
OPTIONS = {
    "temp": 27.0,
    "tnom": 27.0,
    "gmin": 1e-12,
    "reltol": 1e-10,
    "vntol": 1e-12,
    "abstol": 1e-14,
}
SWEEP = (-3.0, 0.85, 0.01)
AC_BIAS = [-2.0, -0.5, 0.0, 0.3, 0.6, 0.75, 0.85]
OMEGA_FREQ = 1.0 / (2.0 * np.pi)


def netlist() -> str:
    m = " ".join(f"{k}={v!r}" for k, v in MODEL.items())
    opts = " ".join(f"{k}={v!r}" for k, v in OPTIONS.items())
    lines = [
        "ngspice built-in diode",
        "va a 0 dc 0 ac 1",
        "d1 a 0 dmod",
        f".model dmod d {m}",
        f".options {opts}",
        ".control",
        "set filetype=binary",
        f"dc va {SWEEP[0]} {SWEEP[1]} {SWEEP[2]}",
        "write dc.raw i(va)",
    ]
    for k, v in enumerate(AC_BIAS):
        lines += [
            f"alter va dc = {v}",
            f"ac lin 1 {OMEGA_FREQ!r} {OMEGA_FREQ!r}",
            f"write ac{k}.raw i(va)",
        ]
    lines += [".endc", ".end"]
    return "\n".join(lines) + "\n"


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)
    for old in WORK.iterdir():
        if old.is_file():
            old.unlink()
    (WORK / "diode.cir").write_text(netlist())
    res = run_in_container("ngspice -b diode.cir", WORK)
    if res.returncode != 0 or "error" in res.stdout.lower():
        raise RuntimeError(f"ngspice failed\n{res.stdout[-3000:]}\n{res.stderr[-3000:]}")
    dc = read_raw(WORK / "dc.raw")[0]
    v = dc.data[:, 0].real
    i_dev = -dc["i(va)"].real
    y = np.array(
        [-complex(read_raw(WORK / f"ac{k}.raw")[0]["i(va)"][0]) for k in range(len(AC_BIAS))]
    )
    GOLDEN.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(GOLDEN / "ngspice.npz", v=v, i=i_dev, ac_bias=np.array(AC_BIAS), y=y)
    shutil.copy(WORK / "diode.cir", GOLDEN / "diode.cir")
    meta = {"model": MODEL, "options": OPTIONS, "omega": 1.0, "tools": tool_versions()}
    (GOLDEN / "meta.json").write_text(json.dumps(meta, indent=2) + "\n")
    print(f"ok: {len(v)} DC points, {len(AC_BIAS)} AC points")
    return 0


if __name__ == "__main__":
    sys.exit(main())
