# SPDX-License-Identifier: GPL-3.0-or-later
"""Probes: small, named measurements used to prove that an effect matters (FR-EFF-04).

Probes are declared per device class in ``rules/probes.yaml``::

    mos:
      id_sat: {measure: current, role: d, bias: {d: vdd, g: vdd, s: 0, b: 0}}
      cgg:    {measure: capacitance, i: g, j: g, f: 1e6, bias: {...}}

``measure`` is ``current`` (|DC current into a role|), ``conductance`` (Re Y_ij at ``f``),
``capacitance`` (Im Y_ij / ω), ``ymag`` / ``yphase`` (|Y_ij| in S, arg Y_ij in degrees at ``f``)
or ``noise`` (current-noise PSD at ``role`` in A²/Hz, 1/f included). Voltages are magnitudes in
volts or expressions in ``vdd`` and are multiplied by the device polarity; ``temperature`` (°C)
and ``scale_m`` (instance multiplier, to make a small device dissipate more) are optional.
``floor`` is the magnitude below which a value counts as zero.
"""

from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass
from importlib import resources
from typing import Any

import numpy as np
import yaml

from ..analysis.ac import port_admittance
from ..analysis.noise import port_noise_currents
from ..analysis.op import solve_op
from ..netlist.expr import evaluate_text
from ..session import DeviceUnderTest
from ..testbench.framework import nominal_supply, polarity

CHANGE_THRESHOLD = 0.01  # "must react": more than 1 %
SAME_THRESHOLD = 0.001  # "must not react": less than 0.1 %


@dataclass(frozen=True)
class Probe:
    name: str
    measure: str
    bias: dict[str, str]
    role: str = ""
    i: str = ""
    j: str = ""
    f: float = 1e3
    temperature: float | None = None
    scale_m: float | None = None
    floor: float = 0.0
    description: str = ""


_PROBES: dict[str, dict[str, Probe]] | None = None


def load_probes() -> dict[str, dict[str, Probe]]:
    """Probes per device class."""
    global _PROBES
    if _PROBES is None:
        raw = yaml.safe_load(
            (resources.files("pdkinspector.core.effects") / "rules" / "probes.yaml").read_text(
                encoding="utf-8"
            )
        )
        out: dict[str, dict[str, Probe]] = {}
        for cls, table in raw.items():
            out[cls] = {}
            for name, p in table.items():
                out[cls][name] = Probe(
                    name=name,
                    measure=str(p["measure"]),
                    bias={str(k): str(v) for k, v in p["bias"].items()},
                    role=str(p.get("role", "")),
                    i=str(p.get("i", "")),
                    j=str(p.get("j", "")),
                    f=float(p.get("f", 1e3)),
                    temperature=None if p.get("temperature") is None else float(p["temperature"]),
                    scale_m=None if p.get("scale_m") is None else float(p["scale_m"]),
                    floor=float(p.get("floor", 0.0)),
                    description=str(p.get("description", "")),
                )
        _PROBES = out
    return _PROBES


def probes_for(device_class: str) -> dict[str, Probe]:
    return load_probes().get(device_class, {})


def measure(probe: Probe, dut: DeviceUnderTest, vdd: float | None = None) -> float:
    """Value of ``probe`` for ``dut`` (``nan`` if the circuit does not converge)."""
    if vdd is None:
        vdd = nominal_supply(dut.device.name, dut.device.device_class)
    pol = polarity(dut)
    if probe.temperature is not None:
        dut = dataclasses.replace(dut, temperature=probe.temperature)
    bias = {r: pol * _volts(v, vdd) for r, v in probe.bias.items()}
    if probe.scale_m is not None:
        dut = _scaled(dut, probe.scale_m)
    ckt, sources = dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    if probe.measure == "current":
        return abs(-float(op.x[system.branch(sources[probe.role])]))
    if probe.measure in ("conductance", "capacitance", "ymag", "yphase"):
        roles = list(dict.fromkeys([probe.i, probe.j]))
        y = port_admittance(system, op.x, [probe.f], [sources[r] for r in roles])[0]
        y_ij = y[roles.index(probe.i), roles.index(probe.j)]
        if probe.measure == "conductance":
            return float(y_ij.real)
        if probe.measure == "capacitance":
            return float(y_ij.imag / (2 * math.pi * probe.f))
        if probe.measure == "ymag":
            return float(abs(y_ij))
        return float(math.degrees(np.angle(y_ij)))
    if probe.measure == "noise":
        port = sources[probe.role]
        pn = port_noise_currents(system, op.x, [probe.f], [port])
        return float(pn.CY[0, 0, 0].real)
    raise ValueError(f"unknown measure {probe.measure!r}")


def _volts(text: str, vdd: float) -> float:
    v = evaluate_text(text, {"vdd": vdd})
    assert not isinstance(v, str)
    return float(v)


def _scaled(dut: DeviceUnderTest, factor: float) -> DeviceUnderTest:
    """The device with its multiplier ``m`` set to ``factor`` (all elements)."""
    flat = dataclasses.replace(dut.flat, elements=[])
    for el in dut.flat.elements:
        if el.letter in "mqdn":
            el = dataclasses.replace(el, params={**el.params, "m": float(factor)})
        flat.elements.append(el)
    return dataclasses.replace(dut, flat=flat)


def relative_change(a: float, b: float, floor: float = 0.0) -> float:
    """|a - b| / max(|a|, |b|, floor); 0 if both are below ``floor``; ``inf`` for NaN vs number."""
    if math.isnan(a) and math.isnan(b):
        return 0.0
    if math.isnan(a) or math.isnan(b):
        return math.inf
    scale = max(abs(a), abs(b), floor)
    if scale == 0.0:
        return 0.0
    return abs(a - b) / scale


def probe_summary(probe: Probe) -> dict[str, Any]:
    return dataclasses.asdict(probe)
