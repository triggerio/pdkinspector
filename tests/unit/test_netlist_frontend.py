# SPDX-License-Identifier: GPL-3.0-or-later
"""Netlist front-end: lexer, parser, library resolution and elaboration semantics.

The expected values of the scoping and multiplier tests were taken from ngspice-47
(``listing expand`` / ``op``) on the same decks; see IMPLEMENTATION_PLAN §7, note 14.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from pdkinspector.core.netlist.diagnostics import Diagnostics
from pdkinspector.core.netlist.elaborate import Elaborator, FlatNetlist
from pdkinspector.core.netlist.ir import (
    IfBlock,
    Include,
    Instance,
    LibDef,
    LibUse,
    ModelCard,
    ParamDef,
    Subckt,
)
from pdkinspector.core.netlist.lexer import (
    logical_lines,
    split_assignments,
    split_tokens,
    strip_comment,
)
from pdkinspector.core.netlist.library import DeckLoader
from pdkinspector.core.netlist.parser import parse_text


def parse(text: str) -> tuple[list, Diagnostics]:  # type: ignore[type-arg]
    diags = Diagnostics()
    return parse_text(text, "t.cir", diags).statements, diags


def flatten(text: str, *, temperature: float = 27.0) -> tuple[FlatNetlist, Elaborator]:
    deck = DeckLoader().load_text(text)
    el = Elaborator(deck, temperature=temperature)
    return el.elaborate_deck(), el


def by_name(flat: FlatNetlist) -> dict[str, object]:
    return {e.name: e for e in flat.elements}


# --- lexer ------------------------------------------------------------------------------------
def test_continuation_and_comments() -> None:
    text = (
        "* full line comment\n"
        "r1 a b 1k ; trailing\n"
        ".param x = 1 $ dollar comment\n"
        "+ y = 2 // slash comment\n"
        "* comment between continuation lines\n"
        "+ z = 3\n"
        "\n"
        "c1 a 0 1p\n"
    )
    lines = [ln.text for ln in logical_lines(text, "f")]
    assert lines == ["r1 a b 1k", ".param x = 1 y = 2 z = 3", "c1 a 0 1p"]
    assert [ln.loc.line for ln in logical_lines(text, "f")] == [2, 3, 8]


def test_title_line_is_dropped_only_on_request() -> None:
    assert [ln.text for ln in logical_lines("title\nr1 a b 1", "f", title=True)] == ["r1 a b 1"]
    assert len(list(logical_lines("title\nr1 a b 1", "f"))) == 2


def test_comment_markers_inside_quotes_and_braces_are_kept() -> None:
    assert strip_comment("w='a;b' x={c $ d}") == "w='a;b' x={c $ d}"
    assert strip_comment("a=1 ;c") == "a=1 "
    assert strip_comment("cost$5") == "cost$5"  # "$" only starts a comment after blank


def test_tokens_and_assignments() -> None:
    toks = split_tokens("m0 d g s b nmod l = {l} w='w*2' nf=nf as ='a == b ? 1 : 2'")
    assert toks[:6] == ["m0", "d", "g", "s", "b", "nmod"]
    pos, ass = split_assignments(toks)
    assert pos[-1] == "nmod"
    assert ass == [
        ("l", "{l}"),
        ("w", "'w*2'"),
        ("nf", "nf"),
        ("as", "'a == b ? 1 : 2'"),
    ]


def test_unquoted_value_with_blanks_extends_to_next_assignment() -> None:
    _, ass = split_assignments(split_tokens("a = b + c d = (1 + 2) * 3 e=4"))
    assert ass == [("a", "b + c"), ("d", "(1 + 2) * 3"), ("e", "4")]


def test_comparison_operators_do_not_split_assignments() -> None:
    assert split_tokens("x=a<=b y=c!=d") == ["x", "=", "a<=b", "y", "=", "c!=d"]


# --- parser -----------------------------------------------------------------------------------
def test_parser_statements() -> None:
    stmts, diags = parse(
        ".param a=1 b='a+1'\n"
        ".model nm nmos (level=54 version=4.5 vth0=0.4)\n"
        ".subckt dev d g s b params: w=1u l=0.1u\n"
        "m1 d g s b nm w={w} l={l}\n"
        ".ends\n"
        ".lib tt\n.param p=1\n.endl tt\n"
        ".lib 'models/x.lib' ss\n"
        ".include 'inc.cir'\n"
        ".if (a==1)\nr1 a b 1\n.elseif (a==2)\nr1 a b 2\n.else\nr1 a b 3\n.endif\n"
        ".option scale=1u\n"
        ".end\nr9 never parsed\n"
    )
    assert not diags.items
    kinds = [type(s) for s in stmts]
    assert kinds == [
        ParamDef,
        ParamDef,
        ModelCard,
        Subckt,
        LibDef,
        LibUse,
        Include,
        IfBlock,
        type(stmts[-1]),
    ]
    model = stmts[2]
    assert model.mtype == "nmos"
    assert model.param_dict() == {"level": "54", "version": "4.5", "vth0": "0.4"}
    sub = stmts[3]
    assert sub.ports == ("d", "g", "s", "b")
    assert dict(sub.defaults) == {"w": "1u", "l": "0.1u"}
    assert isinstance(stmts[5], LibUse)
    assert (stmts[5].path, stmts[5].section) == ("models/x.lib", "ss")  # case of the path is kept
    ifb = stmts[7]
    assert [c for c, _ in ifb.branches] == ["(a==1)", "(a==2)", None]
    assert isinstance(sub.body[0], Instance)


def test_parser_reports_and_continues() -> None:
    stmts, diags = parse(".ends\n.endif\n%junk\n.subckt a b\nr1 a b 1\n.frobnicate x\nr2 a b 2\n")
    codes = [d.code for d in diags]
    assert codes.count("unbalanced-block") == 2
    assert "bad-statement" in codes
    assert "unsupported-dot-command" in codes
    assert "unterminated-block" in codes
    sub = next(s for s in stmts if isinstance(s, Subckt))
    assert len([s for s in sub.body if isinstance(s, Instance)]) == 2


def test_control_block_and_protected_block_are_skipped() -> None:
    stmts, diags = parse(
        ".control\nr1 never a b\n.endc\nr2 a b 1\n.protect\nr3 hidden a b\n.unprotect\nr4 a b 1\n"
    )
    names = [s.name for s in stmts if isinstance(s, Instance)]
    assert names == ["r2", "r4"]
    assert [d.code for d in diags] == ["encrypted-block"]


def test_model_name_may_contain_dots_and_bins_are_indexed() -> None:
    deck = DeckLoader().load_text(".model foo.0 nmos lmin=0\n.model foo.1 nmos lmin=1\n")
    assert [c.name for c in deck.bins["foo"]] == ["foo.0", "foo.1"]


# --- libraries --------------------------------------------------------------------------------
def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def test_lib_sections_and_relative_includes(tmp_path: Path) -> None:
    sub = tmp_path / "sub"
    sub.mkdir()
    write(sub / "extra.inc", ".param from_extra=7\n")
    write(
        tmp_path / "pdk.lib",
        "* header\n"
        ".lib tt\n.param corner=1\n.include 'sub/extra.inc'\n.endl tt\n"
        ".lib ss\n.param corner=2\n.endl ss\n"
        ".param always=5\n",
    )
    deck = DeckLoader().load(tmp_path / "pdk.lib", "TT")  # section names are case-insensitive
    assert {n: p.expr for n, p in deck.params.items()} == {
        "corner": "1",
        "from_extra": "7",
    }
    assert not deck.diagnostics.items
    deck2 = DeckLoader().load(tmp_path / "pdk.lib", "ss")
    assert deck2.params["corner"].expr == "2"
    assert "from_extra" not in deck2.params


def test_lib_use_from_deck_and_unselected_section_inactive(tmp_path: Path) -> None:
    write(tmp_path / "m.lib", ".lib a\n.param pa=1\n.endl\n.lib b\n.param pb=1\n.endl\n")
    write(tmp_path / "top.cir", "title\n.lib 'm.lib' a\nr1 x 0 1\n")
    deck = DeckLoader().load(tmp_path / "top.cir")
    assert set(deck.params) == {"pa"}
    assert [i.name for i in deck.instances] == ["r1"]


def test_missing_file_section_and_cycle_are_diagnosed(tmp_path: Path) -> None:
    write(tmp_path / "a.inc", ".include 'b.inc'\n")
    write(tmp_path / "b.inc", ".include 'a.inc'\n")
    write(
        tmp_path / "top.cir",
        "t\n.include 'nope.inc'\n.lib 'a.inc' nosuch\n.include 'a.inc'\n.lib 'nope.lib' x\n",
    )
    deck = DeckLoader().load(tmp_path / "top.cir")
    codes = sorted(d.code for d in deck.diagnostics)
    assert codes == ["include-cycle", "missing-file", "missing-file", "missing-section"]


def test_variables_in_paths(tmp_path: Path) -> None:
    write(tmp_path / "x.inc", ".param v=1\n")
    for form in ("$ROOT/x.inc", "${ROOT}/x.inc", "%ROOT%/x.inc"):
        write(tmp_path / "t.cir", f"t\n.include '{form}'\n")
        deck = DeckLoader(variables={"ROOT": str(tmp_path)}).load(tmp_path / "t.cir")
        assert "v" in deck.params, form


def test_include_inside_subckt_is_inlined(tmp_path: Path) -> None:
    write(tmp_path / "parm.inc", ".param k=3\n.model m1 nmos vth0=0.5\n")
    write(
        tmp_path / "t.cir",
        "t\n.subckt dev d g s b\n.include 'parm.inc'\n"
        "m1 d g s b m1 l=1 w={k}\n.ends\nx1 a b c d dev\n",
    )
    deck = DeckLoader().load(tmp_path / "t.cir")
    flat = Elaborator(deck).elaborate_deck()
    (m1,) = flat.elements
    assert m1.name == "x1.m1"
    assert m1.params["w"] == 3.0
    assert m1.model is not None
    assert m1.model.params["vth0"] == 0.5


def test_toplevel_subckts() -> None:
    deck = DeckLoader().load_text(
        ".subckt top a b\nx1 a b helper\n.ends\n.subckt helper a b\nr1 a b 1\n.ends\n"
    )
    assert deck.toplevel_subckts() == ["top"]


# --- elaboration: scopes, multiplier ----------------------------------------------------------
PROBE = """\
.param gp=3
.subckt sub a b w=2 l=1
.param loc=w*gp
.param w2='w+1'
r1 a b {loc}
r2 a b {w2} m=3
r3 a b r='w*l'
.ends
.subckt outer a b k=5
.param gp=7
x1 a b sub w={k}
x2 a b sub
.ends
v1 1 0 1
x1 1 0 sub w=10
x2 1 0 sub m=2
x3 1 0 outer
"""


def test_dynamic_scopes_match_ngspice() -> None:
    flat, el = flatten(PROBE)
    assert not el.diags.items
    e = by_name(flat)
    got = {n: (e[n].value if e[n].value is not None else e[n].params["r"]) for n in e if n != "v1"}  # type: ignore[attr-defined]
    assert got == {  # values from ngspice-47 ``listing expand``
        "x1.r1": 30.0,
        "x1.r2": 11.0,
        "x1.r3": 10.0,
        "x2.r1": 6.0,
        "x2.r2": 3.0,
        "x2.r3": 2.0,
        "x3.x1.r1": 35.0,  # gp = 7 comes from the *calling* subcircuit
        "x3.x1.r2": 6.0,
        "x3.x1.r3": 5.0,
        "x3.x2.r1": 14.0,
        "x3.x2.r2": 3.0,
        "x3.x2.r3": 2.0,
    }


def test_multiplier_rule_matches_ngspice() -> None:
    """Header without ``m``: inner devices get the instance's ``m``, replacing their own."""
    flat, _ = flatten(PROBE)
    m = {e.name: e.params["m"] for e in flat.elements if e.letter == "r"}
    assert m["x1.r1"] == 1.0 and m["x2.r1"] == 2.0
    assert m["x2.r2"] == 2.0  # the explicit m=3 on the line is replaced
    assert m["x3.x1.r1"] == 1.0  # nested: not multiplied
    text = (
        ".subckt sub a b\nr1 a b 100 m=3\n.ends\n"
        ".subckt mid a b m=1\nr1 a b 100 m=m\nx1 a b sub\n.ends\n"
        ".subckt top a b\nx1 a b sub m=5\n.ends\n"
        "x1 1 0 mid m=2\nx2 1 0 top m=2\n"
    )
    flat, _ = flatten(text)
    m = {e.name: e.params["m"] for e in flat.elements}
    assert m["x1.r1"] == 2.0  # header declares m: line is left alone, m=m
    assert m["x1.x1.r1"] == 1.0  # header declares m: nested call is not forced (default 1)
    assert m["x2.x1.r1"] == 2.0  # top has no m: forced to its instance's m, replacing m=5


