# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference for VER-PARSE-04: which model bin does ngspice pick for a given geometry?

Each case is a separate ngspice run (a failed bin lookup is fatal for the whole run) on a mini deck
that includes only the model file of one device, so a run takes well under a second. The harness
returns the limits ``lmin lmax wmin wmax`` of the bin ngspice selected (``None`` if it found no
model) and the drain current at the case bias (``vd``, ``vg``, ``vs``; bulk = source).
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass

from .docker import REPO, run_in_container

WORK = REPO / "tools" / "refsim" / "work" / "bins"
_LIMS = re.compile(r"^\s*(lmin|lmax|wmin|wmax)\s+(\S+)", re.M)
_ID = re.compile(r"@m\.[^\s=]+\[id\]\s*=\s*(\S+)")


@dataclass(frozen=True)
class BinCase:
    """One instance of a binned MOS subcircuit; ``l`` and ``w`` in instance units (µm, scale 1u)."""

    subckt: str
    model_files: tuple[str, ...]  # paths inside the container
    l: float  # noqa: E741
    w: float
    nf: float = 1.0
    scale: float = 1e-6
    mult: float = 1.0
    vd: float = 1.0
    vg: float = 1.0
    vs: float = 0.0

    def key(self) -> str:
        return (
            f"{self.subckt}|{self.l!r}|{self.w!r}|{self.nf!r}|{self.scale!r}|{self.mult!r}|"
            f"{self.vd!r}|{self.vg!r}|{self.vs!r}"
        )


def _deck(case: BinCase) -> str:
    inner = f"m{case.subckt}"
    return (
        "bin probe\n"
        f".option scale={case.scale!r}\n"
        ".param mc_mm_switch=0 mc_pr_switch=0\n"
        + "".join(f'.include "{f}"\n' for f in case.model_files)
        + f"vd d 0 {case.vd!r}\nvg g 0 {case.vg!r}\nvs s 0 {case.vs!r}\n"
        f"x1 d g s s {case.subckt} l={case.l!r} w={case.w!r} nf={case.nf!r} m={case.mult!r}\n"
        ".control\nset numdgt=12\nop\n"
        f"showmod m.x1.{inner} : lmin lmax wmin wmax\n"
        f"print @m.x1.{inner}[id]\n"
        ".endc\n.end\n"
    )


def run(cases: list[BinCase], *, batch: int = 150) -> list[dict[str, float] | None]:
    """Run all cases; result per case: ``{lmin,lmax,wmin,wmax,id}`` or ``None``."""
    out: list[dict[str, float] | None] = []
    for start in range(0, len(cases), batch):
        out.extend(_run_batch(cases[start : start + batch]))
    return out


def _run_batch(cases: list[BinCase]) -> list[dict[str, float] | None]:
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    for i, case in enumerate(cases):
        (WORK / f"c{i}.cir").write_text(_deck(case), encoding="utf-8", newline="\n")
    script = (
        f"for i in $(seq 0 {len(cases) - 1}); do "
        "timeout 60 ngspice -b c$i.cir > o$i.txt 2>&1; done; true"
    )
    res = run_in_container(script, WORK, timeout=3600)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-2000:])
    results: list[dict[str, float] | None] = []
    for i in range(len(cases)):
        text = (WORK / f"o{i}.txt").read_text(encoding="utf-8", errors="replace")
        lims = {k: float(v) for k, v in _LIMS.findall(text)}
        m = _ID.search(text)
        if len(lims) == 4 and m:
            lims["id"] = float(m.group(1))
            results.append(lims)
        else:
            results.append(None)
    return results
