# SPDX-License-Identifier: GPL-3.0-or-later
"""Evaluate ngspice parameter expressions in the reference container (VER-PARSE-02).

Each expression becomes ``V1 1 0 DC {expr}``; ngspice prints the resulting source value with 15
digits. One ngspice process per expression (an expression error is fatal for the whole run), all
inside a single ``docker run``.

``evaluate(exprs)`` returns, per expression, a float or ``None`` when ngspice reports an error.
"""

from __future__ import annotations

import re
import shutil

from .docker import REPO, run_in_container

WORK = REPO / "tools" / "refsim" / "work" / "expr"
_VALUE = re.compile(r"@v1\[dc\]\s*=\s*(\S+)")


def evaluate(exprs: list[str], *, batch: int = 400) -> list[float | None]:
    results: list[float | None] = []
    for start in range(0, len(exprs), batch):
        results.extend(_evaluate_batch(exprs[start : start + batch]))
    return results


def _evaluate_batch(exprs: list[str]) -> list[float | None]:
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    for i, expr in enumerate(exprs):
        text = (
            "expression probe\n"
            f"v1 1 0 dc {{{expr}}}\n"
            "r1 1 0 1k\n"
            ".control\nset numdgt=15\nop\nprint @v1[dc]\n.endc\n.end\n"
        )
        (WORK / f"e{i}.cir").write_text(text, encoding="utf-8", newline="\n")
    script = (
        f"for i in $(seq 0 {len(exprs) - 1}); do "
        "timeout 20 ngspice -b e$i.cir > o$i.txt 2>&1; done; true"
    )
    res = run_in_container(script, WORK)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-2000:])
    out: list[float | None] = []
    for i in range(len(exprs)):
        m = _VALUE.search((WORK / f"o{i}.txt").read_text(encoding="utf-8", errors="replace"))
        out.append(float(m.group(1)) if m else None)
    return out


if __name__ == "__main__":
    import sys

    exprs = sys.argv[1:] or ["2**3**2", "-2**2", "1k+1meg"]
    for e, v in zip(exprs, evaluate(exprs), strict=True):
        print(f"{e!r:40} -> {v!r}")