def test_instance_params_override_body_params_override_defaults() -> None:
    flat, _ = flatten(
        ".subckt s a b w=1\n.param w=2 x=w*10\nr1 a b {x}\n.ends\nx1 1 0 s\nx2 1 0 s w=5\n"
    )
    e = by_name(flat)
    assert e["x1.r1"].value == 20.0  # type: ignore[attr-defined]  # body .param beats header default
    assert e["x2.r1"].value == 50.0  # type: ignore[attr-defined]  # instance beats both


def test_if_blocks_in_subckt_see_instance_parameters() -> None:
    text = (
        ".subckt s a b mode=0\n"
        ".if (mode == 0)\nr1 a b 1\n.elseif (mode == 1)\nr1 a b 2\n"
        ".if (mode > 0)\nr9 a b 9\n.endif\n.else\nr1 a b 3\n.endif\n.ends\n"
        "x0 1 0 s\nx1 1 0 s mode=1\nx2 1 0 s mode=5\n"
    )
    flat, el = flatten(text)
    assert not el.diags.items
    vals = {e.name: e.value for e in flat.elements}
    assert vals == {"x0.r1": 1.0, "x1.r1": 2.0, "x1.r9": 9.0, "x2.r1": 3.0}


def test_nodes_ground_and_hierarchy() -> None:
    flat, _ = flatten(
        ".subckt s a b\nr1 a n1 1\nr2 n1 b 1\nr3 n1 gnd 1\nr4 n1 0 1\n.ends\n"
        ".subckt t a\nx1 a mid s\nx2 mid 0 s\n.ends\nxt in t\n"
    )
    nodes = {e.name: e.nodes for e in flat.elements}
    assert nodes["xt.x1.r1"] == ("in", "xt.x1.n1")
    assert nodes["xt.x1.r2"] == ("xt.x1.n1", "xt.mid")
    assert nodes["xt.x2.r2"] == ("xt.x2.n1", "0")
    assert nodes["xt.x1.r3"] == ("xt.x1.n1", "0")


