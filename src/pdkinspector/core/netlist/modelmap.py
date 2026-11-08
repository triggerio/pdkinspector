# SPDX-License-Identifier: GPL-3.0-or-later
"""Model mapping (FR-PARSE-08, Table 4.2-1): flat netlist -> :class:`~..circuit.circuit.Circuit`.

Each netlist model type/level is bound to an OSDI library compiled from the official Verilog-A;
parameters are renamed to the descriptor's names (case-insensitively, ``m`` becomes ``$mfactor``,
instance-only BSIM4 selectors get the ``instance_`` prefix). Whatever cannot be mapped is reported
with a reason, never dropped silently.
"""

from __future__ import annotations

import contextlib
from dataclasses import dataclass, field, replace
from pathlib import Path

from ..circuit.circuit import Circuit
from ..osdi.instance import OsdiModel, ParamValue
from ..osdi.library import OsdiDevice, OsdiLibrary, ParamInfo, ParamKind, ParamType
from .diagnostics import Diagnostics
from .elaborate import Behavioral, FlatElement, FlatModel, FlatNetlist

# model-card keys that only steer the netlist front-end or binning, never the model
_FRONTEND_KEYS = frozenset({"level", "lmin", "lmax", "wmin", "wmax", "tref"})
_BSIM4_LEVELS = (14.0, 54.0)
#: ngspice BJT levels of HICUM (level 8 is ngspice's built-in HICUM/L2 v2.4.0; level 7 is the
#: HICUM/L0 level of the ngspice ADMS/OSDI convention, not built into the ngspice release)
_HICUM_LEVELS = {8.0: "hicum_l2", 7.0: "hicum_l0"}
#: BJT libraries whose substrate defaults to ground for a three-node instance (SPICE rule)
_SUBSTRATE_DEFAULT = frozenset({"bjt", "hicum_l2", "hicum_l0"})


@dataclass(frozen=True)
class Binding:
    """The OSDI file and device a model maps to, and how its terminals are connected."""

    osdi: str
    n_terminals: int  # terminals of the OSDI device
    set_type: bool = False  # nmos/pmos/npn/pnp -> type=+1/-1
    note: str = ""


def _vbic(n_nodes: int) -> Binding | None:
    return {
        3: Binding("vbic_1p3_3t", 3),
        4: Binding("vbic_1p3_4t", 4),
        5: Binding("vbic_1p3_5t", 5),
    }.get(n_nodes)


def binding_for(el: FlatElement) -> tuple[Binding | None, str]:
    """Binding of a model-based element, or ``(None, reason)``."""
    m = el.model
    if m is None:
        return None, "no model"
    t, level = m.mtype, m.level
    if el.letter == "m" and t in ("nmos", "pmos"):
        if level in _BSIM4_LEVELS:
            return Binding("bsim4v8", 4, set_type=True), ""
        return None, f"MOS level {level:g} is not supported (BSIM4 level 14/54 only)" if (
            level is not None
        ) else "MOS model without level (SPICE level 1 is not supported)"
    if el.letter == "n":
        table = {
            "psp103va": Binding("psp103", 4),
            "pspnqs103va": Binding("psp103_nqs", 4),
            "mosvar": Binding("mosvar", 3),
            "cap_cmomi": Binding("cap_cmomi", 3),
            "cap_cmomf": Binding("cap_cmomf", 2),
            "r3_cmc": Binding("r3_cmc", 4),
        }
        b = table.get(t)
        return (b, "") if b else (None, f"OSDI model type {t!r} has no compiled library")
    if el.letter == "q" and t in ("npn", "pnp"):
        if level == 9.0:
            b = _vbic(len(el.nodes))
            return (b, "") if b else (None, f"VBIC with {len(el.nodes)} nodes")
        if level in _HICUM_LEVELS:
            # c b e [s [tnode]]: an unconnected thermal node stays internal (as in ngspice)
            return Binding(_HICUM_LEVELS[level], 5, set_type=True), ""
        if level in (None, 1.0):
            return Binding("bjt", 4, set_type=True), ""
        return None, f"BJT level {level:g} is not supported"
    if el.letter == "d" and t == "d":
        if level in (None, 1.0, 3.0):
            return Binding("diode", 2), ""
        return None, f"diode level {level:g} is not supported"
    return None, f"{el.letter}-element with model type {t!r} is not supported"


class _Names:
    """Case-insensitive parameter lookup of one OSDI device."""

    def __init__(self, dev: OsdiDevice) -> None:
        self.model: dict[str, ParamInfo] = {}
        self.instance: dict[str, ParamInfo] = {}
        for p in dev.params:
            table = self.model if p.kind is ParamKind.MODEL else self.instance
            for n in p.names:
                table.setdefault(n.lower(), p)


