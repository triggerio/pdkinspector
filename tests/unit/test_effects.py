# SPDX-License-Identifier: GPL-3.0-or-later
"""Effects inspection (Phase 8): rule files, expression language, statuses, and the perturbation
proof of every rule on the committed devices (VER-EFF-01, fixture part)."""

from __future__ import annotations

import pytest

from pdkinspector.core.effects import (
    MODELLED,
    NOT_IN_MODEL,
    SWITCHED_OFF,
    UNKNOWN,
    classify,
    inspect_device,
    load_probes,
    load_rulesets,
    prove,
    with_parameters,
)
from pdkinspector.core.effects.engine import (
    RULESET_OF_OSDI,
    MissingParameter,
    RuleError,
    evaluate,
    names_in,
    parse_ruleset,
)
from pdkinspector.core.osdi.library import OsdiLibrary

from ..conftest import OSDI_DIR, synthetic_session
from .test_testbench import NFET, SYNTHETIC


# --- expression language -------------------------------------------------------------------------
def test_expressions() -> None:
    v = {"a": 2.0, "b": 0.0, "c": 5.0, "is": 1e-16, "thesat": 0.0, "thesato": 3.0}
    assert evaluate("a > 1 and c >= 5", v)
    assert not evaluate("a > 1 and b > 0", v)
    assert evaluate("b > 0 or not (c < 1)", v)
    assert evaluate("a * c - 1 == 9", v)
    assert evaluate("abs(-a) == 2 and max(a, c) == 5", v)
    assert evaluate("is > 0", v)  # "is" is a Python keyword
    assert evaluate("0 < a < 3", v)
    assert not evaluate("0 < a < 1", v)
    assert evaluate("fam(thesat) == 3", v)  # largest magnitude of thesat, thesato, ...


@pytest.mark.parametrize(
    "bad", ["__import__('os')", "a.real", "[1]", "a if b else c", "lambda: 1", "a & b"]
)
def test_expression_rejects_everything_else(bad: str) -> None:
    with pytest.raises(RuleError):
        evaluate(bad, {"a": 1.0, "b": 1.0, "c": 1.0})


def test_missing_parameter_and_names() -> None:
    with pytest.raises(MissingParameter):
        evaluate("zz > 0", {"a": 1.0})
    assert names_in("a > 0 and fam(b) > 1 and is > 0") == ["a", "is", "~b"]


# --- rule files ----------------------------------------------------------------------------------
def test_rule_files_load_and_cover_the_models() -> None:
    sets = load_rulesets()
    assert set(sets) == {
        "bsim4v8", "psp103", "vbic_1p3", "r3_cmc", "diode", "bjt", "hicum_l2", "hicum_l0",
    }  # fmt: skip
    assert set(RULESET_OF_OSDI.values()) == set(sets)
    for rs in sets.values():
        ids = [r.id for r in rs.rules]
        assert len(ids) == len(set(ids)), rs.model
        assert len(ids) >= 10, rs.model
        for r in rs.rules:
            assert r.label and r.category


def test_malformed_rules_are_rejected() -> None:
    base = {"model": "m", "class": "mos", "effects": [{"id": "x", "category": "dc", "label": "X"}]}
    with pytest.raises(RuleError):
        parse_ruleset(base)  # neither modelled_if nor not_in_model
    base["effects"][0]["modelled_if"] = "a >"
    with pytest.raises(RuleError):
        parse_ruleset(base)
    base["effects"][0]["modelled_if"] = "a > 0"
    base["effects"].append(dict(base["effects"][0]))
    with pytest.raises(RuleError):
        parse_ruleset(base)  # duplicate id


#: rule set -> an OSDI library that has all of its parameters
STEMS = {"bsim4v8": "bsim4v8", "psp103": "psp103", "vbic_1p3": "vbic_1p3_5t",
         "r3_cmc": "r3_cmc", "diode": "diode", "bjt": "bjt", "hicum_l2": "hicum_l2",
         "hicum_l0": "hicum_l0"}  # fmt: skip