def test_cycles_and_undefined_parameters_are_diagnosed() -> None:
    flat, el = flatten(".param a=b\n.param b=a\nr1 x 0 {a}\nr2 x 0 {nosuch}\nr3 x 0 5\n")
    codes = sorted(d.code for d in el.diags)
    assert codes == ["bad-param-value", "bad-param-value"] or "bad-param-value" in codes
    assert [e.name for e in flat.elements] == ["r1", "r2", "r3"]
    assert flat.elements[2].value == 5.0
    assert flat.elements[0].value is None


def test_required_parameter_that_refers_to_itself() -> None:
    flat, el = flatten(".subckt s a b w=w\nr1 a b {w}\n.ends\nx1 1 0 s\nx2 1 0 s w=3\n")
    assert [d.code for d in el.diags] == ["bad-param-value"]
    assert "itself" in el.diags.items[0].message
    assert by_name(flat)["x2.r1"].value == 3.0  # type: ignore[attr-defined]


def test_temper_is_the_circuit_temperature() -> None:
    text = ".model rm r tc1=0.001\nr1 a b 100 rm\n.param t2='temper*2'\nr2 a b {t2}\n"
    flat, _ = flatten(text, temperature=50.0)
    assert by_name(flat)["r2"].value == 100.0  # type: ignore[attr-defined]


