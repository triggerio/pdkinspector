# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-PARSE-03: hierarchical original vs. flat netlist from the front-end, both run in ngspice.

``uv run python -m tools.refsim.ngspice_roundtrip`` elaborates every case of
:mod:`tools.refsim.parse_cases`, writes the flat netlist to
``tests/golden/parse/roundtrip/<case>.cir`` and simulates original and flat netlist in the
reference container. Both sets of port currents go into ``tests/golden/parse/roundtrip.json``.
The unit test re-elaborates, compares the emitted text with the committed file and checks that
the two ngspice results agree: an unchanged flat netlist inherits the proof of equivalence.
"""

from __future__ import annotations

import json
import re
import shutil
import sys

from pdkinspector.core.export.ngspice import emit
from pdkinspector.core.netlist.elaborate import Elaborator
from pdkinspector.core.netlist.library import DeckLoader

from .docker import REPO, run_in_container, tool_versions
from .parse_cases import CASES, CONTAINER_PDK, Case

WORK = REPO / "tools" / "refsim" / "work" / "roundtrip"
GOLDEN = REPO / "tests" / "golden" / "parse"
OSDI_FILES = ("psp103", "psp103_nqs", "mosvar", "cap_cmomi", "cap_cmomf", "r3_cmc")
_CUR = re.compile(r"^\s*i\((\w+)\)\s*=\s*(\S+)", re.M)


def elaborate(case: Case) -> tuple[str, list[str]]:
    """Flat netlist text and port list of ``case``."""
    deck = DeckLoader().load(
        case.host_entry(), case.section, preamble=case.host_preamble(), defines={}
    )
    el = Elaborator(deck, temperature=case.temperature)
    flat = el.elaborate_subckt(case.subckt, case.params)
    bad = [d for d in el.diags if d.severity.value == "error"]
    if bad:
        raise RuntimeError(f"{case.name}: {bad[0]}")
    return emit(flat, title=f"flat {case.name}", temperature=case.temperature), list(flat.ports)


def _sources(case: Case, ports: list[str]) -> str:
    return "".join(f"v{p} {p} 0 {case.bias.get(p, 0.0)!r}\n" for p in ports)


def _control(ports: list[str]) -> str:
    prints = " ".join(f"i(v{p})" for p in ports)
    return f".control\nset numdgt=15\nop\nprint {prints}\n.endc\n.end\n"


def deck_original(case: Case, ports: list[str]) -> str:
    pre = "".join(f'.include "{CONTAINER_PDK}/{p}"\n' for p in case.preamble)
    params = " ".join(f"{k}={v!r}" for k, v in case.params.items())
    return (
        f"original {case.name}\n{pre}.lib '{CONTAINER_PDK}/{case.entry}' {case.section}\n"
        + _sources(case, ports)
        + f"x1 {' '.join(ports)} {case.subckt} {params}\n.temp {case.temperature!r}\n"
        + _control(ports)
    )


def deck_flat(case: Case, ports: list[str], flat_text: str) -> str:
    body = [ln for ln in flat_text.splitlines() if not ln.startswith(".temp")]
    return (
        "\n".join(body)
        + "\n"
        + _sources(case, ports)
        + f".temp {case.temperature!r}\n"
        + _control(ports)
    )


def _parse(text: str) -> dict[str, float]:
    return {name: float(val) for name, val in _CUR.findall(text)}


def run_cases(cases: list[Case]) -> dict[str, dict[str, object]]:
    if WORK.exists():
        shutil.rmtree(WORK)
    WORK.mkdir(parents=True)
    out: dict[str, dict[str, object]] = {}
    (GOLDEN / "roundtrip").mkdir(parents=True, exist_ok=True)
    spiceinit = "".join(f"osdi /work/models/osdi/linux_x64/{n}.osdi\n" for n in OSDI_FILES)
    script_lines = []
    for case in cases:
        flat_text, ports = elaborate(case)
        (GOLDEN / "roundtrip" / f"{case.name}.cir").write_text(
            flat_text, encoding="utf-8", newline="\n"
        )
        d = WORK / case.name
        d.mkdir()
        (d / "a.cir").write_text(deck_original(case, ports), encoding="utf-8", newline="\n")
        (d / "b.cir").write_text(deck_flat(case, ports, flat_text), encoding="utf-8", newline="\n")
        if case.osdi:
            (d / ".spiceinit").write_text(spiceinit, encoding="utf-8", newline="\n")
        rel = d.relative_to(REPO).as_posix()
        script_lines.append(
            f"cd /work/{rel} && timeout 900 ngspice -b a.cir > a.out 2>&1; "
            "timeout 900 ngspice -b b.cir > b.out 2>&1"
        )
        out[case.name] = {"ports": ports}
    script = "\n".join(script_lines) + "\ntrue"
    (WORK / "run.sh").write_text(script, encoding="utf-8", newline="\n")
    res = run_in_container("bash /work/tools/refsim/work/roundtrip/run.sh", REPO, timeout=7200)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-2000:])
    for case in cases:
        d = WORK / case.name
        a = _parse((d / "a.out").read_text(encoding="utf-8", errors="replace"))
        b = _parse((d / "b.out").read_text(encoding="utf-8", errors="replace"))
        out[case.name].update({"original": a, "flat": b})
    return out


def main(argv: list[str]) -> int:
    cases = [c for c in CASES if not argv or c.name in argv]
    results = run_cases(cases)
    bad = 0
    for name, r in results.items():
        a, b = r["original"], r["flat"]
        assert isinstance(a, dict) and isinstance(b, dict)
        ok = bool(a) and a.keys() == b.keys()
        worst = max((abs(a[k] - b[k]) for k in a), default=float("inf")) if ok else float("inf")
        scale = max((abs(v) for v in a.values()), default=0.0)
        print(f"{name:26s} {'ok ' if ok else 'BAD'} max|dI|={worst:.3e} (max|I|={scale:.3e})")
        bad += not ok or worst > 1e-9 * scale + 1e-15
    path = GOLDEN / "roundtrip.json"
    merged: dict[str, object] = {}
    if path.exists():  # a partial run updates only its own cases
        merged = json.loads(path.read_text(encoding="utf-8"))["cases"]
    merged.update(results)
    payload = {"meta": {"simulator": tool_versions().get("ngspice")}, "cases": merged}
    text = json.dumps(payload, indent=1) + "\n"
    path.write_text(text, encoding="utf-8", newline="\n")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
