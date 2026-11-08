# SPDX-License-Identifier: GPL-3.0-or-later
"""Programmatic circuit description (P2-5).

A :class:`Circuit` is a flat list of elements connected by named nodes. Ground is ``"0"`` (aliases
``gnd``, ``ground``). :meth:`Circuit.compile` turns it into an MNA :class:`~.system.System`.

Element conventions (SPICE):

* ``R``, ``C``, ``L`` between ``p`` and ``n``;
* ``V``: V(p) - V(n) = dc (+ ac phasor in AC); its branch current flows from ``p`` through the
  source to ``n`` (so a source delivering power has a negative branch current);
* ``I``: current ``dc`` flows from ``p`` through the source to ``n``;
* ``E`` (VCVS): V(p) - V(n) = gain * (V(cp) - V(cn));
* ``G`` (VCCS): current gm * (V(cp) - V(cn)) flows from ``p`` through the element to ``n``;
* ``B`` (behavioural branch between ``p`` and ``n``, value an expression of node voltages):
  ``r``: current ``scale * V(p,n) / r(v)``; ``c``: current ``scale * c(v) * dV(p,n)/dt`` (an extra
  unknown carries ``dV/dt``); ``q``: current ``scale * dq(v)/dt``. ngspice-47 semantics;
* OSDI devices: terminals in descriptor order.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..osdi.instance import OsdiModel, ParamValue, SimParams

if TYPE_CHECKING:
    from ..netlist.behavioral import NodeExpr
    from .system import System

GROUND = "0"
GROUND_ALIASES = frozenset({"0", "gnd", "ground", "gnd!"})


def canonical_node(name: str) -> str:
    return GROUND if name.lower() in GROUND_ALIASES else name


@dataclass
class Element:
    name: str
    nodes: tuple[str, ...]

    kind: str = field(init=False, default="?")


@dataclass
class Resistor(Element):
    r: float = 1.0
    tc1: float = 0.0
    tc2: float = 0.0
    noisy: bool = True
    kind: str = field(init=False, default="R")


@dataclass
class Capacitor(Element):
    c: float = 0.0
    kind: str = field(init=False, default="C")


@dataclass
class Inductor(Element):
    l: float = 0.0  # noqa: E741
    kind: str = field(init=False, default="L")


@dataclass
class VSource(Element):
    dc: float = 0.0
    ac: complex = 0.0
    kind: str = field(init=False, default="V")


@dataclass
class ISource(Element):
    dc: float = 0.0
    ac: complex = 0.0
    kind: str = field(init=False, default="I")


@dataclass
class VCVS(Element):
    gain: float = 1.0
    kind: str = field(init=False, default="E")


@dataclass
class VCCS(Element):
    gm: float = 0.0
    kind: str = field(init=False, default="G")


@dataclass
class BehavioralBranch(Element):
    """Nodes ``(p, n, *expr.controls)``; see the module docstring for ``quantity``."""

    quantity: str = "r"  # "r", "c" or "q"
    expr: NodeExpr | None = None
    scale: float = 1.0  # m (and the tc factor: divides r, multiplies c and q)
    noisy: bool = False  # r only: thermal noise 4kT/r(v) at the operating point (ngspice noisy=1)
    kind: str = field(init=False, default="B")


@dataclass
class OsdiElement(Element):
    model: OsdiModel | None = None
    params: dict[str, ParamValue] = field(default_factory=dict)
    kind: str = field(init=False, default="OSDI")


class Circuit:
    """Flat circuit. Temperatures are in degrees Celsius."""

    def __init__(
        self,
        title: str = "",
        temperature: float = 27.0,
        tnom: float = 27.0,
        sim_params: Mapping[str, float] | None = None,
    ) -> None:
        self.title = title
        self.temperature = temperature
        self.tnom = tnom
        self.sim_params = dict(sim_params or {})
        self.elements: dict[str, Element] = {}

    # --- construction -------------------------------------------------------------------------
    def _add(self, el: Element) -> Element:
        key = el.name.lower()
        if key in self.elements:
            raise ValueError(f"duplicate element name {el.name!r}")
        el.nodes = tuple(canonical_node(n) for n in el.nodes)
        self.elements[key] = el
        return el

    def resistor(
        self,
        name: str,
        p: str,
        n: str,
        r: float,
        tc1: float = 0.0,
        tc2: float = 0.0,
        noisy: bool = True,
    ) -> Resistor:
        if r == 0:
            raise ValueError(f"{name}: zero resistance (use a 0 V source)")
        el = Resistor(name, (p, n), r=r, tc1=tc1, tc2=tc2, noisy=noisy)
        self._add(el)
        return el

    def capacitor(self, name: str, p: str, n: str, c: float) -> Capacitor:
        el = Capacitor(name, (p, n), c=c)
        self._add(el)
        return el

    def inductor(self, name: str, p: str, n: str, l: float) -> Inductor:  # noqa: E741
        el = Inductor(name, (p, n), l=l)
        self._add(el)
        return el

    def vsource(self, name: str, p: str, n: str, dc: float = 0.0, ac: complex = 0.0) -> VSource:
        el = VSource(name, (p, n), dc=dc, ac=ac)
        self._add(el)
        return el

    def isource(self, name: str, p: str, n: str, dc: float = 0.0, ac: complex = 0.0) -> ISource:
        el = ISource(name, (p, n), dc=dc, ac=ac)
        self._add(el)
        return el

    def vcvs(self, name: str, p: str, n: str, cp: str, cn: str, gain: float) -> VCVS:
        el = VCVS(name, (p, n, cp, cn), gain=gain)
        self._add(el)
        return el

    def vccs(self, name: str, p: str, n: str, cp: str, cn: str, gm: float) -> VCCS:
        el = VCCS(name, (p, n, cp, cn), gm=gm)
        self._add(el)
        return el

    def behavioral(
        self,
        name: str,
        p: str,
        n: str,
        quantity: str,
        expr: NodeExpr,
        scale: float = 1.0,
        noisy: bool = False,
    ) -> BehavioralBranch:
        if quantity not in ("r", "c", "q"):
            raise ValueError(f"{name}: unknown behavioural quantity {quantity!r}")
        el = BehavioralBranch(
            name, (p, n, *expr.controls), quantity=quantity, expr=expr, scale=scale, noisy=noisy
        )
        self._add(el)
        return el

    def osdi(
        self,
        name: str,
        model: OsdiModel,
        nodes: Sequence[str],
        params: Mapping[str, ParamValue] | None = None,
    ) -> OsdiElement:
        nt = model.device.num_terminals
        if not 1 <= len(nodes) <= nt:
            raise ValueError(f"{name}: {model.device.name} has {nt} terminals, got {len(nodes)}")
        el = OsdiElement(name, tuple(nodes), model=model, params=dict(params or {}))
        self._add(el)
        return el

    def __getitem__(self, name: str) -> Element:
        return self.elements[name.lower()]

    # --- compilation --------------------------------------------------------------------------
    def node_names(self) -> list[str]:
        seen: dict[str, None] = {}
        for el in self.elements.values():
            for n in el.nodes:
                if n != GROUND:
                    seen.setdefault(n, None)
        return list(seen)

    def sim(self) -> SimParams:
        return SimParams({"tnom": self.tnom, **self.sim_params})

    def compile(self) -> System:
        from .system import System

        return System(self)
