# SPDX-License-Identifier: GPL-3.0-or-later
"""Behavioural resistors and capacitors (``r='f(v(a,b))'``): expressions, stamps, HB, noise.

The ngspice-47 semantics these tests pin down were measured in the reference container
(``tools/refsim/work/bprobe``, DISC-016); the PDK devices are compared with ngspice in
``tests/integration/test_bench_vs_ngspice.py`` (``sky_res_high_po_r``, ``gf_cap_nmos_c``, ...).
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from pdkinspector.core.analysis.ac import port_admittance
from pdkinspector.core.analysis.hb import Drive, HarmonicBalance, HbSpec
from pdkinspector.core.analysis.noise import K_BOLTZMANN, port_noise_currents
from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.circuit.circuit import Circuit
from pdkinspector.core.export.ngspice import emit
from pdkinspector.core.netlist.behavioral import NodeExpr, reduce_expression
from pdkinspector.core.netlist.elaborate import Elaborator
from pdkinspector.core.netlist.expr import UndefinedParameter, Value
from pdkinspector.core.netlist.library import DeckLoader


def expr(text: str, params: dict[str, float] | None = None) -> NodeExpr:
    env = params or {}

    def lookup(name: str) -> Value:
        if name in env:
            return env[name]
        raise UndefinedParameter(name)

    return reduce_expression(text, lookup, None, lambda n: n)


# --- expressions -------------------------------------------------------------------------------
SMOOTH = [
    "1k*(1+0.3*abs(v(a,b))+0.01*v(a,b)**2)",
    "exp(0.7*v(a))*sqrt(1+v(b)*v(b))",
    "log(cosh((v(a)-v(b)-0.3)/0.2))",
    "tanh(3*v(a,b)+1)/(1+v(b)**2)",
    "pow(v(a)+3,2.5)-pwr(v(b)-2,3)+atan(v(a)*v(b))",
    "max(1e-2,2*tanh(v(a,b)))+min(v(a),v(b),3)",
    "v(a)>v(b)?sin(v(a)):cos(v(b))",
    "limit(v(a),-0.5,0.5)+uramp(v(b))+sqr(v(a))+log10(2+v(b))",
    "sinh(v(a))*asinh(v(b))+atanh(0.5*tanh(v(a)))",
]


@pytest.mark.parametrize("text", SMOOTH)
def test_gradient_matches_finite_differences(text: str) -> None:
    e = expr(text)
    assert set(e.controls) <= {"a", "b"}
    for va, vb in ((0.3, -0.2), (-0.7, 0.45), (1.1, 0.9)):
        v = {"a": va, "b": vb}
        x = np.array([v[n] for n in e.controls])
        val, grad = e.evaluate(x)
        for k in range(len(x)):
            h = 1e-6
            up, dn = x.copy(), x.copy()
            up[k] += h
            dn[k] -= h
            fd = (e.evaluate(up)[0] - e.evaluate(dn)[0]) / (2 * h)
            assert grad[k] == pytest.approx(fd, rel=1e-6, abs=1e-9), (text, k)
        assert math.isfinite(val)


def test_b_source_semantics_measured_in_ngspice() -> None:
    """Values measured with ngspice-47 B sources at v(x) = -2, v(y) = 0.5 (DISC-016)."""
    cases = {
        "pow(v(x),3)": -8.0,  # real power (.param arithmetic would give +8)
        "v(x)**3": -8.0,
        "v(x)^3": -8.0,
        "pwr(v(x),3)": -8.0,
        "v(x)**2.5": 0.0,  # negative base, non-integer exponent
        "pow(v(x),-1)": -0.5,
        "pow(v(x),2)": 4.0,
        "exp(v(y)*1000)": 1e99,  # saturates
        "u(v(x))+2*u(v(y))+4*uramp(v(y))": 4.0,
        "abs(v(x))*sgn(v(x))": -2.0,
        "nint(v(y))+100*floor(v(x)*0.75)+1000*ceil(v(x)*0.75)": -1200.0,
        "atanh(v(y))": 0.549306144,
        "limit(v(x),0,1)": 0.0,  # clamps (.param limit() is a statistical function)
    }
    for text, ref in cases.items():
        e = expr(text)
        x = np.array([{"x": -2.0, "y": 0.5}[n] for n in e.controls])
        assert e.evaluate(x)[0] == pytest.approx(ref, rel=1e-6), text
    for text in ("sqrt(v(x))", "ln(v(x))", "log10(v(x))"):  # errors in ngspice
        assert math.isnan(expr(text).evaluate(np.array([-2.0]))[0])


def test_reduction_folds_parameters_and_maps_nodes() -> None:
    deck = DeckLoader().load_text(
        ".param rs=100\n.func sq(x) {x*x}\n.subckt s 1 2 k=2\nrb 1 2 r='rs*(1+sq(v(1,2))/k)'\n"
        ".ends\nx1 a b s\n"
    )
    flat = Elaborator(deck).elaborate_deck()
    (el,) = flat.elements
    e = el.params["r"].expr  # type: ignore[union-attr]
    assert e is not None and e.controls == ("a", "b")
    assert e.evaluate(np.array([0.5, -0.5]))[0] == pytest.approx(100 * (1 + 1 / 2))
    assert "rs" not in e.to_text() and "v(a,b)" in e.to_text()


def test_undeclared_instance_parameters_are_ignored_like_ngspice() -> None:
    """Measured (DISC-017): ``x1 1 0 s1 l=2`` does not set ``l`` when ``s1`` does not declare it;
    the global ``l`` stays visible. Body ``.param`` names can be overridden."""
    deck = DeckLoader().load_text(
        ".param l=5\n.subckt s1 a b w=1 cl=l\nr1 a b r={cl*1k+w}\n.ends\n"
        ".subckt s3 a b\n.param k=2\nr1 a b r={k*1k}\n.ends\n"
    )
    el = Elaborator(deck)
    (r1,) = el.elaborate_subckt("s1", {"l": 2.0}).elements
    assert r1.params["r"] == 5001.0
    assert [d.code for d in el.diags] == ["undeclared-param"]
    (r3,) = el.elaborate_subckt("s3", {"k": 4.0}).elements
    assert r3.params["r"] == 4000.0


# --- circuit elements --------------------------------------------------------------------------
def one_port(quantity: str, text: str, dc: float, scale: float = 1.0, noisy: bool = False):  # type: ignore[no-untyped-def]
    c = Circuit()
    c.vsource("vs", "a", "0", dc=dc, ac=1.0)
    c.behavioral("b1", "a", "0", quantity, expr(text), scale, noisy)
    system = c.compile()
    return system, solve_op(system).x


def test_dc_and_ac_match_the_ngspice_measurement() -> None:
    """tools/refsim/work/bprobe/probe.cir: 0.7 V, r0 = 1k, a = 0.3."""
    system, x = one_port("r", "1k*(1+0.3*abs(v(a)))", 0.7)
    assert -x[system.branch("vs")] == pytest.approx(5.78512e-4, rel=1e-5)
    y = port_admittance(system, x, [1e6], ["vs"])[0, 0, 0]
    assert y.real == pytest.approx(6.83013e-4, rel=1e-5)
    system, x = one_port("r", "1k*(1+0.3*abs(v(a)))", 0.7, scale=2.0)  # m = 2
    assert -x[system.branch("vs")] == pytest.approx(1.15702e-3, rel=1e-5)
    # c=: I = C(v) dv/dt; q=: I = dq/dt
    system, x = one_port("c", "1p*(1+0.3*v(a)*v(a))", 0.7)
    assert port_admittance(system, x, [1e6], ["vs"])[0, 0, 0].imag == pytest.approx(
        7.20681e-6, rel=1e-5
    )
    system, x = one_port("q", "1p*(v(a)+0.3*v(a)**3)", 0.7)
    assert port_admittance(system, x, [1e6], ["vs"])[0, 0, 0].imag == pytest.approx(
        9.05407e-6, rel=1e-5
    )


def current(sol, k):  # type: ignore[no-untyped-def]
    return -sol.phasor("i(vs)", k)


def test_hb_of_a_polynomial_behavioural_resistor() -> None:
    """I = V/R with R = 1/(a1 + a2 v + a3 v^2): the polynomial conductance of VER-UNIT-NL-01."""
    a1, a2, a3 = 2e-3, 5e-4, 3e-4
    system, x0 = one_port("r", f"1/({a1}+{a2}*v(a)+{a3}*v(a)*v(a))", 0.0)
    amp = 0.8
    (sol,) = HarmonicBalance(system, HbSpec((1e6,), (3,)), x0).solve([Drive("vs", 0, amp)])
    assert current(sol, (1,)) == pytest.approx(a1 * amp + 0.75 * a3 * amp**3, rel=1e-8)
    assert current(sol, (2,)) == pytest.approx(a2 * amp**2 / 2, rel=1e-8)
    assert current(sol, (3,)) == pytest.approx(a3 * amp**3 / 4, rel=1e-8)


@pytest.mark.parametrize(
    ("quantity", "text"), [("c", "1p*(1+0.4*v(a))"), ("q", "1p*(v(a)+0.2*v(a)*v(a))")]
)
def test_hb_of_a_linear_c_of_v(quantity: str, text: str) -> None:
    """C = c0 (1 + k v), v = A cos wt: I1 = j w c0 A, I2 = j w c0 k A^2 / 2 (c= and q= alike)."""
    c0, k, f, amp = 1e-12, 0.4, 1e6, 0.5
    system, x0 = one_port(quantity, text, 0.0)
    (sol,) = HarmonicBalance(system, HbSpec((f,), (4,)), x0).solve([Drive("vs", 0, amp)])
    w = 2 * np.pi * f
    assert current(sol, (1,)) == pytest.approx(1j * w * c0 * amp, rel=1e-8)
    assert current(sol, (2,)) == pytest.approx(1j * w * c0 * k * amp**2 / 2, rel=1e-8)
    assert abs(current(sol, (3,))) < 1e-12 * abs(current(sol, (1,)))


def test_noise_follows_ngspice_noisy_flag() -> None:
    """Noiseless by default (a B source); ``noisy=1``: 4kT/R at the operating point."""
    for noisy in (False, True):
        system, x = one_port("r", "1k*(1+0.3*abs(v(a)))", 0.5, scale=2.0, noisy=noisy)
        pn = port_noise_currents(system, x, [1e3], ["vs"])
        r_op = 1000 * (1 + 0.3 * 0.5) / 2.0
        expect = 4 * K_BOLTZMANN * system.temperature / r_op if noisy else 0.0
        assert pn.CY[0, 0, 0].real == pytest.approx(expect, rel=1e-12)


def test_export_folds_m_of_a_behavioural_capacitor() -> None:
    """ngspice-47 mistranslates m on ``C c='...'`` (scales it by 1e-9, or fails inside a
    subcircuit): the exported deck multiplies the expression instead."""
    deck = DeckLoader().load_text(
        "c1 a 0 c='1p*(1+v(a))' m=2\nc2 b 0 c='1p*(1+v(b))'\nc3 c 0 q='1p*v(c)' m=2\n"
    )
    text = emit(Elaborator(deck).elaborate_deck())
    lines = {ln.split()[0]: ln for ln in text.splitlines()[1:] if ln[:1] == "c"}
    assert "m=" not in lines["c1"] and "c='2.0*" in lines["c1"]
    assert "m=" not in lines["c2"].replace("m=1.0", "")
    assert "m=2.0" in lines["c3"]  # the q= form takes m correctly


# --- through the session and a bench -----------------------------------------------------------
LIB = """\
.subckt res_vc r0 r1 l=10 w=1
rbody r0 r1 r='100*l/w*(1+0.1*abs(v(r0,r1)))'
.ends
.subckt cap_tanh p n
c1 p n c='1p*(1.05+tanh(4*v(p,n)-2))'
.ends
.subckt cap_alias p n c_length=l c_width=w
c1 p n c='1e-3*c_length*c_width*(1+0.1*v(p,n))'
.ends
.subckt res_placeholder r0 r1
.param l = -1 w = 2
rbody r0 r1 r='100*l/w*(1+0.1*abs(v(r0,r1)))'
.ends
"""


@pytest.fixture(scope="module")
def session(tmp_path_factory: pytest.TempPathFactory):  # type: ignore[no-untyped-def]
    from ..conftest import synthetic_session

    return synthetic_session(tmp_path_factory.mktemp("behavioral"), LIB)


def test_session_rejects_placeholders_and_undeclared_parameters(session) -> None:  # type: ignore[no-untyped-def]
    from pdkinspector.core.session import SessionError

    with pytest.raises(SessionError, match="placeholder; enter l"):
        session.instantiate("res_placeholder", {})
    session.instantiate("res_placeholder", {"l": 5.0})
    with pytest.raises(SessionError, match="has no parameter length"):
        session.instantiate("res_vc", {"length": 5.0})


def test_voltage_coefficient_bench_on_a_behavioural_resistor(session) -> None:  # type: ignore[no-untyped-def]
    from pdkinspector.core.testbench import get_bench

    dut = session.instantiate("res_vc", {"l": 10.0, "w": 1.0})
    r = get_bench("res.r_vs_v").run(dut, {"v": {"start": -1.0, "stop": 1.0, "points": 21}})
    # R = 1000 (1 + 0.1 |V|) is not a quadratic, but close enough for valid coefficients
    assert r.scalars["R0"].value == pytest.approx(1000.0, rel=3e-2)
    assert r.scalars["R_VC2"].valid
    noise = get_bench("res.noise").run(dut)
    assert any("without thermal noise" in n for n in noise.notes)


def test_coefficients_of_a_tanh_shaped_c_of_v_are_flagged(session) -> None:  # type: ignore[no-untyped-def]
    """A quadratic cannot describe a MOS-capacitor C(V): C0 is the simulated value at 0 V and the
    voltage coefficients are marked invalid."""
    from pdkinspector.core.testbench import get_bench

    r = get_bench("cap.c_vs_v").run(session.instantiate("cap_tanh", {}))
    assert r.scalars["C0"].value == pytest.approx(1e-12 * (1.05 + math.tanh(-2.0)), rel=1e-6)
    assert not r.scalars["C_VC1"].valid and "deviates" in r.scalars["C_VC1"].description


def test_geometry_presets_use_aliases_and_skip_placeholders(session) -> None:  # type: ignore[no-untyped-def]
    """gf180 declares ``c_length=l``: the preset fills ``c_length``; sky130's ``l = -1`` is a
    placeholder, not a geometry (it used to give ``l = -2``, a negative resistor)."""
    alias = session.geometry_presets("cap_alias")
    assert set(alias["typical"]) == {"c_length", "c_width"}
    session.instantiate("cap_alias", alias["typical"])
    ph = session.geometry_presets("res_placeholder")
    assert ph["minimum"] == {"l": 2.0, "w": 2.0}
    assert all(v > 0 for p in ph.values() for v in p.values())
