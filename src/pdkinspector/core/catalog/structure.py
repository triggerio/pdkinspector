# SPDX-License-Identifier: GPL-3.0-or-later
"""Static structure of a subcircuit: primitives, classification and terminal roles (FR-CAT-02/03).

No parameter evaluation is needed. The body is walked once, nested subcircuit calls are followed
(ports mapped to the caller's nodes) and *every* branch of ``.if`` blocks is included, so the result
describes what the device can be made of. Classification looks at the primitives (a subcircuit that
wraps a PSP instance is a MOSFET), not at the name; the name is only a fallback.
"""

from __future__ import annotations

import heapq
import re
from dataclasses import dataclass, field

from ..netlist.ir import IfBlock, Instance, ModelCard, Stmt, Subckt
from ..netlist.library import Deck

GROUND = frozenset({"0", "gnd"})
MAX_DEPTH = 12
_BIN = re.compile(r"^(.*)\.(\d+)$")

# class of an OSDI model type used with N-elements in IHP netlists
_OSDI_CLASS = {
    "psp103va": "mos",
    "pspnqs103va": "mos",
    "r3_cmc": "resistor",
    "cap_cmomi": "capacitor",
    "cap_cmomf": "capacitor",
    "mosvar": "capacitor",  # MOS varactor: a voltage-variable capacitor
}
_MODEL_CLASS = {
    "nmos": "mos",
    "pmos": "mos",
    "npn": "bjt",
    "pnp": "bjt",
    "d": "diode",
    "r": "resistor",
    "c": "capacitor",
    **_OSDI_CLASS,
}
# terminal roles of the core device by class, in terminal order
CORE_ROLES: dict[str, tuple[str, ...]] = {
    "mos": ("d", "g", "s", "b"),
    "bjt": ("c", "b", "e", "s", "t"),
    "diode": ("a", "k"),
    "resistor": ("p", "n", "b", "t"),
    "capacitor": ("p", "n", "b"),
}
# a few terminal orders differ for OSDI models
_OSDI_ROLES = {
    "mosvar": ("p", "b", "n"),  # g bi b: the gate is the "plus" plate of the varactor
    "r3_cmc": ("p", "b", "n", "t"),  # n1 nc n2 dt
    "cap_cmomi": ("p", "n", "b"),
    "cap_cmomf": ("p", "n"),
}
CLASS_PRIORITY = ("mos", "bjt", "resistor", "capacitor", "diode")
_NAME_CLASS = (
    ("mos", re.compile(r"(nfet|pfet|nmos|pmos|fet|mos)")),
    ("bjt", re.compile(r"(npn|pnp|hbt|bjt)")),
    ("resistor", re.compile(r"(^|_)(res|rsil|rppd|rhigh|rpoly|r_)|resistor|rsh")),
    ("capacitor", re.compile(r"(cap|mim|mom|varactor|svaricap)")),
    ("diode", re.compile(r"(dio|diode|schottky|esd)")),
)
_NAME_ROLES = {
    "b": "b",
    "bn": "b",
    "bulk": "b",
    "sub": "b",
    "substrate": "b",
    "dt": "t",
    "t": "t",
    "tj": "t",
    "bi": "b",
}


@dataclass(frozen=True)
class Primitive:
    """One leaf device of the (union of all branches of the) structure."""

    path: str
    letter: str
    nodes: tuple[str, ...]
    mtype: str  # model type, "" for plain R/C/L
    level: float | None
    model: str  # model name as written (base name for bins)
    core: bool = False  # chosen as the device's core
    cls: str = ""  # device class of this primitive