def _convert(info: ParamInfo, value: ParamValue) -> ParamValue:
    if info.type is ParamType.INT:
        return round(float(value)) if not isinstance(value, str) else int(float(value))
    if info.type is ParamType.STR:
        return _fmt_string(value)
    return float(value) if not isinstance(value, str) else value


def _fmt_string(value: ParamValue) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


@dataclass
class BuildResult:
    circuit: Circuit
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    skipped: list[str] = field(default_factory=list)  # names of elements that could not be mapped


class CircuitBuilder:
    """Turn a :class:`FlatNetlist` into a :class:`Circuit` with OSDI devices."""

    def __init__(self, osdi_dir: str | Path, osdi_map: dict[str, str] | None = None) -> None:
        self.osdi_dir = Path(osdi_dir)
        #: use another compiled library for a model, e.g. ``{"psp103": "psp103_nqs"}`` (model
        #: comparison, FR-CMP-02); a library with fewer terminals gets the first nodes only
        self.osdi_map = dict(osdi_map or {})
        self._libs: dict[str, OsdiLibrary] = {}

    def library(self, stem: str) -> OsdiLibrary:
        lib = self._libs.get(stem)
        if lib is None:
            lib = OsdiLibrary.load(self.osdi_dir / f"{stem}.osdi")
            self._libs[stem] = lib
        return lib

    def build(
        self, flat: FlatNetlist, *, temperature: float = 27.0, tnom: float = 27.0, title: str = ""
    ) -> BuildResult:
        ckt = Circuit(title or flat.title, temperature=temperature, tnom=tnom)
        res = BuildResult(ckt)
        models: dict[tuple[int, str], tuple[OsdiModel, _Names, Binding]] = {}
        for el in flat.elements:
            try:
                self._add(ckt, el, models, res, 1.0)  # .option scale is applied by the elaborator
            except (ValueError, KeyError) as exc:
                res.diagnostics.error("build-error", f"{el.name}: {exc}", el.loc)
                res.skipped.append(el.name)
        return res

    # --- elements ---------------------------------------------------------------------------
    def _add(
        self,
        ckt: Circuit,
        el: FlatElement,
        models: dict[tuple[int, str], tuple[OsdiModel, _Names, Binding]],
        res: BuildResult,
        scale: float,
    ) -> None:
        if el.behavioral:
            why = self._behavioral(ckt, el)
            if why:
                res.diagnostics.warning(
                    "behavioral-element", f"{el.name}: behavioural element skipped ({why})", el.loc
                )
                res.skipped.append(el.name)
            return
        name = el.name
        if el.letter in "rcl":
            self._passive(ckt, el, res, scale)
        elif el.letter in "vi":
            dc, ac = _source_values(el)
            if el.letter == "v":
                ckt.vsource(name, el.nodes[0], el.nodes[1], dc, ac)
            else:
                ckt.isource(name, el.nodes[0], el.nodes[1], dc, ac)
        elif el.letter in "eg":
            gain = float(el.extra[0]) if el.extra else 1.0
            if el.letter == "e":
                ckt.vcvs(name, el.nodes[0], el.nodes[1], el.nodes[2], el.nodes[3], gain)
            else:
                ckt.vccs(name, el.nodes[0], el.nodes[1], el.nodes[2], el.nodes[3], gain)
        elif el.letter in "mqdn":
            self._osdi(ckt, el, models, res)
        else:  # pragma: no cover - the elaborator only emits the letters above
            raise ValueError(f"unsupported element {el.letter}")

    @staticmethod
    def _behavioral(ckt: Circuit, el: FlatElement) -> str:
        """Add a behavioural R/C (ngspice: a B source); returns why it cannot be built, or ""."""
        keys = el.behavioral
        allowed = {"r": ("r",), "c": ("c", "q")}.get(el.letter, ())
        if len(keys) != 1 or keys[0] not in allowed:
            return f"expression of node voltages in {', '.join(keys)}"
        value = el.params[keys[0]]
        assert isinstance(value, Behavioral)
        if value.expr is None:
            return value.problem
        ip = el.params

        def num(key: str, default: float) -> float:
            v = ip.get(key)
            return float(v) if isinstance(v, float | int) else default

        # ngspice passes tc1/tc2 (and dtemp) to the B source: they divide a resistance
        # (reciproctc) and multiply a capacitance or charge
        d_t = ckt.temperature + num("dtemp", 0.0) - ckt.tnom
        factor = 1.0 + num("tc1", 0.0) * d_t + num("tc2", 0.0) * d_t * d_t
        m = num("m", 1.0)
        scale = m / factor if el.letter == "r" else m * factor
        noisy = el.letter == "r" and num("noisy", 0.0) != 0.0
        ckt.behavioral(el.name, el.nodes[0], el.nodes[1], keys[0], value.expr, scale, noisy)
        return ""

    def _passive(self, ckt: Circuit, el: FlatElement, res: BuildResult, scale: float) -> None:
        from .passives import capacitor_value, resistor_value

        n1, n2 = el.nodes[:2]
        if el.letter == "r":
            r, tc1, tc2 = resistor_value(el, ckt.tnom, ckt.temperature, res.diagnostics, scale)
            ckt.resistor(el.name, n1, n2, r, tc1=tc1, tc2=tc2)
        elif el.letter == "c":
            ckt.capacitor(el.name, n1, n2, capacitor_value(el, res.diagnostics, scale))
        else:
            ind = el.value if el.value is not None else float(el.params.get("l", 0.0))
            ckt.inductor(el.name, n1, n2, ind)

    def _osdi(
        self,
        ckt: Circuit,
        el: FlatElement,
        models: dict[tuple[int, str], tuple[OsdiModel, _Names, Binding]],
        res: BuildResult,
    ) -> None:
        binding, why = binding_for(el)
        if binding is None or el.model is None:
            res.diagnostics.error("unsupported-model", f"{el.name}: {el.model_name}: {why}", el.loc)
            res.skipped.append(el.name)
            return
        if binding.osdi in self.osdi_map:
            stem = self.osdi_map[binding.osdi]
            binding = replace(
                binding, osdi=stem, n_terminals=self.library(stem).device().num_terminals
            )
        key = (id(el.model), binding.osdi)
        entry = models.get(key)
        if entry is None:
            dev = self.library(binding.osdi).device()
            names = _Names(dev)
            model = dev.new_model()
            self._set_model_params(model, names, el.model, binding, res.diagnostics, el)
            entry = (model, names, binding)
            models[key] = entry
        model, names, binding = entry
        nodes = list(el.nodes)[: binding.n_terminals]
        if el.letter == "q" and binding.osdi in _SUBSTRATE_DEFAULT and len(nodes) == 3:
            nodes.append("0")  # SPICE default: substrate at ground
        params = self._instance_params(el, names, res.diagnostics)
        ckt.osdi(el.name, model, nodes, params)

    def _set_model_params(
        self,
        model: OsdiModel,
        names: _Names,
        fm: FlatModel,
        binding: Binding,
        diags: Diagnostics,
        el: FlatElement,
    ) -> None:
        unmapped: list[str] = []
        if binding.set_type:
            sign = -1 if fm.mtype in ("pmos", "pnp") else 1
            info = names.model.get("type")
            if info is not None:
                model.set_param(info.name, sign)
        for key, value in fm.params.items():
            if key in _FRONTEND_KEYS and key not in names.model:
                continue
            if isinstance(value, Behavioral):
                unmapped.append(key)
                continue
            if key == "type" and binding.set_type:
                continue
            info = names.model.get(key)
            if info is None:
                unmapped.append(key)
                continue
            model.set_param(info.name, _convert(info, value))
        if unmapped:
            diags.warning(
                "unmapped-model-param",
                f"model {fm.name}: {len(unmapped)} parameter(s) not in {binding.osdi}: "
                + ", ".join(sorted(unmapped)[:12]),
                el.loc,
            )

    def _instance_params(
        self, el: FlatElement, names: _Names, diags: Diagnostics
    ) -> dict[str, ParamValue]:
        out: dict[str, ParamValue] = {}
        bad: list[str] = []
        for key, value in el.params.items():
            if isinstance(value, Behavioral):
                bad.append(key)
                continue
            if key == "m":
                out["$mfactor"] = float(value) if not isinstance(value, str) else 1.0
                continue
            info = names.instance.get(key) or names.instance.get(f"instance_{key}")
            if info is None:
                bad.append(key)
                continue
            out[info.name] = _convert(info, value)
        if bad:
            diags.warning(
                "unmapped-instance-param", f"{el.name}: {', '.join(sorted(bad))} not mapped", el.loc
            )
        return out


def _source_values(el: FlatElement) -> tuple[float, complex]:
    toks = [t.lower() for t in el.extra]
    dc, ac = 0.0, 0.0 + 0j
    i = 0
    while i < len(toks):
        t = toks[i]
        if t == "dc" and i + 1 < len(toks):
            dc = float(_num(toks[i + 1]))
            i += 2
        elif t == "ac" and i + 1 < len(toks):
            ac = complex(float(_num(toks[i + 1])))
            i += 2
        else:
            with contextlib.suppress(ValueError):
                dc = float(_num(t))
            i += 1
    return dc, ac


def _num(text: str) -> float:
    from .expr import evaluate_text

    v = evaluate_text(text)
    assert isinstance(v, float)
    return v