def test_user_functions() -> None:
    flat, el = flatten(".func sq(x) {x*x}\n.func add(a,b) = a+b\nr1 a b {sq(3)+add(1,2)}\n")
    assert not el.diags.items
    assert flat.elements[0].value == 12.0


def test_behavioral_values_are_reduced_not_evaluated() -> None:
    flat, el = flatten(
        ".param k=2\n.subckt s p n\nr1 p n r='abs(v(p,n))*k'\nr2 p n 'v(p)+1'\n.ends\n"
        "x1 a b s\nr3 a b 5\nr4 a b r='i(v1)*2'\n"
    )
    elems = by_name(flat)
    r1, r2 = elems["x1.r1"], elems["x1.r2"]
    assert r1.behavioral == ["r"] and r2.behavioral == ["r"]  # positional value kept, too
    expr = r1.params["r"].expr  # type: ignore[union-attr]
    assert expr.controls == ("a", "b") and expr.to_text() == "(abs(v(a,b))*2.0)"
    assert not elems["r3"].behavioral
    # current control is not supported: flagged with the reason
    assert elems["r4"].params["r"].expr is None  # type: ignore[union-attr]
    assert [d.code for d in el.diags] == ["behavioral-element"]
    assert "i()" in el.diags.items[0].message


def test_string_parameter_values_for_models_only() -> None:
    flat, el = flatten(
        ".model mm foo type=n flag=nosuch w=2\nq1 c b e mm\n.param p=zzz\nr1 a b {p}\n"
    )
    q = flat.elements[0]
    assert q.model is not None
    assert q.model.params["type"] == "n"
    assert q.model.params["w"] == 2.0
    assert any(d.code == "bad-param-value" for d in el.diags)  # .param p=zzz is an error


