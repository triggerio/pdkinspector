# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a flat elaborated netlist as plain ngspice text (``pdkinspector elaborate --emit``).

Every parameter is a number, every bin is already selected and every model card is private to the
element that uses it (named ``<path>_<model>``), so the output depends on nothing but ngspice
itself. Re-simulating it against the hierarchical original in ngspice is the round-trip check
VER-PARSE-03: any difference is an error of the front-end.
"""

from __future__ import annotations

import re

from ..netlist.elaborate import Behavioral, FlatElement, FlatModel, FlatNetlist

_BAD = re.compile(r"[^A-Za-z0-9_]")


def _num(v: float | str) -> str:
    if isinstance(v, Behavioral):
        return f"'{v.expr.to_text() if v.expr is not None else v}'"
    if isinstance(v, str):
        return v
    return repr(float(v))


def element_name(el: FlatElement) -> str:
    """ngspice needs the element letter first: ``x1.m0`` becomes ``m.x1.m0``."""
    return el.name if el.name[:1] == el.letter and "." not in el.name else f"{el.letter}.{el.name}"


def model_name(model: FlatModel) -> str:
    base = model.name
    if model.scope_path:
        base = f"{model.scope_path}_{base}"
    return _BAD.sub("_", base)


def emit(
    flat: FlatNetlist, *, title: str = "flat netlist", temperature: float | None = None
) -> str:
    """Return ngspice netlist text for ``flat`` (elements and model cards only)."""
    lines = [title]
    models: dict[str, FlatModel] = {}
    body: list[str] = []
    for el in flat.elements:
        if any(el.params[k].expr is None for k in el.behavioral):  # type: ignore[union-attr]
            body.append(f"* skipped behavioural element {el.name}: {', '.join(el.behavioral)}")
            continue
        items = dict(el.params)
        if el.letter == "c" and el.behavioral == ["c"] and "m" in items:
            # ngspice-47 mistranslates m on a behavioural capacitor (DISC-016): fold it in
            m = items.pop("m")
            key = el.behavioral[0]
            expr = items[key]
            if isinstance(m, float) and m != 1.0 and isinstance(expr, Behavioral) and expr.expr:
                text = f"{m!r}*{expr.expr.to_text()}"
                items[key] = f"'{text}'"
        params = " ".join(f"{k}={_num(v)}" for k, v in items.items())
        nodes = " ".join(el.nodes)
        mname = ""
        if el.model is not None:
            mname = model_name(el.model)
            models.setdefault(mname, el.model)
        name = element_name(el)
        if el.letter in "rcl":
            val = _num(el.value) if el.value is not None else ""
            body.append(" ".join(p for p in (name, nodes, val, mname, params) if p))
        else:
            extra = " ".join(el.extra)
            body.append(" ".join(p for p in (name, nodes, mname, extra, params) if p))
    lines.extend(body)
    for mname, model in models.items():
        mparams = " ".join(f"{k}={_num(v)}" for k, v in model.params.items())
        lines.append(f".model {mname} {model.mtype} {mparams}")
    if temperature is not None:
        lines.append(f".temp {temperature!r}")
    return "\n".join(lines) + "\n"