@dataclass
class Structure:
    ports: tuple[str, ...]
    primitives: list[Primitive] = field(default_factory=list)
    models: set[str] = field(default_factory=set)  # model names referenced anywhere
    variants: set[str] = field(default_factory=set)  # models used in *different* .if branches
    device_class: str = "other"
    class_source: str = "name"  # "structure" or "name"
    core: Primitive | None = None
    roles: dict[str, str] = field(default_factory=dict)  # port -> role
    roles_source: str = "none"  # "structure", "name", "none"

    def counts(self) -> dict[str, int]:
        """Number of primitives by element letter."""
        out: dict[str, int] = {}
        for p in self.primitives:
            out[p.letter] = out.get(p.letter, 0) + 1
        return out

    def wrapper_counts(self) -> dict[str, int]:
        """Elements around the core by letter: every primitive not of the device's own class
        (alternatives selected by ``.if`` and parallel core devices are not wrapper)."""
        out: dict[str, int] = {}
        for p in self.primitives:
            if p is not self.core and _primitive_class(p)[0] != self.device_class:
                out[p.letter] = out.get(p.letter, 0) + 1
        return dict(sorted(out.items()))


def base_model_name(name: str) -> str:
    m = _BIN.match(name)
    return m.group(1) if m else name


class _Walker:
    def __init__(self, deck: Deck) -> None:
        self.deck = deck
        self.prims: list[Primitive] = []
        self.models: set[str] = set()
        self.branch_models: list[set[str]] = []

    def model_card(self, name: str, local: dict[str, ModelCard]) -> ModelCard | None:
        card = local.get(name) or self.deck.models.get(name)
        if card is not None:
            return card
        bins = self.deck.bins.get(name)
        if bins:
            return bins[0]
        for lname, c in local.items():
            if base_model_name(lname) == name:
                return c
        return None

    def is_model(self, name: str, local: dict[str, ModelCard]) -> bool:
        return self.model_card(name, local) is not None

    def walk(
        self,
        sub: Subckt,
        node_map: dict[str, str],
        path: str,
        depth: int,
        local_subckts: dict[str, Subckt],
    ) -> None:
        local_models: dict[str, ModelCard] = {}
        instances: list[Instance] = []
        nested: dict[str, Subckt] = dict(local_subckts)
        self._collect(sub.body, local_models, instances, nested)
        for inst in instances:
            self._instance(inst, node_map, path, depth, local_models, nested)

    def _collect(
        self,
        body: list[Stmt],
        models: dict[str, ModelCard],
        instances: list[Instance],
        nested: dict[str, Subckt],
    ) -> None:
        branch_sets: list[set[str]] = []
        for st in body:
            if isinstance(st, ModelCard):
                models[st.name] = st
            elif isinstance(st, Subckt):
                nested[st.name] = st
            elif isinstance(st, Instance):
                instances.append(st)
            elif isinstance(st, IfBlock):
                for _, branch in st.branches:
                    before = len(instances)
                    self._collect(branch, models, instances, nested)
                    branch_sets.append(self._model_names(instances[before:], models))
        if len(branch_sets) > 1:
            self.branch_models.extend(branch_sets)

    def _model_names(self, instances: list[Instance], models: dict[str, ModelCard]) -> set[str]:
        out: set[str] = set()
        for inst in instances:
            if inst.letter in "mqdn":
                for tok in reversed(inst.positional):
                    if self.is_model(tok, models):
                        out.add(base_model_name(tok))
                        break
        return out

    def _node(self, name: str, node_map: dict[str, str], path: str) -> str:
        if name in GROUND:
            return "0"
        mapped = node_map.get(name)
        if mapped is not None:
            return mapped
        return f"{path}.{name}" if path else name

    def _instance(
        self,
        inst: Instance,
        node_map: dict[str, str],
        path: str,
        depth: int,
        models: dict[str, ModelCard],
        nested: dict[str, Subckt],
    ) -> None:
        letter = inst.letter
        pos = list(inst.positional)
        sub_path = f"{path}.{inst.name}" if path else inst.name
        if letter == "x":
            if not pos or depth >= MAX_DEPTH:
                return
            callee = nested.get(pos[-1]) or self.deck.subckts.get(pos[-1])
            if callee is None or len(pos) - 1 != len(callee.ports):
                return
            nmap = {
                p: self._node(n, node_map, path)
                for p, n in zip(callee.ports, pos[:-1], strict=True)
            }
            self.walk(callee, nmap, sub_path, depth + 1, nested)
            return
        if letter in "vieg":
            return  # sources do not make up a device
        model_tok = ""
        n_nodes = {"r": 2, "c": 2, "l": 2, "d": 2, "m": 4}.get(letter)
        if letter in "qn":
            idx = next(
                (i for i in range(len(pos) - 1, -1, -1) if self.is_model(pos[i], models)), None
            )
            if idx is None:
                return
            node_toks, model_tok = pos[:idx], pos[idx]
        elif n_nodes is not None and len(pos) >= n_nodes:
            node_toks = pos[:n_nodes]
            rest = pos[n_nodes:]
            if letter in "md" and rest:
                model_tok = rest[0]
            elif letter in "rcl":
                model_tok = next((t for t in rest[:2] if self.is_model(t, models)), "")
        else:
            return
        card = self.model_card(model_tok, models) if model_tok else None
        mtype = card.mtype if card else ""
        level: float | None = None
        if card is not None:
            lv = card.param_dict().get("level")
            if lv is not None:
                try:
                    level = float(lv.strip("{}'\" "))
                except ValueError:
                    level = None
            self.models.add(base_model_name(model_tok))
        nodes = tuple(self._node(n, node_map, path) for n in node_toks)
        self.prims.append(Primitive(sub_path, letter, nodes, mtype, level, model_tok))