def test_unsupported_elements_reported_once_per_type() -> None:
    _, el = flatten("b1 a b v=1\nb2 a b v=2\nh1 a b v1 1\n")
    codes = [d.code for d in el.diags]
    assert codes == ["unsupported-element", "unsupported-element"]


# --- elaboration: models and bins -------------------------------------------------------------
BINNED = """\
.option scale=1u
.subckt nch d g s b
.param l=1 w=1 nf=1
m0 d g s b nch__model l={l} w={w} nf={nf}
.model nch__model.0 nmos lmin=0.15e-6 lmax=0.5e-6 wmin=0.5e-6 wmax=1e-6 level=54 id=0
.model nch__model.1 nmos lmin=0.5e-6 lmax=1e-6 wmin=0.5e-6 wmax=1e-6 level=54 id=1
.model nch__model.2 nmos lmin=0.15e-6 lmax=0.5e-6 wmin=1e-6 wmax=2e-6 level=54 id=2
.model nch__model.3 nmos lmin=0.5e-6 lmax=1e-6 wmin=1e-6 wmax=2e-6 level=54 id=3
.ends
"""


def chosen(l: float, w: float, nf: float = 1.0) -> float | None:  # noqa: E741
    deck = DeckLoader().load_text(BINNED)
    el = Elaborator(deck)
    flat = el.elaborate_subckt("nch", {"l": l, "w": w, "nf": nf})
    if not flat.elements or flat.elements[0].model is None:
        return None
    v = flat.elements[0].model.params["id"]
    assert isinstance(v, float)
    return v