def _model_params(stem: str) -> set[str]:
    dev = OsdiLibrary.load(OSDI_DIR / f"{stem}.osdi").device()
    return {n.lower() for p in dev.params for n in p.names}


def _all_names(rs, stem: str):  # type: ignore[no-untyped-def]
    """Every parameter name a rule set refers to, for the descriptor check."""
    pars = _model_params(stem)
    for r in rs.rules:
        names = list(r.evidence)
        for e in (r.modelled_if, r.available_if):
            if e:
                names += names_in(e)
        for n in names:
            yield r.id, n, pars
        if r.perturb:
            for block in (r.perturb.disable, r.perturb.enable, r.perturb.with_):
                for n in block:
                    yield r.id, n, pars


def test_rule_parameters_exist_in_the_compiled_models() -> None:
    """Catches typos and renamed parameters: every name must be in the OSDI descriptor."""
    stems = STEMS
    problems: list[str] = []
    for model, stem in stems.items():
        rs = load_rulesets()[model]
        for rid, n, pars in _all_names(rs, stem):
            if n.startswith(("given_", "osdi_")):
                continue
            base = n.lstrip("~")
            if n.startswith("~"):
                from pdkinspector.core.effects.engine import family_names

                if not family_names(base, dict.fromkeys(pars, 0.0)):
                    problems.append(f"{model}.{rid}: family {base}")
            elif base not in pars:
                problems.append(f"{model}.{rid}: {base}")
    assert not problems, problems


def test_probes_referenced_by_rules_exist() -> None:
    probes = load_probes()
    for rs in load_rulesets().values():
        table = probes[rs.device_class]
        for r in rs.rules:
            if r.perturb:
                for name in (*r.perturb.expect_change, *r.perturb.expect_same):
                    assert name in table, f"{rs.model}.{r.id}: probe {name}"
                assert r.perturb.expect_change, f"{rs.model}.{r.id}: nothing must change"


# --- classification ------------------------------------------------------------------------------
def test_classify_statuses() -> None:
    rs = parse_ruleset(
        {
            "model": "m",
            "class": "mos",
            "effects": [
                {"id": "a", "category": "dc", "label": "A", "modelled_if": "x > 0",
                 "evidence": ["x"]},
                {"id": "b", "category": "dc", "label": "B", "modelled_if": "x > 0",
                 "available_if": "ver > 1"},
                {"id": "c", "category": "dc", "label": "C", "modelled_if": "nope > 0"},
                {"id": "d", "category": "dc", "label": "D", "not_in_model": True},
            ],
        }
    )  # fmt: skip
    got = {r.id: classify(r, {"x": 1.0, "ver": 0.0}) for r in rs.rules}
    assert got["a"].status == MODELLED and got["a"].evidence == (("x", 1.0),)
    assert classify(rs.rule("a"), {"x": 0.0}).status == SWITCHED_OFF
    assert got["b"].status == NOT_IN_MODEL
    assert got["c"].status == UNKNOWN
    assert got["d"].status == NOT_IN_MODEL


# --- devices -------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    return synthetic_session(tmp_path_factory.mktemp("effects"), SYNTHETIC, sky130=True)


def test_inspect_sky130_fixture_nfet(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"w": 1.0, "l": 0.15})
    view, table = inspect_device(dut)
    assert view is not None and view.osdi == "bsim4v8"
    by_id = {s.id: s for s in table}
    assert by_id["dibl"].status == MODELLED
    assert "eta0" in by_id["dibl"].evidence_text()
    assert by_id["gate_tunnelling_igc"].status == SWITCHED_OFF
    assert by_id["self_heating"].status == NOT_IN_MODEL
    assert by_id["junction_diodes"].status == MODELLED
    cats = [s.rule.category for s in table]
    assert cats == sorted(cats, key=lambda c: ["dc", "geometry", "tunneling", "breakdown",
                                               "capacitance", "dynamic", "noise", "thermal",
                                               "parasitics", "temperature"].index(c))  # fmt: skip


