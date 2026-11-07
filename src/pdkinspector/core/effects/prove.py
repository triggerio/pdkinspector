# SPDX-License-Identifier: GPL-3.0-or-later
"""The "prove it" perturbation of an effect (FR-EFF-04, VER-EFF-01).

For a *modelled* effect the rule's ``disable`` parameters are applied and the ``expect_change``
probes must move by more than 1 %, the ``expect_same`` probes by less than 0.1 %. For a
*switched-off* effect the ``enable`` parameters are applied and the same must hold. The base run
and the perturbed run both include the rule's ``with`` parameters.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from ..netlist.elaborate import FlatElement, FlatModel
from ..osdi.library import ParamKind
from ..session import DeviceUnderTest
from .engine import (
    MODELLED,
    SWITCHED_OFF,
    EffectStatus,
    ModelView,
    Rule,
    RuleError,
    family_names,
)
from .probes import (
    CHANGE_THRESHOLD,
    SAME_THRESHOLD,
    Probe,
    measure,
    probes_for,
    relative_change,
)


@dataclass(frozen=True)
class ProbeDelta:
    probe: str
    expectation: str  # "change" or "same"
    base: float
    perturbed: float
    relative: float
    ok: bool


@dataclass
class ProofResult:
    effect: str
    status: str
    applied: dict[str, float]
    deltas: list[ProbeDelta] = field(default_factory=list)
    message: str = ""

    @property
    def ok(self) -> bool:
        return not self.message and all(d.ok for d in self.deltas)

    def summary(self) -> str:
        if self.message:
            return self.message
        parts = [
            f"{d.probe}: {d.base:.4g} -> {d.perturbed:.4g} ({d.relative:.2%}) "
            f"{'ok' if d.ok else 'FAILED, expected ' + d.expectation}"
            for d in self.deltas
        ]
        return "; ".join(parts)


def with_parameters(
    dut: DeviceUnderTest, view: ModelView, overrides: Mapping[str, float]
) -> DeviceUnderTest:
    """A copy of ``dut`` whose primary compact model has ``overrides`` applied.

    Model parameters change the model card (all elements sharing the card follow), instance
    parameters change the primary element only. Names are those of the model (aliases allowed).
    """
    if not overrides:
        return dut
    device = dut.builder.library(view.osdi).device()
    model_over: dict[str, float] = {}
    inst_over: dict[str, float] = {}
    model_names = {n.lower() for p in device.params for n in p.names}
    expanded: dict[str, float] = {}
    for name, value in overrides.items():
        if name.startswith("~"):  # a parameter family (PSP103 geometry scaling)
            members = family_names(name[1:], dict.fromkeys(model_names, 0.0))
            if not members:
                raise RuleError(f"{view.osdi}: no parameter of the family {name[1:]!r}")
            expanded.update(dict.fromkeys(members, value))
        else:
            expanded[name] = value
    for name, value in expanded.items():
        try:
            info = device.param(name)
        except Exception as exc:
            raise RuleError(f"{view.osdi}: unknown parameter {name!r}") from exc
        (inst_over if info.kind is ParamKind.INSTANCE else model_over)[name.lower()] = float(value)
    primary = next((e for e in dut.flat.elements if e.name.lower() == view.element.lower()), None)
    if primary is None or primary.model is None:
        raise RuleError(f"element {view.element!r} not found")
    new_models: dict[int, FlatModel] = {}
    elements: list[FlatElement] = []
    for el in dut.flat.elements:
        if el.model is not None and id(el.model) == id(primary.model) and model_over:
            nm = new_models.get(id(el.model))
            if nm is None:
                nm = dataclasses.replace(el.model, params={**el.model.params, **model_over})
                new_models[id(el.model)] = nm
            el = dataclasses.replace(el, model=nm)
        if el.name.lower() == primary.name.lower():
            el = dataclasses.replace(el, params={**el.params, **inst_over})
        elements.append(el)
    flat = dataclasses.replace(dut.flat, elements=elements)
    return dataclasses.replace(dut, flat=flat)


def prove(
    dut: DeviceUnderTest,
    view: ModelView,
    status: EffectStatus,
    *,
    vdd: float | None = None,
    progress: Callable[[str], None] | None = None,
    cache: dict[tuple[str, str], float] | None = None,
) -> ProofResult:
    """Run the rule's perturbation; see the module docstring."""
    rule: Rule = status.rule
    p = rule.perturb
    if p is None or status.status not in (MODELLED, SWITCHED_OFF):
        message = "no perturbation test for this state"
        return ProofResult(rule.id, status.status, {}, message=message)
    change = p.disable if status.status == MODELLED else p.enable
    if not change:
        return ProofResult(
            rule.id,
            status.status,
            {},
            message=f"rule has no '{'disable' if status.status == MODELLED else 'enable'}' block",
        )
    stress = p.with_ if status.status == MODELLED else {}
    applied = {**stress, **change}
    table = probes_for(dut.device.device_class)
    cache = cache if cache is not None else {}
    base_dut = with_parameters(dut, view, stress)
    pert_dut = with_parameters(dut, view, applied)
    res = ProofResult(rule.id, status.status, dict(change))
    wanted = [(n, "change") for n in p.expect_change] + [(n, "same") for n in p.expect_same]
    for name, expectation in wanted:
        probe: Probe | None = table.get(name)
        if probe is None:
            res.message = f"unknown probe {name!r} for class {dut.device.device_class!r}"
            return res
        if progress is not None:
            progress(f"{rule.id}: {name}")
        try:
            key = (name, repr(sorted(stress.items())))
            if key in cache:
                b = cache[key]
            else:
                b = measure(probe, base_dut, vdd)
                cache[key] = b
            a = measure(probe, pert_dut, vdd)
        except Exception as exc:
            res.message = f"probe {name} failed: {exc}"
            return res
        rel = relative_change(b, a, probe.floor)
        ok = rel > CHANGE_THRESHOLD if expectation == "change" else rel < SAME_THRESHOLD
        if math.isnan(rel):
            ok = False
        res.deltas.append(ProbeDelta(name, expectation, b, a, rel, bool(ok)))
    return res