def test_bin_selection_interior_and_scale() -> None:
    assert chosen(0.3, 0.7) == 0.0
    assert chosen(0.7, 0.7) == 1.0
    assert chosen(0.3, 1.5) == 2.0
    assert chosen(0.7, 1.5) == 3.0
    flat = Elaborator(DeckLoader().load_text(BINNED)).elaborate_subckt("nch", {"l": 0.3, "w": 0.7})
    m0 = flat.elements[0]
    assert m0.params["l"] == pytest.approx(0.3e-6)  # .option scale applied to l and w
    assert m0.params["w"] == pytest.approx(0.7e-6)
    assert m0.name == "m0" and m0.model is not None and m0.model.name == "nch__model.0"


def test_bin_edges_follow_ngspice() -> None:
    """Shared edge: the bin defined last wins; +-1 nm tolerance, also at the outer edges."""
    assert chosen(0.5, 0.7) == 1.0  # edge between id 0 (l<0.5) and 1 (l>=0.5): last wins
    assert chosen(0.3, 1.0) == 2.0  # w edge between 0 and 2... last wins
    assert chosen(0.15, 0.7) == 0.0  # lowest edge
    assert chosen(0.1491, 0.7) == 0.0  # 0.9 nm below the lowest l edge: still inside
    assert chosen(0.1489, 0.7) is None  # 1.1 nm below
    assert chosen(1.0009, 0.7) == 1.0  # outer upper edge + 0.9 nm
    assert chosen(1.0011, 0.7) is None
    assert chosen(0.3, 2.0009) == 2.0
    assert chosen(0.3, 2.0011) is None


def test_nf_is_not_divided_out() -> None:
    assert chosen(0.3, 1.5, nf=2.0) == chosen(0.3, 1.5, nf=1.0) == 2.0


def test_global_and_local_models_and_unknown_model() -> None:
    flat, el = flatten(
        ".param vt=0.4\n.model gm nmos vth0={vt}\n"
        ".subckt s d g\n.param vt=0.9\n.model lm nmos vth0={vt}\nm1 d g 0 0 lm\nm2 d g 0 0 gm\n"
        "m3 d g 0 0 nosuch\n.ends\nx1 1 2 s\n"
    )
    m = by_name(flat)
    assert m["x1.m1"].model.params["vth0"] == 0.9  # type: ignore[attr-defined]  # local scope
    assert m["x1.m2"].model.params["vth0"] == 0.4  # type: ignore[attr-defined]  # global scope
    assert "x1.m3" not in m
    assert [d.code for d in el.diags] == ["unknown-model"]


def test_bjt_nodes_are_everything_before_the_model() -> None:
    flat, _ = flatten(
        ".model vb npn level=9\nq1 c b e s t vb dtemp=2 m=1\nq2 c b e vb 4\n"
        "d1 a k dm 2\n.model dm d\n"
    )
    q1, q2, d1 = flat.elements
    assert q1.nodes == ("c", "b", "e", "s", "t") and q1.params["dtemp"] == 2.0
    assert q2.nodes == ("c", "b", "e") and q2.extra == ("4",)
    assert d1.nodes == ("a", "k") and d1.model is not None and d1.extra == ("2",)


def test_resistor_value_or_model() -> None:
    flat, _ = flatten(".model rm r rsh=10\nr1 a b 1k\nr2 a b rm l=1u w=2u\nr3 a b {1+1} rm\n")
    r1, r2, r3 = flat.elements
    assert r1.value == 1000.0 and r1.model is None
    assert r2.value is None and r2.model is not None and r2.params["l"] == 1e-6
    assert r3.value == 2.0 and r3.model is not None


def test_recursion_is_detected() -> None:
    flat, el = flatten(".subckt s a b\nx1 a b s\n.ends\nx1 1 0 s\n")
    assert "recursive-subckt" in [d.code for d in el.diags]
    assert not flat.elements


def test_port_count_mismatch() -> None:
    _, el = flatten(".subckt s a b\nr1 a b 1\n.ends\nx1 1 s\n")
    assert [d.code for d in el.diags] == ["port-mismatch"]
