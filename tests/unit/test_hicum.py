# SPDX-License-Identifier: GPL-3.0-or-later
"""HICUM/L2 and HICUM/L0 through OSDI: model mapping (ngspice level 8 / 7), terminal handling,
polarity, the electrical thermal node and its Newton damping."""

from __future__ import annotations

import pytest

from pdkinspector.core.analysis.device_op import solve_device
from pdkinspector.core.analysis.op import solve_op
from pdkinspector.core.netlist.elaborate import Elaborator, FlatNetlist
from pdkinspector.core.netlist.library import DeckLoader
from pdkinspector.core.netlist.modelmap import CircuitBuilder, binding_for
from pdkinspector.core.osdi.instance import SimParams
from pdkinspector.core.osdi.library import OsdiLibrary
from tools.refsim.osdi_single import HICUM_L0_DEMO, HICUM_L2_DEMO

from ..conftest import OSDI_DIR

BUILDER = CircuitBuilder(OSDI_DIR)


def _card(params: dict[str, float | int | str]) -> str:
    return " ".join(f"{k}={v}" for k, v in params.items() if k != "tnom")


def flat_of(text: str) -> FlatNetlist:
    return Elaborator(DeckLoader().load_text(text)).elaborate_deck()


def ic(text: str, bias: dict[str, float]) -> float:
    ckt = BUILDER.build(flat_of(text)).circuit
    for node, v in bias.items():
        ckt.vsource("v" + node, node, "0", v)
    return -solve_op(ckt.compile()).i("vc")


def test_levels_bind_to_the_hicum_libraries() -> None:
    flat = flat_of(
        ".model h2 npn level=8\n.model h0 pnp level=7\n.model h2p pnp level=8\n"
        "q1 c b e h2\nq2 c b e s h0\nq3 c b e s t h2p\n"
    )
    got = {e.name: binding_for(e)[0] for e in flat.elements}
    assert got["q1"] is not None and got["q1"].osdi == "hicum_l2" and got["q1"].set_type
    assert got["q2"] is not None and got["q2"].osdi == "hicum_l0"
    assert got["q3"] is not None and got["q3"].n_terminals == 5


def test_three_terminal_instance_gets_a_grounded_substrate() -> None:
    res = BUILDER.build(flat_of(f".model h2 npn level=8 {_card(HICUM_L2_DEMO)}\nq1 c b e h2\n"))
    assert not res.skipped and not [d for d in res.diagnostics if d.severity == "error"]
    assert res.circuit["q1"].nodes == ("c", "b", "e", "0")


@pytest.mark.parametrize("level,card", [(8, HICUM_L2_DEMO), (7, HICUM_L0_DEMO)])
def test_pnp_mirrors_the_npn(level: int, card: dict[str, float | int | str]) -> None:
    body = _card({k: v for k, v in card.items() if k != "flsh"})
    npn = ic(
        f".model q npn level={level} {body}\nq1 c b e s q\n",
        {"c": 1.5, "b": 0.8, "e": 0.0, "s": -1},
    )
    pnp = ic(
        f".model q pnp level={level} {body}\nq1 c b e s q\n",
        {"c": -1.5, "b": -0.8, "e": 0.0, "s": 1},
    )
    assert npn > 1e-5
    assert pnp == pytest.approx(-npn, rel=1e-9)


def test_four_and_five_node_instances_agree_with_the_thermal_node_at_ambient() -> None:
    """flsh = 0: the thermal node carries no power; tnode internal (4 nodes) or grounded (5)."""
    card = f".model q npn level=8 {_card({**HICUM_L2_DEMO, 'flsh': 0})}\n"
    bias = {"c": 1.5, "b": 0.85, "e": 0.0, "s": 0.0}
    four = ic(card + "q1 c b e s q\n", bias)
    five = ic(card + "q1 c b e s t q\n", {**bias, "t": 0.0})
    assert four == pytest.approx(five, rel=1e-12)


def test_self_heating_raises_the_collector_current() -> None:
    card = _card({k: v for k, v in HICUM_L2_DEMO.items() if k != "flsh"})
    bias = {"c": 1.5, "b": 0.85, "e": 0.0, "s": 0.0}
    cold = ic(f".model q npn level=8 {card} flsh=0\nq1 c b e s q\n", bias)
    hot = ic(f".model q npn level=8 {card} flsh=1\nq1 c b e s q\n", bias)
    assert hot > 1.05 * cold


def test_electrical_thermal_node_is_a_temperature_unknown() -> None:
    dev = OsdiLibrary.load(OSDI_DIR / "hicum_l2.osdi").device()
    assert dev.nodes[dev.node_index("tnode")].units == "V"  # declared electrical in the source
    assert dev.node_units("tnode") == "K"
    assert dev.node_units("ci") == "V"
    card = f".model q npn level=8 {_card({**HICUM_L2_DEMO, 'flsh': 1})}\n"
    ckt = BUILDER.build(flat_of(card + "q1 c b e s t q\nq2 c b e s q\n")).circuit
    for node, v in {"c": 1.5, "b": 0.8, "e": 0.0, "s": 0.0}.items():
        ckt.vsource("v" + node, node, "0", v)
    system = ckt.compile()
    kinds = dict(zip(system.unknown_names, system.unknown_kind, strict=True))
    assert kinds["t"] == "V"  # circuit nodes stay voltages (HB treats them as electrical)
    assert kinds["q2:tnode"] == "K"  # internal (unconnected) thermal node
    assert kinds["q2:ci"] == "V"


def test_large_temperature_step_is_not_limited_like_a_voltage() -> None:
    """Cold start of a self-heating point that needs a temperature rise of > 20 K: with the
    thermal node damped like a voltage (0.3 V/iteration) the Newton direction was scaled to
    nothing and the solver stalled."""
    dev = OsdiLibrary.load(OSDI_DIR / "hicum_l0.osdi").device()
    model = dev.new_model({**HICUM_L0_DEMO, "rth": 3000.0})
    inst = model.new_instance(
        {}, temperature=300.15, connected_terminals=4, sim=SimParams({"gmin": 1e-12})
    )
    op = solve_device(inst, [1.5, 0.8, 0.0, 0.0])
    t_rise = op.x[dev.node_index("tnode")]
    assert 5.0 < t_rise < 200.0