def _primitive_class(p: Primitive) -> tuple[str, int]:
    """Device class a primitive points to and its weight as the device's core."""
    if p.letter == "m":
        return "mos", 100
    if p.letter == "q":
        return "bjt", 100
    if p.letter == "n":
        return _OSDI_CLASS.get(p.mtype, "other"), 100
    if p.letter == "d":
        return "diode", 3
    if p.letter == "r":
        return "resistor", 10 if p.mtype else 1
    if p.letter == "c":
        return "capacitor", 10 if p.mtype else 1
    return "other", 0


def analyze(deck: Deck, name: str, force_class: str | None = None) -> Structure:
    """Structure, class and terminal roles of subcircuit ``name`` of ``deck``.

    ``force_class`` (a hint or override) fixes the class; the core is then taken from the
    primitives of that class."""
    sub = deck.subckts[name]
    w = _Walker(deck)
    w.walk(sub, {p: p for p in sub.ports}, "", 0, {})
    st = Structure(sub.ports, w.prims, w.models)
    sets = [s for s in w.branch_models if s]
    if len(sets) > 1:
        st.variants = set().union(*sets)
        # only models that are not used in every branch differ between variants
        common = set.intersection(*sets)
        st.variants -= common
    _classify(st, name, force_class)
    _assign_roles(st)
    return st


def _classify(st: Structure, name: str, force: str | None = None) -> None:
    score: dict[str, int] = {}
    best: dict[str, Primitive] = {}
    for p in st.primitives:
        cls, weight = _primitive_class(p)
        if cls == "other":
            continue
        score[cls] = score.get(cls, 0) + weight
        cur = best.get(cls)
        if cur is None or _primitive_class(cur)[1] < weight:
            best[cls] = p
    if force is not None:
        st.device_class, st.class_source = force, "hint"
        st.core = best.get(force)
        return
    if score:
        top = max(score.values())
        cls = next(c for c in CLASS_PRIORITY if score.get(c) == top)
        if top < 100:
            # only passives / diodes inside: weak evidence, the name may pick among the present
            # classes (a MOM capacitor made of resistive fingers is still a capacitor)
            low = name.lower()
            for ncls, pat in _NAME_CLASS:
                if ncls in score and ncls in ("resistor", "capacitor", "diode") and pat.search(low):
                    cls = ncls
                    break
        st.device_class, st.class_source = cls, "structure"
        st.core = best[cls]
        if cls == "mos" and _is_mos_capacitor(st.core):
            st.device_class = "capacitor"  # drain tied to source: a MOS (gate) capacitor
        return
    low = name.lower()
    for cls, pat in _NAME_CLASS:
        if pat.search(low):
            st.device_class = cls
            return
    st.device_class = "other"


