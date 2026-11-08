# SPDX-License-Identifier: GPL-3.0-or-later
"""Device catalogue of a PDK entry point (FR-CAT-01…05).

``build_catalog(entry, corner)`` loads the corner, lists every device (top-level subcircuits and
stand-alone model cards; helpers hidden but kept with ``helper=True``), classifies it from its
primitives, assigns terminal roles, and records the instance parameters with defaults, geometry
limits (from model bins or ``lmin/wmin`` parameters), the models inside, the wrapper structure and
the alternative models selected by ``.if`` branches. ``corner_index`` finds the corners in which
each device exists; user overrides come from a sidecar file (:mod:`.overrides`).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..netlist.diagnostics import Diagnostics
from ..netlist.elaborate import Elaborator
from ..netlist.ir import ModelCard
from ..netlist.library import Deck, DeckLoader
from ..scan.layouts import EntryPoint
from .structure import CORE_ROLES, analyze, base_model_name

_MODEL_DEVICE_CLASS = {
    "nmos": "mos",
    "pmos": "mos",
    "npn": "bjt",
    "pnp": "bjt",
    "d": "diode",
    "r": "resistor",
    "c": "capacitor",
}
_MODEL_INSTANCE_PARAMS = {
    "mos": ("l", "w", "nf", "m", "ad", "as", "pd", "ps"),
    "bjt": ("area", "m"),
    "diode": ("area", "pj", "m"),
    "resistor": ("l", "w", "m"),
    "capacitor": ("l", "w", "m"),
}


@dataclass
class ParamDefault:
    text: str
    value: float | str | None  # evaluated default, None if it needs a value from the caller
    interface: bool  # declared in the .subckt header (the others are body .param statements)


@dataclass
class GeometryLimits:
    """Allowed drawn geometry in metres (bins or ``lmin/wmin`` parameters)."""

    l_min: float | None = None
    l_max: float | None = None
    w_min: float | None = None
    w_max: float | None = None
    source: str = ""  # "bins", "model" or "params"


@dataclass
class Device:
    name: str
    kind: str  # "subckt" or "model"
    device_class: str  # mos, bjt, resistor, capacitor, diode, other
    class_source: str  # "structure", "name", "model", "override"
    ports: tuple[str, ...]
    roles: dict[str, str]  # port -> terminal role
    roles_source: str  # "structure", "name", "model", "override", "none"
    params: dict[str, ParamDefault] = field(default_factory=dict)
    geometry: GeometryLimits | None = None
    models: list[str] = field(default_factory=list)  # model cards inside (bins collapsed)
    model_types: list[str] = field(default_factory=list)  # e.g. psp103va, nmos/54
    variants: list[str] = field(default_factory=list)  # models selected by .if branches
    wrapper: dict[str, int] = field(default_factory=dict)  # element letters besides the core
    helper: bool = False
    hidden: bool = False  # hidden by an override
    file: str = ""
    line: int = 0
    corners: list[str] = field(default_factory=list)


@dataclass
class Catalog:
    entry: EntryPoint
    corner: str
    devices: dict[str, Device] = field(default_factory=dict)
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    scale: float = 1.0
    files: list[str] = field(default_factory=list)

    def listed(self, *, show_helpers: bool = False) -> list[Device]:
        """Devices a user can instantiate (FR-CAT-01); helpers on request."""
        return [d for d in self.devices.values() if not d.hidden and (show_helpers or not d.helper)]

    def by_class(self, cls: str) -> list[Device]:
        return [d for d in self.listed() if d.device_class == cls]

    def groups(self) -> dict[str, list[str]]:
        """Devices with alternative models (FR-CAT-05): name -> names of its sister devices
        sharing a model with it. Variants selected by ``.if`` inside one device are in
        ``Device.variants``."""
        by_model: dict[str, list[str]] = {}
        for d in self.listed():
            for m in d.variants:
                by_model.setdefault(m, []).append(d.name)
        return {m: names for m, names in by_model.items() if len(names) > 0}


def load_entry_deck(
    entry: EntryPoint,
    corner: str,
    *,
    cache: dict | None = None,
) -> tuple[Deck, DeckLoader]:
    """Load ``corner`` of ``entry`` with its preamble, nominal switches and dependencies."""
    loader = DeckLoader(cache=cache)
    deck = loader.load(entry.path, corner, preamble=entry.preamble, defines=entry.defines or None)
    for dep_file, dep_section in entry.depends.get(corner, []):
        loader.add_section(dep_file, dep_section)
    for addon in entry.addons_for(corner):
        loader.add_section(entry.path, addon)
    return deck, loader


def build_catalog(
    entry: EntryPoint,
    corner: str | None = None,
    *,
    cache: dict | None = None,
    temperature: float = 27.0,
) -> Catalog:
    corner = corner or entry.nominal or (entry.sections[0] if entry.sections else "")
    deck, _ = load_entry_deck(entry, corner, cache=cache)
    el = Elaborator(deck, temperature=temperature)
    cat = Catalog(entry, corner, diagnostics=deck.diagnostics, scale=el.scale)
    cat.files = [f.path for f in deck.files]
    top = set(deck.toplevel_subckts())
    used_models: set[str] = set()
    for name, sub in deck.subckts.items():
        st = analyze(deck, name, entry.class_overrides.get(name))
        used_models |= {base_model_name(m) for m in st.models}
        dev = Device(
            name=name,
            kind="subckt",
            device_class=st.device_class,
            class_source=st.class_source,
            ports=sub.ports,
            roles=dict(st.roles),
            roles_source=st.roles_source,
            helper=name not in top,
            file=sub.loc.file,
            line=sub.loc.line,
            models=sorted(st.models),
            variants=sorted(st.variants),
        )
        dev.model_types = sorted(
            {f"{p.mtype}/{p.level:g}" if p.level else p.mtype for p in st.primitives if p.mtype}
        )
        dev.wrapper = st.wrapper_counts()
        for pname, (text, value, iface) in el.default_params(name).items():
            dev.params[pname] = ParamDefault(text, value, iface)
        dev.geometry = _geometry(deck, el, name, dev)
        cat.devices[name] = dev
    _add_standalone_models(cat, deck, el, used_models)
    return cat


def _num(el: Elaborator, text: str) -> float | None:
    try:
        v = el.eval_value(el.global_scope, text)
    except Exception:
        return None
    return v if isinstance(v, float) else None


def _bin_range(
    el: Elaborator, cards: list[ModelCard]
) -> tuple[float | None, float | None, float | None, float | None]:
    lo = {"lmin": [], "lmax": [], "wmin": [], "wmax": []}  # type: dict[str, list[float]]
    for c in cards:
        raw = c.param_dict()
        for k in lo:
            if k in raw:
                v = _num(el, raw[k])
                if v is not None:
                    lo[k].append(v)
    return (
        min(lo["lmin"]) if lo["lmin"] else None,
        max(lo["lmax"]) if lo["lmax"] else None,
        min(lo["wmin"]) if lo["wmin"] else None,
        max(lo["wmax"]) if lo["wmax"] else None,
    )


def _geometry(deck: Deck, el: Elaborator, name: str, dev: Device) -> GeometryLimits | None:
    from ..netlist.ir import IfBlock, Stmt

    sub = deck.subckts[name]
    cards: list[ModelCard] = []

    def collect(body: list[Stmt]) -> None:
        for st in body:
            if isinstance(st, ModelCard):
                cards.append(st)
            elif isinstance(st, IfBlock):
                for _, b in st.branches:
                    collect(b)

    collect(sub.body)
    for m in dev.models:  # global models used by the device
        cards.extend(deck.bins.get(m) or ([deck.models[m]] if m in deck.models else []))
    cards = [c for c in cards if {"lmin", "wmin"} & set(c.param_dict())]
    if cards:
        lmin, lmax, wmin, wmax = _bin_range(el, cards)
        if any(v is not None for v in (lmin, lmax, wmin, wmax)):
            return GeometryLimits(lmin, lmax, wmin, wmax, "bins" if len(cards) > 1 else "model")
    # explicit limits as subcircuit parameters (IHP: wmin=0.15e-6)
    vals = {
        k: (dev.params[k].value if k in dev.params else None)
        for k in ("lmin", "lmax", "wmin", "wmax")
    }
    nums = {k: v for k, v in vals.items() if isinstance(v, float)}
    if nums:
        return GeometryLimits(
            nums.get("lmin"), nums.get("lmax"), nums.get("wmin"), nums.get("wmax"), "params"
        )
    return None


#: an ngspice R, C or D element has two nodes (the class roles list bulk/thermal terminals too)
_MODEL_PORTS = {"r": ("p", "n"), "c": ("p", "n"), "d": ("a", "k")}


def _add_standalone_models(cat: Catalog, deck: Deck, el: Elaborator, used: set[str]) -> None:
    """Model cards that no subcircuit uses are devices of their own (FR-CAT-01)."""
    seen: set[str] = set()
    for name, card in deck.models.items():
        base = base_model_name(name)
        if base in used or name in used or base in seen or card.mtype not in _MODEL_DEVICE_CLASS:
            continue
        seen.add(base)
        cls = _MODEL_DEVICE_CLASS[card.mtype]
        cards = deck.bins.get(base) or [card]
        roles = _MODEL_PORTS.get(card.mtype, CORE_ROLES[cls])
        dev = Device(
            name=base,
            kind="model",
            device_class=cls,
            class_source="model",
            ports=roles,
            roles={r: r for r in roles},
            roles_source="model",
            models=[base],
            model_types=[card.mtype],
            file=card.loc.file,
            line=card.loc.line,
        )
        for p in _MODEL_INSTANCE_PARAMS[cls]:
            dev.params[p] = ParamDefault("", None, True)
        lmin, lmax, wmin, wmax = _bin_range(el, cards)
        if any(v is not None for v in (lmin, lmax, wmin, wmax)):
            dev.geometry = GeometryLimits(
                lmin, lmax, wmin, wmax, "bins" if len(cards) > 1 else "model"
            )
        cat.devices[base] = dev


def corner_index(entry: EntryPoint, *, cache: dict | None = None) -> dict[str, list[str]]:
    """Device name -> corners (of ``entry.corners``) whose deck defines it (FR-CAT-04)."""
    index: dict[str, list[str]] = {}
    shared = cache if cache is not None else {}
    for corner in entry.corners or entry.sections:
        deck, _ = load_entry_deck(entry, corner, cache=shared)
        names = set(deck.subckts) | {base_model_name(m) for m in deck.models}
        for n in names:
            index.setdefault(n, []).append(corner)
    return index


def attach_corners(cat: Catalog, *, cache: dict | None = None) -> None:
    index = corner_index(cat.entry, cache=cache)
    for name, dev in cat.devices.items():
        dev.corners = index.get(name, [])


def evaluate_default(dev: Device, name: str) -> float | None:
    """Numeric default of instance parameter ``name`` (``None`` if required or not numeric)."""
    p = dev.params.get(name)
    return p.value if p is not None and isinstance(p.value, float) else None
