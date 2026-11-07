# SPDX-License-Identifier: GPL-3.0-or-later
"""Expression evaluator: VER-PARSE-02 against ngspice-47 and behaviour of the documented rules."""

from __future__ import annotations

import json
import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from pdkinspector.core.netlist.expr import (
    ExprError,
    evaluate_text,
    parse_expr,
    referenced_names,
    split_arguments,
    strip_expr_delimiters,
    try_number,
)

from ..conftest import GOLDEN

EXPR_GOLDEN = json.loads((GOLDEN / "parse" / "expr.json").read_text(encoding="utf-8"))


def ev(text: str, **env: float) -> float:
    v = evaluate_text(text, env)
    assert isinstance(v, float)
    return v


@pytest.mark.golden
def test_golden_file_is_substantial() -> None:
    cases = EXPR_GOLDEN["cases"]
    assert len(cases) > 1000
    assert sum(c["value"] is None for c in cases) > 50  # error cases are part of the contract
    assert EXPR_GOLDEN["meta"]["simulator"].startswith("ngspice")


@pytest.mark.golden
def test_expressions_match_ngspice() -> None:
    """VER-PARSE-02: identical value (1e-12 relative) or identical error, for every case."""
    mismatches = []
    for case in EXPR_GOLDEN["cases"]:
        expr, ref = case["expr"], case["value"]
        try:
            got: float | None = float(evaluate_text(expr))  # type: ignore[arg-type]
        except ExprError:
            got = None
        if ref is None or got is None:
            ok = ref is None and got is None
        else:
            ok = math.isclose(got, ref, rel_tol=1e-12, abs_tol=1e-300)
        if not ok:
            mismatches.append((expr, got, ref))
    assert not mismatches, mismatches[:10]


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("2**3**2", 64.0),  # left-associative
        ("-2**2", -4.0),  # prefix minus below power
        ("!2**2", 0.0),  # but ! above power
        ("(-2)**3", 8.0),  # ** uses the magnitude of the base (pwr semantics)
        ("pow(-2,3)", -8.0),
        ("7%3", 1.0),
        ("-7%3", -1.0),
        ("1000%0.1", 0.0),  # x - y*trunc(x/y), not fmod
        ("0==0>1", 0.0),  # all comparisons share one level
        ("1<2?10:20", 10.0),
        ("0?1:0?4:5", 5.0),
        ("1||(1/0)", 1.0),  # short circuit
        ("0.5>1/0", 0.0),  # IEEE infinity inside, finite result
        ("5kHz", 5000.0),
        ("1meg", 1e6),
        ("1mil", 1e-3),  # ngspice reads mil as milli
        ("3x", 3.0),
        ("0x10", 16.0),
        ("nint(2.5)", 2.0),
        ("agauss(1,0.1,3)", 1.0),  # statistical functions are nominal (FR-PARSE-04)
        ("limit(1,0.5)", 1.0),
    ],
)
def test_documented_rules(text: str, value: float) -> None:
    assert ev(text) == value


@pytest.mark.parametrize(
    "text",
    ["1/0", "sqrt(-1)", "ln(0)", "exp(1000)", "1e308*10", "pi", "2 3", "(1", "1k5", "cbrt(8)", ""],
)
def test_errors(text: str) -> None:
    with pytest.raises(ExprError):
        evaluate_text(text)


def test_parameters_and_functions() -> None:
    assert ev("w*2 + l", w=3.0, l=1.0) == 7.0
    with pytest.raises(ExprError, match="undefined parameter"):
        evaluate_text("w", {})
    assert strip_expr_delimiters("{'a+b'}") == "a+b"
    assert referenced_names(parse_expr("a*max(b,c)+1")) == {"a", "b", "c"}
    assert split_arguments("1, f(2,3), 4") == ["1", "f(2,3)", "4"]


def test_try_number() -> None:
    assert try_number("1.5u") == 1.5e-6
    assert try_number("-2k") == -2000.0
    assert try_number("w") is None
    assert try_number("1+2") is None


@settings(max_examples=300, deadline=None)
@given(st.text(alphabet="0123456789.+-*/%^!<>=&|?:(),abcxyz _eEkKmMuUnNpPfFgGtT", max_size=40))
def test_never_crashes(text: str) -> None:
    """Any input either evaluates to a finite float or raises ExprError, nothing else."""
    try:
        v = evaluate_text(text, {"a": 1.0, "b": 2.0, "c": 3.0, "x": 4.0})
    except ExprError:
        return
    assert isinstance(v, float)
    assert math.isfinite(v)
