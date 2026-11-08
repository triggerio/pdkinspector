# SPDX-License-Identifier: GPL-3.0-or-later
"""Test-bench framework: YAML specifications, Python hooks, settings, shared sweep helpers.

A *bench* is declared in ``definitions/<class>.yaml`` (id, title, description, default settings)
and implemented by a subclass of :class:`TestBench` registered under the same id. Default settings
may be numbers, expressions in ``vdd`` (``"0.5*vdd"``), lists of those, or sweep dictionaries
``{start, stop, points}`` (``log: true`` for logarithmic spacing).

Voltages in settings are *magnitudes referred to the source/emitter terminal*; the bench applies
the device polarity (PMOS/PNP are driven with negative voltages) and reports magnitudes, so the
same settings work for both polarities.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, ClassVar

import numpy as np
import numpy.typing as npt
import yaml

from ..analysis.ac import port_admittance
from ..analysis.op import dc_sweep, solve_op
from ..circuit.system import System
from ..netlist.expr import ExprError, evaluate_text
from ..results import BenchResult, make_provenance
from ..scan.scanner import CancelToken
from ..session import DeviceUnderTest

FloatArray = npt.NDArray[np.float64]
ComplexArray = npt.NDArray[np.complex128]
ProgressFn = Callable[[float, str], None]

REGISTRY: dict[str, type[TestBench]] = {}


class Cancelled(RuntimeError):
    """The user cancelled a running bench."""


# --- supply voltage guess ----------------------------------------------------------------------
_SUPPLY = (
    (re.compile(r"01v8"), 1.8),
    (re.compile(r"03v3"), 3.3),
    (re.compile(r"05v0|05v5|5v0"), 5.0),
    (re.compile(r"06v0"), 6.0),
    (re.compile(r"10v0"), 10.0),
    (re.compile(r"11v0"), 11.0),
    (re.compile(r"16v0"), 16.0),
    (re.compile(r"20v0"), 20.0),
    (re.compile(r"npn13g2|hbt"), 1.5),
    (re.compile(r"sg13_hv|_hv"), 3.3),
    (re.compile(r"sg13_lv|_lv"), 1.2),
)


def nominal_supply(name: str, device_class: str) -> float:
    """Best guess of the nominal supply of a device from its name (override with ``vdd``)."""
    low = name.lower()
    for pat, v in _SUPPLY:
        if pat.search(low):
            return v
    return 1.0 if device_class != "mos" else 1.8


# --- specs -------------------------------------------------------------------------------------
@dataclass(frozen=True)
class BenchSpec:
    id: str
    title: str
    device_class: str
    description: str
    settings: dict[str, Any]
    category: str = "dc"  # dc, ac, rf, noise, linearity


def load_specs() -> dict[str, BenchSpec]:
    specs: dict[str, BenchSpec] = {}
    root = resources.files("pdkinspector.core.testbench") / "definitions"
    for item in sorted(root.iterdir(), key=lambda p: p.name):
        if not item.name.endswith(".yaml"):
            continue
        for raw in yaml.safe_load_all(item.read_text(encoding="utf-8")):
            for b in raw["benches"]:
                specs[b["id"]] = BenchSpec(
                    id=b["id"],
                    title=b["title"],
                    device_class=raw["class"],
                    description=b.get("description", "").strip(),
                    settings=dict(b.get("settings", {})),
                    category=b.get("category", "dc"),
                )
    return specs


_SPECS: dict[str, BenchSpec] | None = None


def spec_of(bench_id: str) -> BenchSpec:
    global _SPECS
    if _SPECS is None:
        _SPECS = load_specs()
    return _SPECS[bench_id]


def get_bench(bench_id: str) -> TestBench:
    return REGISTRY[bench_id]()


def benches_for(device_class: str) -> list[TestBench]:
    """Benches of a device class in declaration order."""
    global _SPECS
    if _SPECS is None:
        _SPECS = load_specs()
    return [
        REGISTRY[i]() for i, s in _SPECS.items() if s.device_class == device_class and i in REGISTRY
    ]


def register(cls: type[TestBench]) -> type[TestBench]:
    REGISTRY[cls.id] = cls
    return cls


# --- run context -------------------------------------------------------------------------------
@dataclass
class Context:
    """What a bench sees: the device, resolved settings and helpers."""

    dut: DeviceUnderTest
    settings: dict[str, Any]
    vdd: float
    pol: float  # +1 NMOS/NPN/..., -1 PMOS/PNP
    cancel: CancelToken | None = None
    progress: ProgressFn | None = None
    notes: list[str] = field(default_factory=list)

    def check_cancel(self) -> None:
        if self.cancel is not None and self.cancel.cancelled:
            raise Cancelled

    def report(self, fraction: float, text: str = "") -> None:
        self.check_cancel()
        if self.progress is not None:
            self.progress(fraction, text)

    # settings access
    def number(self, key: str) -> float:
        v = self.settings[key]
        if isinstance(v, int | float):
            return float(v)
        raise ValueError(f"setting {key!r} is not a number: {v!r}")

    def values(self, key: str) -> FloatArray:
        v = self.settings[key]
        if isinstance(v, dict):
            n = int(v["points"])
            a, b = float(v["start"]), float(v["stop"])
            arr = np.geomspace(a, b, n) if v.get("log") else np.linspace(a, b, n)
            return np.asarray(arr)
        if isinstance(v, list | tuple):
            return np.asarray([float(x) for x in v])
        return np.asarray([float(v)])


def _resolve(value: Any, env: dict[str, float]) -> Any:
    if isinstance(value, str):
        try:
            v = evaluate_text(value, env)
        except ExprError:
            return value  # a plain word such as "extrapolate"
        return float(v) if not isinstance(v, str) else v
    if isinstance(value, dict):
        return {k: _resolve(v, env) if k != "log" else v for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_resolve(v, env) for v in value]
    return value


def polarity(dut: DeviceUnderTest) -> float:
    """-1 for PMOS/PNP-like devices (by model type or ``type = -1``), +1 otherwise."""
    for el in dut.flat.elements:
        m = el.model
        if m is None:
            continue
        if m.mtype in ("pmos", "pnp"):
            return -1.0
        t = m.params.get("type")
        if isinstance(t, float) and t < 0:
            return -1.0
        if el.letter in "mqn":
            return 1.0
    return 1.0


# --- the bench base class ----------------------------------------------------------------------
class TestBench:
    """Base class of all benches; subclasses set ``id`` and implement :meth:`execute`."""

    __test__ = False  # not a pytest test class
    id: ClassVar[str] = ""

    @property
    def spec(self) -> BenchSpec:
        return spec_of(self.id)

    @property
    def title(self) -> str:
        return self.spec.title

    def default_settings(self) -> dict[str, Any]:
        return dict(self.spec.settings)

    def resolve_settings(
        self, dut: DeviceUnderTest, settings: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], float]:
        """Defaults overridden by ``settings``, expressions in ``vdd`` evaluated; and ``vdd``."""
        merged = {**self.default_settings(), **(settings or {})}
        vdd = float(merged.get("vdd", nominal_supply(dut.device.name, dut.device.device_class)))
        resolved = {k: _resolve(v, {"vdd": vdd}) for k, v in merged.items()}
        resolved["vdd"] = vdd
        return resolved, vdd

    def run(
        self,
        dut: DeviceUnderTest,
        settings: dict[str, Any] | None = None,
        *,
        cancel: CancelToken | None = None,
        progress: ProgressFn | None = None,
    ) -> BenchResult:
        resolved, vdd = self.resolve_settings(dut, settings)
        ctx = Context(dut, resolved, vdd, polarity(dut), cancel, progress)
        res = BenchResult(self.id, self.spec.title, settings=resolved)
        self.execute(ctx, res)
        res.notes.extend(ctx.notes)
        if self.spec.category == "noise":
            quiet = noiseless_behavioral_resistors(dut)
            if quiet:
                res.notes.append(
                    f"{', '.join(quiet)}: voltage-dependent resistor(s) without thermal noise, "
                    "as in ngspice (a B source is noiseless unless the line says noisy=1)"
                )
        res.provenance = make_provenance(
            device=dut.device.name,
            kind=dut.device.kind,
            bench=self.id,
            temperature_C=dut.temperature,
            polarity=ctx.pol,
            instance_params=dict(dut.params),
            **dut.provenance(),
        )
        return res

    def execute(self, ctx: Context, result: BenchResult) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


def noiseless_behavioral_resistors(dut: DeviceUnderTest) -> list[str]:
    """Names of the behavioural resistors of ``dut`` that ngspice treats as noiseless."""
    out = []
    for el in dut.flat.elements:
        if el.letter == "r" and el.behavioral:
            noisy = el.params.get("noisy", 0.0)
            if not (isinstance(noisy, float) and noisy != 0.0):
                out.append(el.name)
    return out


# --- shared sweep helpers ----------------------------------------------------------------------
def terminal_currents(system: System, sources: dict[str, str], x: FloatArray) -> dict[str, float]:
    """Current *into* the device at each role (ideal sources: minus the source branch current)."""
    return {role: -float(x[system.branch(src)]) for role, src in sources.items()}


def sweep_currents(
    ctx: Context,
    sweep_role: str,
    values: Sequence[float] | FloatArray,
    bias: dict[str, float],
    *,
    roles: Sequence[str],
) -> tuple[dict[str, FloatArray], FloatArray, System, dict[str, str]]:
    """DC sweep of ``sweep_role`` (absolute voltages); returns terminal currents per role,
    the solution matrix ``x[point, unknown]``, the system and the role→source map."""
    ckt, sources = ctx.dut.circuit(bias)
    system = ckt.compile()
    res = dc_sweep(system, sources[sweep_role], values)
    cur = {r: -np.asarray(res.i(sources[r])) for r in roles}
    return cur, res.x, system, sources


def ac_y(
    ctx: Context,
    bias: dict[str, float],
    port_roles: Sequence[str],
    freqs: Sequence[float] | FloatArray,
) -> ComplexArray:
    """N-port admittance ``Y[f, i, j]`` at the DC point ``bias`` for the given port roles."""
    ckt, sources = ctx.dut.circuit(bias)
    system = ckt.compile()
    op = solve_op(system)
    return port_admittance(system, op.x, freqs, [sources[r] for r in port_roles])


def ac_y_at_points(
    ctx: Context,
    sweep_role: str,
    values: Sequence[float] | FloatArray,
    bias: dict[str, float],
    port_roles: Sequence[str],
    freqs: Sequence[float] | FloatArray,
    progress_label: str = "",
) -> tuple[ComplexArray, dict[str, FloatArray]]:
    """``Y[point, f, i, j]`` along a DC sweep of ``sweep_role`` (continuation between points),
    and the DC terminal currents (into the device) of every role along the sweep."""
    ckt, sources = ctx.dut.circuit(bias)
    system = ckt.compile()
    sweep = dc_sweep(system, sources[sweep_role], values)
    ports = [sources[r] for r in port_roles]
    out = []
    n = len(values)
    for k in range(n):
        ctx.report(k / n, progress_label)
        system.set_dc(sources[sweep_role], float(values[k]))
        out.append(port_admittance(system, sweep.x[k], freqs, ports))
    currents = {r: -np.asarray(sweep.i(src)) for r, src in sources.items()}
    return np.asarray(out), currents
