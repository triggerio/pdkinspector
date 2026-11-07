# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-EFF-01 on the device matrix: every modelled / switched-off effect with a perturbation
block reacts as the rule says, and the frozen effect tables (status + evidence per device) still
match. The fixture devices run everywhere, the PDK devices need ``.pdk/``."""

from __future__ import annotations

import json

import pytest

from tools.effects_matrix import OUT, TARGETS, Target, frozen
from tools.refsim.bench_cases import PDK_DIR


def _param(t: Target):  # type: ignore[no-untyped-def]
    marks = [pytest.mark.skipif(not PDK_DIR.exists(), reason="PDK copy .pdk/ not present")]
    return pytest.param(t, id=t.name, marks=marks if t.needs_pdk else [])


@pytest.mark.parametrize("target", [_param(t) for t in TARGETS])
def test_effects_are_proven_and_frozen(target: Target) -> None:
    got = frozen(target)
    assert got["proofs_failed"] == [], got["proofs_failed"]
    effects = got["effects"]
    assert sum(1 for e in effects if e["proof"] == "ok") >= 6  # type: ignore[index,union-attr]
    want = json.loads((OUT / f"{target.name}.json").read_text(encoding="utf-8"))
    # compare through JSON so tuples/floats are normalised like in the frozen file
    assert json.loads(json.dumps(got)) == want, (
        f"effect table of {target.name} changed: review and run `python -m tools.effects_matrix`"
    )
