# SPDX-License-Identifier: GPL-3.0-or-later
"""Model mapping, flat-netlist emitter, passives and the ``elaborate`` command."""

from __future__ import annotations

from pathlib import Path

import pytest

from pdkinspector.cli import main as cli_main
from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.export.ngspice import emit
from pdkinspector.core.netlist.elaborate import Elaborator, FlatNetlist
from pdkinspector.core.netlist.library import DeckLoader
from pdkinspector.core.netlist.modelmap import CircuitBuilder, binding_for
from tools.refsim.parse_cases import fixture_deck

from ..conftest import OSDI_DIR

BUILDER = CircuitBuilder(OSDI_DIR)


def flat_of(text: str) -> FlatNetlist:
    return Elaborator(DeckLoader().load_text(text)).elaborate_deck()


def nfet_current(m: float = 1.0, temperature: float = 27.0) -> float:
    deck = fixture_deck("nfet_01v8")
    flat = Elaborator(deck, temperature=temperature).elaborate_subckt(
        "sky130_fd_pr__nfet_01v8", {"l": 0.15, "w": 1.0, "m": m}
    )
    ckt = BUILDER.build(flat, temperature=temperature).circuit
    for port, v in (("d", 1.0), ("g", 1.0), ("s", 0.0), ("b", 0.0)):
        ckt.vsource("v" + port, port, "0", v)
    return -solve_op(ckt.compile()).i("vd")


def test_sky130_nfet_maps_to_bsim4v8_and_scales_with_m() -> None:
    i1, i2 = nfet_current(1.0), nfet_current(2.0)
    assert i1 == pytest.approx(6.9421e-5, rel=1e-3)  # ngspice: 6.94215e-05
    assert i2 == pytest.approx(2 * i1, rel=1e-6)  # VER-SELF-04: m=2 doubles the current


def test_binding_table() -> None:
    flat = flat_of(
        ".model n1 nmos level=54 version=4.5\n.model n2 nmos level=1\n.model n3 nmos\n"
        ".model b9 npn level=9\n.model b1 npn level=1\n.model dd d level=3\n.model dx d level=7\n"
        ".model p103 psp103va\n.model unk foo\n"
        "m1 d g s b n1 l=1u w=1u\nm2 d g s b n2 l=1u w=1u\nm3 d g s b n3 l=1u w=1u\n"
        "q1 c b e s t b9\nq2 c b e s b1\nd1 a k dd\nd2 a k dx\nn1 d g s b p103\nn2 d g s b unk\n"
    )
    got = {e.name: binding_for(e) for e in flat.elements}
    assert got["m1"][0] is not None and got["m1"][0].osdi == "bsim4v8"
    assert got["m2"][0] is None and "level 1" in got["m2"][1]
    assert got["m3"][0] is None
    assert got["q1"][0] is not None and got["q1"][0].osdi == "vbic_1p3_5t"
    assert got["q2"][0] is not None and got["q2"][0].osdi == "bjt"
    assert got["d1"][0] is not None and got["d1"][0].osdi == "diode"
    assert got["d2"][0] is None
    assert got["n1"][0] is not None and got["n1"][0].osdi == "psp103"
    assert got["n2"][0] is None and "foo" in got["n2"][1]


def test_unsupported_models_are_reported_not_dropped() -> None:
    flat = flat_of(".model n2 nmos level=1\nm1 d g s b n2 l=1u w=1u\nr1 d g 1k\n")
    res = BUILDER.build(flat)
    assert [d.code for d in res.diagnostics] == ["unsupported-model"]
    assert res.skipped == ["m1"]
    assert "r1" in res.circuit.elements


def test_unmapped_parameters_are_warned_about() -> None:
    flat = flat_of(
        ".model b9 npn level=9 is=1e-18 nosuchparam=1\nq1 c b e s t b9 dtemp=1 bogus=2\n"
    )
    res = BUILDER.build(flat)
    codes = sorted(d.code for d in res.diagnostics)
    assert codes == ["unmapped-instance-param", "unmapped-model-param"]


def test_resistor_model_matches_ngspice_formula() -> None:
    """R = rsh (l - 2 short) / (w - 2 dw); tc1/tc2 relative to the model's tnom (verified against
    ngspice for sky130 ``res_generic_po`` to 1e-15 in test_dc_matches_ngspice)."""
    flat = flat_of(
        ".model rm r rsh=48.2 dw=2.8e-8 tc1r=0.0008916 tc2r=8.443e-07 tnom=30\n"
        "r1 a 0 rm l=10u w=1u\nr2 b 0 100 tc1=0.01 m=2\n"
    )
    ckt = BUILDER.build(flat, temperature=27.0, tnom=27.0).circuit
    ckt.vsource("va", "a", "0", 0.5)
    ckt.vsource("vb", "b", "0", 0.5)
    op = solve_op(ckt.compile())
    f = 1 + 0.0008916 * (27 - 30) + 8.443e-07 * 9
    assert 0.5 / -op.i("va") == pytest.approx(48.2 * 10e-6 / (1e-6 - 2 * 2.8e-8) * f, rel=1e-9)
    assert 0.5 / -op.i("vb") == pytest.approx(50.0, rel=1e-9)  # tnom = temperature, m = 2


def test_emit_is_plain_numeric_ngspice() -> None:
    text = emit(
        flat_of(
            ".param w=2u\n.model nm nmos level=54 vth0={0.5+0.1}\n"
            ".subckt s d g\nm1 d g 0 0 nm l=1u w={w}\n.ends\nx1 a b s\nx2 c d s w=3u\n"
            ".subckt s2 d g w=1u\nm1 d g 0 0 nm l=1u w={w}\n.ends\nx3 e f s2 w=3u\n"
        ),
        title="t",
        temperature=50.0,
    )
    lines = text.splitlines()
    assert lines[0] == "t"
    assert lines[1].startswith("m.x1.m1 a b 0 0 nm ")  # global model keeps its name
    assert "w=2e-06" in lines[1]
    # ngspice ignores an instance parameter the subcircuit does not declare (DISC-017): x2 sees
    # the global w; x3 declares w
    assert "w=2e-06" in lines[2] and "w=3e-06" in lines[3]
    assert sum(ln.startswith(".model nm nmos") for ln in lines) == 1
    assert any(ln.startswith(".model nm nmos") and "vth0=0.6" in ln for ln in lines)
    assert lines[-1] == ".temp 50.0"
    assert "{" not in text and "'" not in text  # nothing symbolic is left


def test_cli_elaborate(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lib = tmp_path / "t.lib"
    lib.write_text(
        ".lib tt\n.param vt=0.4\n.model nm nmos level=54 vth0={vt}\n"
        ".subckt dev d g s b\n.param l=1u w=2u\nm1 d g s b nm l={l} w={w}\n.ends\n.endl tt\n",
        encoding="utf-8",
    )
    assert cli_main(["elaborate", str(lib), "--list-sections"]) == 0
    assert capsys.readouterr().out.split() == ["tt"]
    assert cli_main(["elaborate", str(lib), "-s", "tt"]) == 0
    assert capsys.readouterr().out.split() == ["dev"]
    out = tmp_path / "flat.cir"
    assert (
        cli_main(
            ["elaborate", str(lib), "-s", "tt", "-d", "dev", "-p", "w=5e-6", "--emit", str(out)]
        )
        == 0
    )
    text = out.read_text(encoding="utf-8")
    assert "w=5e-06" in text and "vth0=0.4" in text
    assert cli_main(["elaborate", str(lib), "-s", "tt", "-d", "nosuch"]) == 2