def test_given_flag_for_the_diode(session) -> None:  # type: ignore[no-untyped-def]
    """The diode's recombination current exists only if ISR is given, not through its default."""
    dut = session.instantiate("dio_a", {})  # the model card does not set isr
    view, table = inspect_device(dut)
    assert view is not None and view.values["isr"] == 1e-14  # default value is visible ...
    assert view.values["given_isr"] == 0.0
    assert {s.id: s for s in table}["recombination"].status == SWITCHED_OFF  # ... but not active


def test_with_parameters_changes_model_and_instance(session) -> None:  # type: ignore[no-untyped-def]
    dut = session.instantiate(NFET, {"w": 1.0, "l": 0.15})
    view, _ = inspect_device(dut)
    assert view is not None
    d2 = with_parameters(dut, view, {"eta0": 0.0, "delvto": 0.05})
    v2, _ = inspect_device(d2)
    assert v2 is not None
    assert v2.values["eta0"] == 0.0 and v2.values["delvto"] == 0.05
    assert view.values["eta0"] != 0.0  # the original is untouched
    with pytest.raises(RuleError):
        with_parameters(dut, view, {"no_such_parameter": 1.0})


@pytest.mark.parametrize(
    ("device", "params"),
    [(NFET, {"w": 1.0, "l": 0.15}), ("bjt_gp", {}), ("dio_a", {})],
)
def test_every_rule_is_proven_on_the_fixture_devices(  # type: ignore[no-untyped-def]
    session, device: str, params: dict[str, float]
) -> None:
    """VER-EFF-01: each modelled/switched-off effect with a perturbation block reacts as stated."""
    dut = session.instantiate(device, params)
    view, table = inspect_device(dut)
    assert view is not None
    cache: dict[tuple[str, str], float] = {}
    proven = 0
    failures: list[str] = []
    for st in table:
        if not st.can_prove:
            continue
        res = prove(dut, view, st, cache=cache)
        proven += 1
        if not res.ok:
            failures.append(f"{st.id} ({st.status}): {res.summary()}")
    assert not failures, failures
    assert proven >= 8


# --- VER-EFF-02 --------------------------------------------------------------------------------
def test_influential_parameters_are_covered_or_ignored() -> None:
    """The committed sensitivity sweeps (tools.effects_sensitivity) list the parameters with more
    than 1 % influence that no rule references: each must be a binning coefficient or be recorded
    as intentionally ignored in tests/golden/effects/ignored_parameters.yaml."""
    import json

    import yaml

    from ..conftest import GOLDEN, REPO

    ignored = yaml.safe_load((GOLDEN / "effects" / "ignored_parameters.yaml").read_text("utf-8"))
    stems = STEMS
    files = sorted((REPO / "docs" / "validation" / "effects_sensitivity").glob("*.json"))
    assert len(files) >= 8
    uncovered: list[str] = []
    for f in files:
        data = json.loads(f.read_text("utf-8"))
        model = data["model"]
        names = _model_params(stems[model])
        skip = {n for g in ignored.get(model, {}).values() for n in g["names"]}
        assert skip <= names, f"{model}: unknown ignored parameter(s) {skip - names}"
        for n in data["unreferenced_influential"]:
            binning = len(n) > 1 and n[0] in "lwp" and n[1:] in names
            if not binning and n not in skip:
                uncovered.append(f"{data['target']}: {n}")
    assert not uncovered, uncovered


def test_rule_parameters_are_implemented_in_the_verilog_a_sources() -> None:
    """VER-EFF-03 (automated part): a parameter that is only declared in the Verilog-A source and
    never used (like RTH0 of the SPICE BJT) must not back an effect."""
    from tools.effects_review import SOURCES, review

    for model in SOURCES:
        assert review(model) == [], model
