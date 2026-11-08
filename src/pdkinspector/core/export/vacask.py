# SPDX-License-Identifier: GPL-3.0-or-later
"""Write a :class:`~pdkinspector.core.circuit.circuit.Circuit` as a VACASK netlist.

Used to generate reference simulations from the same circuit description that pdkInspector
solves (VERIFICATION §5) and, later, for the reference-netlist export (FR-EXP-05).

VACASK lowercases identifiers, so all names are written in lower case. Resistors, capacitors and
inductors use VACASK's bundled ``resistor.osdi``/``capacitor.osdi``/``inductor.osdi``; resistor
temperature coefficients are not supported there and are rejected.
"""

from __future__ import annotations

import cmath
import math
from collections.abc import Callable, Sequence
from pathlib import Path

from ..circuit.circuit import (
    VCCS,
    VCVS,
    Capacitor,
    Circuit,
    Inductor,
    ISource,
    OsdiElement,
    Resistor,
    VSource,
)
from ..osdi.instance import OsdiModel, ParamValue


def fmt(v: ParamValue | bool) -> str:
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, str):
        return f'"{v}"'
    if isinstance(v, int):
        return str(v)
    return repr(float(v))


def _node(n: str) -> str:
    return "0" if n == "0" else n.lower()


def to_vacask(
    circuit: Circuit,
    osdi_file: Callable[[OsdiModel], str],
    control: Sequence[str],
    options: dict[str, ParamValue] | None = None,
    sines: dict[str, list[tuple[float, float]]] | None = None,
) -> str:
    """Netlist text. ``osdi_file(model)`` returns the path written into ``load``.

    ``sines`` turns voltage sources into sine sources for harmonic balance: ``{name: [(ampl,
    freq), ...]}``; several tones become a series chain of sources (the DC value stays with the
    first). The sine is ``ampl * sin(2 pi f t)``, i.e. the cosine phasor ``-j * ampl``.
    """
    lines = [circuit.title or "pdkinspector circuit", "ground 0"]
    builtins = set()
    for el in circuit.elements.values():
        if isinstance(el, Resistor):
            builtins.add("resistor")
        elif isinstance(el, Capacitor):
            builtins.add("capacitor")
        elif isinstance(el, Inductor):
            builtins.add("inductor")
    for b in sorted(builtins):
        lines.append(f'load "{b}.osdi"')
    models: dict[int, str] = {}
    loaded: set[str] = set()
    for el in circuit.elements.values():
        if isinstance(el, OsdiElement) and el.model is not None and id(el.model) not in models:
            path = osdi_file(el.model)
            if path not in loaded:
                lines.append(f'load "{path}"')
                loaded.add(path)
            mname = f"m{len(models)}"
            models[id(el.model)] = mname
            params = " ".join(f"{k.lower()}={fmt(v)}" for k, v in el.model.params.items())
            lines.append(f"model {mname} {el.model.device.name.lower()} {params}".rstrip())
    for b in sorted(builtins):
        lines.append(f"model {b} {b}")
    lines += [
        "model vsource vsource",
        "model isource isource",
        "model vcvs vcvs",
        "model vccs vccs",
    ]
    for el in circuit.elements.values():
        name = el.name.lower()
        nodes = " ".join(_node(n) for n in el.nodes)
        if isinstance(el, Resistor):
            if el.tc1 or el.tc2:
                raise ValueError(f"{el.name}: temperature coefficients not supported in VACASK")
            lines.append(f"{name} ({nodes}) resistor r={fmt(el.r)}")
        elif isinstance(el, Capacitor):
            lines.append(f"{name} ({nodes}) capacitor c={fmt(el.c)}")
        elif isinstance(el, Inductor):
            lines.append(f"{name} ({nodes}) inductor l={fmt(el.l)}")
        elif isinstance(el, VSource) and sines and el.name.lower() in {s.lower() for s in sines}:
            tones = next(v for k, v in sines.items() if k.lower() == el.name.lower())
            mids = [f"{name}_m{i}" for i in range(len(tones) - 1)]
            chain = [el.nodes[0], *mids, el.nodes[1]]
            for i, (ampl, freq) in enumerate(tones):
                dc = el.dc if i == 0 else 0.0
                nm = name if i == 0 else f"{name}_t{i}"
                pair = f"{_node(chain[i])} {_node(chain[i + 1])}"
                lines.append(
                    f'{nm} ({pair}) vsource dc={fmt(dc)} type="sine" sinedc={fmt(dc)} '
                    f"ampl={fmt(ampl)} freq={fmt(freq)}"
                )
        elif isinstance(el, (VSource, ISource)):
            kind = "vsource" if isinstance(el, VSource) else "isource"
            mag, ph = abs(el.ac), math.degrees(cmath.phase(el.ac)) if el.ac else 0.0
            lines.append(f"{name} ({nodes}) {kind} dc={fmt(el.dc)} mag={fmt(mag)} phase={fmt(ph)}")
        elif isinstance(el, VCVS):
            lines.append(f"{name} ({nodes}) vcvs gain={fmt(el.gain)}")
        elif isinstance(el, VCCS):
            lines.append(f"{name} ({nodes}) vccs gain={fmt(el.gm)}")
        elif isinstance(el, OsdiElement):
            assert el.model is not None
            params = " ".join(f"{k.lower()}={fmt(v)}" for k, v in el.params.items())
            lines.append(f"{name} ({nodes}) {models[id(el.model)]} {params}".rstrip())
        else:
            raise ValueError(f"{el.name}: {el.kind} elements cannot be written for VACASK")
    opts = {"temp": circuit.temperature, "tnom": circuit.tnom, **(options or {})}
    lines.append("control")
    lines.append("  options " + " ".join(f"{k}={fmt(v)}" for k, v in opts.items()))
    lines += [f"  {c}" for c in control]
    lines.append("endc")
    return "\n".join(lines) + "\n"


def relative_osdi(model: OsdiModel, workdir: Path, repo: Path, target: str = "linux_x64") -> str:
    """Path of the reference-side library of ``model`` relative to ``workdir``."""
    lib = repo / "models" / "osdi" / target / model.device.library.path.name
    return Path(*[".."] * len(workdir.relative_to(repo).parts), lib.relative_to(repo)).as_posix()