_EDGE_COST = {"r": 1, "l": 1, "d": 2, "c": 4}
#: terminal roles of a MOS core used as a capacitor (d g s b): the gate is the "plus" plate
_MOSCAP_ROLES = ("n", "p", "n", "n")


def _is_mos_capacitor(core: Primitive) -> bool:
    return len(core.nodes) >= 3 and core.nodes[0] == core.nodes[2]


def _assign_roles(st: Structure) -> None:
    """Role of every port: via the cheapest path to a terminal of the core device.

    Resistors and inductors conduct (cost 1), diodes cost 2, capacitors 4 (coupling, not a
    connection). Ports that reach several terminals at the same cost (terminals tied together
    inside the wrapper) take the role their name suggests, else the lowest terminal.
    """
    core = st.core
    if core is None:
        st.roles = {p: _NAME_ROLES.get(p.lower(), "aux") for p in st.ports}
        st.roles_source = "name"
        return
    roles = _OSDI_ROLES.get(core.mtype) if core.letter == "n" else None
    if roles is None and st.device_class == "capacitor" and _primitive_class(core)[0] == "mos":
        roles = _MOSCAP_ROLES
    roles = roles or CORE_ROLES[st.device_class]
    terms = dict(enumerate(core.nodes[: len(roles)]))
    adj: dict[str, list[tuple[str, int]]] = {}
    for p in st.primitives:
        if p is core:
            continue
        ns = [n for n in p.nodes if n not in GROUND]
        cost = _EDGE_COST.get(p.letter, 4)
        for a in ns:
            adj.setdefault(a, []).extend((n, cost) for n in ns if n != a)
    found: dict[str, tuple[int, list[int]]] = {}
    for port in st.ports:
        dist = {port: 0}
        heap = [(0, port)]
        best: tuple[int, list[int]] | None = None
        while heap:
            d, node = heapq.heappop(heap)
            if d > dist.get(node, 1 << 30):
                continue
            if best is not None and d > best[0]:
                break
            hit = [i for i, n in terms.items() if n == node]
            if hit:
                if best is None or d < best[0]:
                    best = (d, hit)
                elif d == best[0]:
                    best = (d, sorted({*best[1], *hit}))
                continue
            for nxt, c in adj.get(node, ()):
                nd = d + c
                if nd < dist.get(nxt, 1 << 30):
                    dist[nxt] = nd
                    heapq.heappush(heap, (nd, nxt))
        if best is not None:
            found[port] = best
    used: set[int] = set()
    out: dict[str, str] = {}
    order = sorted(found, key=lambda p: (found[p][0], min(found[p][1]), st.ports.index(p)))
    for port in order:
        cands = [i for i in found[port][1] if i not in used]
        if not cands:
            continue
        named = _NAME_ROLES.get(port.lower(), port.lower())
        pick = next((i for i in cands if roles[i] == named), cands[0])
        used.add(pick)
        out[port] = roles[pick]
    for port in st.ports:
        if port not in out:
            role = _NAME_ROLES.get(port.lower(), "aux")
            if role in out.values():
                role = "sub" if port.lower() in ("sub", "substrate") else "aux"
            elif (
                role == "aux"
                and st.device_class in ("resistor", "capacitor")
                and "b" not in out.values()
                and port in adj
            ):
                # an extra port of a passive that is tied in through the wrapper (junction
                # diodes, coupling capacitors) is its bulk/substrate connection
                role = "b"
            out[port] = role
    st.roles = {p: out[p] for p in st.ports}
    st.roles_source = "structure"
