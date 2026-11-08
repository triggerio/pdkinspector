# SPDX-License-Identifier: GPL-3.0-or-later
"""ngspice semiconductor resistor and capacitor models (``.model name r|c``).

Values follow ngspice-47 (``narrow``/``dw`` and ``short``/``dl`` act twice, ``w - 2*dw``), checked
against ngspice (resistors only; capacitor geometry is unverified until the AC tests) for the sky130
and gf180 devices in VER-PARSE-05 (see ``tests/unit/test_netlist_modelmap.py``).
"""

from __future__ import annotations

from .diagnostics import Diagnostics
from .elaborate import FlatElement


def _f(d: dict[str, object], key: str, default: float) -> float:
    v = d.get(key)
    return float(v) if isinstance(v, float | int) else default


def _first(d: dict[str, object], keys: tuple[str, ...], default: float) -> float:
    for k in keys:
        v = d.get(k)
        if isinstance(v, float | int):
            return float(v)
    return default


def resistor_value(
    el: FlatElement, tnom: float, temperature: float, diags: Diagnostics, scale: float = 1.0
) -> tuple[float, float, float]:
    """Return ``(resistance at tnom incl. m, tc1, tc2)``; the engine applies the temperature
    coefficients itself. ``tce`` (exponential) models are folded into an equivalent resistance."""
    mp: dict[str, object] = dict(el.model.params) if el.model else {}
    ip: dict[str, object] = dict(el.params)
    tc1 = _f(ip, "tc1", _f(mp, "tc1", _f(mp, "tc1r", 0.0)))
    tc2 = _f(ip, "tc2", _f(mp, "tc2", _f(mp, "tc2r", 0.0)))
    tce = _f(ip, "tce", _f(mp, "tce", 0.0))
    # instance resistance: positional value or r=
    r_inst = el.value if el.value is not None else ip.get("r")
    if isinstance(r_inst, float | int):
        r = float(r_inst)
    elif isinstance(mp.get("res"), float | int) and not isinstance(mp.get("rsh"), float | int):
        r = float(mp["res"])  # type: ignore[arg-type]  # model default value (sky130 contacts)
    else:
        rsh = _f(mp, "rsh", 0.0)
        narrow = _first(mp, ("narrow", "dw"), 0.0)
        short = _first(mp, ("short", "dl"), 0.0)
        w = _f(ip, "w", _first(mp, ("defw", "w"), 10e-6)) * (scale if "w" in ip else 1.0)
        length = _f(ip, "l", 0.0) * scale
        den = w - 2.0 * narrow
        if rsh == 0.0 or den == 0.0:
            diags.error("bad-resistor", f"{el.name}: no resistance (rsh, l, w)", el.loc)
            r = 1.0
        else:
            r = rsh * (length - 2.0 * short) / den
    # the temperature difference is relative to the model's tnom (defaults to the global tnom)
    mtnom = _f(mp, "tnom", tnom)
    diff = temperature + _f(ip, "dtemp", 0.0) - mtnom
    # Circuit applies tc1/tc2 relative to its own tnom; re-reference when tnom differs
    if mtnom != tnom:
        d0 = tnom - mtnom
        base = 1.0 + tc1 * d0 + tc2 * d0 * d0
        r = r * base
        tc1, tc2 = (tc1 + 2 * tc2 * d0) / base, tc2 / base
    if tce != 0.0:
        # exponential coefficient: factor = 1.01**(tce*diff); keep exact at the sim temperature
        # by returning an equivalent linear tc1 (tc2 = 0)
        factor = 1.01 ** (tce * diff)
        tc1, tc2 = ((factor - 1.0) / diff if diff != 0 else 0.0), 0.0
    m = _f(ip, "m", 1.0)
    return r / m, tc1, tc2


def capacitor_value(el: FlatElement, diags: Diagnostics, scale: float = 1.0) -> float:
    mp: dict[str, object] = dict(el.model.params) if el.model else {}
    ip: dict[str, object] = dict(el.params)
    c_inst = el.value if el.value is not None else ip.get("c", ip.get("cap"))
    if isinstance(c_inst, float | int):
        c = float(c_inst)
    elif "cap" in mp and isinstance(mp["cap"], float | int):
        c = float(mp["cap"])
    else:
        cj = _first(mp, ("cj", "cox"), 0.0)  # ngspice aliases (measured, DISC-007)
        cjsw = _first(mp, ("cjsw", "capsw"), 0.0)
        narrow = _first(mp, ("narrow", "dw"), 0.0)
        short = _first(mp, ("short", "dl"), 0.0)
        w = _f(ip, "w", _first(mp, ("defw", "w"), 10e-6)) * (scale if "w" in ip else 1.0)
        length = _f(ip, "l", 0.0) * scale
        if cj == 0.0 and cjsw == 0.0:
            diags.error("bad-capacitor", f"{el.name}: no capacitance", el.loc)
            return 1e-15
        le, we = length - 2.0 * short, w - 2.0 * narrow
        c = cj * le * we + 2.0 * cjsw * (le + we)
    m = _f(ip, "m", 1.0)
    return c * m
