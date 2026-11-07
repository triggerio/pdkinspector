# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-PARSE-01: every library section of the PDKs parses and elaborates; every diagnostic is
one of the explained classes of ``docs/validation/discrepancies.md`` (DISC-005).

Needs the PDK copy in ``.pdk/`` (``tools/refsim/fetch_pdks.py``); skipped without it.
"""

from __future__ import annotations

import json

import pytest

from pdkinspector.core.netlist.diagnostics import Severity
from tools.parse_pdks import PDK_DIR, survey

from ..conftest import GOLDEN

pytestmark = [
    pytest.mark.golden,
    pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present"),
]

# Diagnostics that remain, with the reason (DISC-005). Anything else is a front-end problem.
EXPLAINED_ERRORS = {
    # PDK defect: legacy subckt whose instance line lacks the subcircuit name
    ("unknown-subckt", "special_pfet_pass"),
    # ngspice itself reports "could not find a valid modelname" for these geometries
    ("no-bin", "sky130_fd_pr__"),
    # the PDK uses a parameter that only an extraction tool defines
    ("bad-param-value", "res_rpara"),
}


@pytest.fixture(scope="module")
def result():  # type: ignore[no-untyped-def]
    return survey()


def test_summary_matches_committed(result) -> None:  # type: ignore[no-untyped-def]
    summary, _ = result
    committed = json.loads((GOLDEN / "parse" / "pdk_summary.json").read_text(encoding="utf-8"))
    assert json.loads(json.dumps(summary)) == committed


def test_scale_of_the_survey(result) -> None:  # type: ignore[no-untyped-def]
    summary, _ = result
    sections = [s for secs in summary.values() for s in secs]
    assert len(sections) >= 150
    assert sum(int(s["subckts"]) for s in sections) > 8000  # type: ignore[call-overload]
    assert sum(int(s["elements"]) for s in sections) > 40000  # type: ignore[call-overload]


def test_all_diagnostics_are_explained(result) -> None:  # type: ignore[no-untyped-def]
    _, items = result
    unexplained = []
    for tag, d in items:
        if d.severity is not Severity.ERROR:
            assert d.code in {"behavioral-element", "param-redefined", "unsupported-dot-command"}
            continue
        if not any(code == d.code and key in d.message for code, key in EXPLAINED_ERRORS):
            unexplained.append((tag, str(d)[-200:]))
    assert not unexplained, unexplained[:5]


def test_every_pdk_family_is_covered(result) -> None:  # type: ignore[no-untyped-def]
    summary, _ = result
    families = {k.split("/")[0] for k in summary}
    assert families == {"sky130A", "gf180mcuD", "ihp-sg13g2", "ihp-sg13cmos5l"}
