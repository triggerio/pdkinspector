# SPDX-License-Identifier: GPL-3.0-or-later
"""A PDK session: entry point + corner, and devices under test built from the catalogue.

``Session`` ties the layers together (scan → catalogue → elaboration → OSDI circuit):

    session = Session(entry, corner="tt", osdi_dir=...)
    dut = session.instantiate("sg13_lv_nmos", {"w": 1e-6, "l": 0.13e-6}, temperature=27.0)
    ckt, sources = dut.circuit({"d": 0.8, "g": 0.6})

The device under test knows which port plays which role (``d g s b``, ``c b e s t``, ``p n b`` ...),
so test benches are written in roles and work unchanged across PDKs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .catalog.catalog import (
    Catalog,
    Device,
    GeometryLimits,
    attach_corners,
    build_catalog,
    load_entry_deck,
)
from .circuit.circuit import Circuit
from .netlist.diagnostics import Diagnostics
from .netlist.elaborate import Elaborator, FlatNetlist, declared_params
from .netlist.expr import try_number
from .netlist.ir import Subckt
from .netlist.library import Deck
from .netlist.modelmap import BuildResult, CircuitBuilder
from .scan.layouts import EntryPoint

_MODEL_LETTER = {"nmos": "m", "pmos": "m", "npn": "q", "pnp": "q", "d": "d", "r": "r", "c": "c"}


class SessionError(RuntimeError):
    """The device cannot be instantiated or built (message is user-readable)."""


@dataclass
class DeviceUnderTest:
    """One instance of a catalogue device with fixed geometry, corner and temperature."""

    device: Device
    flat: FlatNetlist
    builder: CircuitBuilder
    temperature: float
    params: dict[str, float]
    corner: str
    scale: float = 1.0
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    session: Session | None = None

    def __post_init__(self) -> None:
        self._role_ports: dict[str, list[str]] = {}
        for port in self.flat.ports:
            role = self.device.roles.get(port, "aux")
            self._role_ports.setdefault(role, []).append(port)

    @property
    def roles(self) -> list[str]:
        return [r for r in self._role_ports if r != "aux"]

    def port(self, role: str) -> str:
        """The (first) port that plays ``role``; raises ``KeyError`` if there is none."""
        return self._role_ports[role][0]

    def has_role(self, role: str) -> bool:
        return role in self._role_ports

    #: roles left open instead of tied to a source (the thermal node keeps self-heating alive)
    OPEN_ROLES = frozenset({"t"})

    def at(
        self, *, temperature: float | None = None, params: dict[str, float] | None = None
    ) -> DeviceUnderTest:
        """The same device at another temperature and/or with changed instance parameters."""
        if self.session is None:
            raise SessionError("device was not created by a session")
        merged = {**self.params, **(params or {})}
        return self.session.instantiate(
            self.device.name,
            merged,
            temperature=self.temperature if temperature is None else temperature,
        )

    def w_over_l(self) -> float:
        """Drawn ``nf*w/l`` of MOS-like devices (1 if geometry is not given)."""
        w, l_ = self.params.get("w"), self.params.get("l")
        if w is None or l_ is None or l_ == 0:
            return 1.0
        return float(w) / float(l_) * float(self.params.get("nf", 1.0))

    def provenance(self) -> dict[str, object]:
        """SHA-256 of every model file read and of the OSDI libraries used."""
        deck = self.session.deck if self.session is not None else None
        files = [
            {"path": f.path, "sha256": f.sha256} for f in (deck.files if deck is not None else [])
        ]
        osdi = [
            {"file": Path(lib.path).name, "sha256": lib.sha256}
            for lib in self.builder._libs.values()
        ]
        return {
            "model_files": files,
            "osdi_libraries": osdi,
            "scale": self.scale,
            "corner": self.corner,
        }

    def source_plan(self, bias: dict[str, float]) -> list[tuple[str, str, str, float]]:
        """Ideal sources that bias the device: ``(name, role, port, dc voltage)``.

        One source ``v_<role>`` per role at its first port, ``v_<role>_<n>`` for further ports of
        the role (tied to the same voltage); open roles (thermal node) get none unless biased."""
        plan: list[tuple[str, str, str, float]] = []
        for role, ports in self._role_ports.items():
            if role in self.OPEN_ROLES and role not in bias:
                continue
            for n, port in enumerate(ports):
                name = f"v_{role}" if n == 0 else f"v_{role}_{n}"
                plan.append((name, role, port, float(bias.get(role, 0.0))))
        return plan

    def circuit(
        self, bias: dict[str, float], *, ac: dict[str, complex] | None = None
    ) -> tuple[Circuit, dict[str, str]]:
        """Build the circuit with ideal voltage sources ``v_<role>`` at every port.

        ``bias`` maps roles to DC voltages (missing roles: 0 V); ``ac`` maps roles to AC phasors.
        Extra ports of the same role and unclassified ports are tied to the role's voltage / 0 V.
        Returns the circuit and ``{role: source name}`` (one source per role, the first port;
        further ports of the role get their own tied sources ``v_<role>_<n>``).
        """
        res: BuildResult = self.builder.build(
            self.flat, temperature=self.temperature, title=f"{self.device.name}"
        )
        if res.skipped:
            why = [
                d.message
                for d in res.diagnostics
                if d.severity.value != "info" and d.message.split(":")[0] in res.skipped
            ]
            raise SessionError(
                f"{self.device.name}: cannot simulate {', '.join(res.skipped)}"
                + (f" ({'; '.join(why[:3])})" if why else "")
            )
        errors = [d.message for d in res.diagnostics if d.severity.value == "error"]
        if errors:  # e.g. a resistor without rsh/l/w: the builder's placeholder value is no result
            raise SessionError(f"{self.device.name}: {'; '.join(errors[:3])}")
        ckt = res.circuit
        ac = ac or {}
        sources: dict[str, str] = {}
        for name, role, port, dc in self.source_plan(bias):
            ckt.vsource(name, port, "0", dc, ac.get(role, 0.0) if name == f"v_{role}" else 0.0)
            if name == f"v_{role}":
                sources[role] = name
        return ckt, sources


class Session:
    """Entry point + corner of a PDK with a cache for the loaded deck and the OSDI libraries."""

    def __init__(
        self,
        entry: EntryPoint,
        corner: str | None = None,
        *,
        osdi_dir: str | Path,
        parse_cache: dict | None = None,
    ) -> None:
        self.entry = entry
        self.corner = corner or entry.nominal or (entry.sections[0] if entry.sections else "")
        self.builder = CircuitBuilder(osdi_dir)
        self._parse_cache = parse_cache if parse_cache is not None else {}
        self._deck: Deck | None = None
        self._catalog: Catalog | None = None

    @property
    def deck(self) -> Deck:
        if self._deck is None:
            self._deck, _ = load_entry_deck(self.entry, self.corner, cache=self._parse_cache)
        return self._deck

    @property
    def catalog(self) -> Catalog:
        if self._catalog is None:
            self._catalog = build_catalog(self.entry, self.corner, cache=self._parse_cache)
        return self._catalog

    def with_corner(self, corner: str) -> Session:
        s = Session(
            self.entry, corner, osdi_dir=self.builder.osdi_dir, parse_cache=self._parse_cache
        )
        s.builder = self.builder  # share the loaded OSDI libraries
        return s

    def corners_of(self, name: str) -> list[str]:
        cat = self.catalog
        attach_corners(cat, cache=self._parse_cache)
        return cat.devices[name].corners

    # --- instantiation -------------------------------------------------------------------
    def instantiate(
        self,
        name: str,
        params: dict[str, float] | None = None,
        *,
        temperature: float = 27.0,
    ) -> DeviceUnderTest:
        dev = self.catalog.devices.get(name)
        if dev is None:
            raise SessionError(f"device {name!r} is not in the catalogue of {self.entry.path.name}")
        params = {k.lower(): v for k, v in (params or {}).items()}
        el = Elaborator(self.deck, temperature=temperature)
        if dev.kind == "subckt":
            sub = self.deck.subckts.get(name.lower())
            declared = declared_params(sub) if sub is not None else set()
            unknown = sorted(k for k in params if k not in declared and k != "m")
            if sub is not None and unknown:
                # ngspice would silently ignore them (DISC-017): say so instead
                raise SessionError(
                    f"{name} has no parameter {', '.join(unknown)} (ngspice ignores it); "
                    f"parameters: {', '.join(sorted(declared)) or 'none'}"
                )
            if sub is not None:
                _check_placeholders(name, sub, params)
            flat = el.elaborate_subckt(name, params)
        else:
            mtype = self.deck.models[next(iter(dev.models))].mtype if dev.models else ""
            letter = _MODEL_LETTER.get(mtype)
            if letter is None:
                raise SessionError(f"{name}: model type {mtype!r} cannot be instantiated")
            flat = el.elaborate_instance(letter, name, tuple(dev.ports), params)
        errors = [d for d in el.diags if d.severity.value == "error"]
        if errors or not flat.elements:
            msg = "; ".join(str(d) for d in errors[:3]) or "empty device"
            raise SessionError(f"{name}: {msg}")
        return DeviceUnderTest(
            dev, flat, self.builder, temperature, params, self.corner, el.scale, el.diags, self
        )

    # --- geometry --------------------------------------------------------------------------
    def geometry_presets(self, name: str) -> dict[str, dict[str, float]]:
        """``minimum``, ``typical`` and ``large`` instance parameters of ``name`` (instance units).

        Only the length and width are chosen: ``l``/``w``, or the parameters whose default is
        ``l``/``w`` (gf180 ``c_length=l``), inside the geometry limits when the catalogue knows
        them (limits are in metres, instance values in units of ``.option scale``). Placeholder
        defaults (sky130 ``l = -1``) are not used; without any information the minimum is 1 um.
        """
        dev = self.catalog.devices[name]
        scale = self.catalog.scale or 1.0
        out: dict[str, dict[str, float]] = {}
        g = dev.geometry or GeometryLimits()
        l_name, w_name = geometry_names(dev)
        d_l = _positive(_default(dev, l_name)) if l_name else None
        d_w = _positive(_default(dev, w_name)) if w_name else None

        def clamp(v: float, lo: float | None, hi: float | None) -> float:
            if lo is not None:
                v = max(v, lo / scale)
            if hi is not None:
                v = min(v, hi / scale)
            return v

        l_lo = (g.l_min / scale) if g.l_min else d_l
        w_lo = (g.w_min / scale) if g.w_min else d_w
        if l_lo is None and w_lo is None and (l_name or w_name):
            l_lo = w_lo = 1e-6 / scale
        l_lo = l_lo or w_lo  # a placeholder length next to a real width: start square
        for label, lm, wm in (
            ("minimum", 1.0, 1.0),
            ("typical", 2.0, 10.0),
            ("large", 10.0, 100.0),
        ):
            p: dict[str, float] = {}
            if l_name and l_lo:
                p[l_name] = clamp(l_lo * lm, g.l_min, g.l_max)
            if w_name and (w_lo or l_lo):
                base = w_lo if w_lo else (l_lo or 0.0) * 4
                p[w_name] = clamp(
                    base * (1.0 if label == "minimum" else wm / 2.0), g.w_min, g.w_max
                )
            out[label] = p
        return out


def geometry_names(dev: Device) -> tuple[str | None, str | None]:
    """The instance parameters that set the length and the width of ``dev``: ``l``/``w``, or
    the interface parameters whose default is ``l``/``w`` (gf180 ``c_length=l``)."""

    def param_for(key: str) -> str | None:
        if key in dev.params:
            return key
        return next(
            (p for p, d in dev.params.items() if d.text.strip().lower() == key and d.interface),
            None,
        )

    return param_for("l"), param_for("w")


def geometry_value(dut: DeviceUnderTest, name: str | None) -> float | None:
    """The value of instance parameter ``name`` of ``dut`` (entered or default), if positive."""
    if name is None:
        return None
    v = dut.params.get(name)
    if v is None:
        v = _default(dut.device, name)
    return _positive(v)


def _positive(v: float | None) -> float | None:
    return v if v is not None and v > 0 else None


def _check_placeholders(name: str, sub: Subckt, params: dict[str, float]) -> None:
    """Geometry defaults that are placeholders (sky130 ``.param l = -1``) must be set."""
    from .netlist.ir import ParamDef

    texts = dict(sub.defaults)
    texts.update({st.name: st.expr for st in sub.body if isinstance(st, ParamDef)})
    for key in ("l", "w"):
        value = try_number(texts[key]) if key in texts else None
        if value is not None and value <= 0 and key not in params:
            raise SessionError(
                f"{name}: the library sets {key} = {value:g} as a placeholder; enter {key}"
            )


def _default(dev: Device, name: str) -> float | None:
    p = dev.params.get(name)
    return p.value if p is not None and isinstance(p.value, float) else None
