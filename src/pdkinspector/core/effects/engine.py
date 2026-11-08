# SPDX-License-Identifier: GPL-3.0-or-later
"""Effects inspection (FR-EFF-01…04): which physical effects does the model of a device cover?

Rules live in ``rules/<model>.yaml`` (declarative, reviewable). A rule's ``modelled_if`` is a
boolean expression over the *effective* parameter values of the device's compact model (model
card + instance parameters + the model's built-in defaults, read from the instantiated OSDI
model), e.g. ``rth > 0 and selft != 0``. Result per effect:

* ``modelled``          the expression is true,
* ``switched off``      the expression is false (the model has the effect, the card disables it),
* ``not in this model`` the rule is marked ``not_in_model`` or its ``available_if`` is false,
* ``unknown``           a parameter of the expression does not exist in the model.

The optional ``perturb`` block names parameter changes and the probes (see ``probes.py``) that
must react (``expect_change``) or stay put (``expect_same``): this is how rules are verified
(VER-EFF-01) and what the "prove it" action of the GUI runs.
"""

from __future__ import annotations

import ast
import contextlib
import math
import operator
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from importlib import resources
from typing import Any

import yaml

from ..session import DeviceUnderTest

MODELLED = "modelled"
SWITCHED_OFF = "switched off"
NOT_IN_MODEL = "not in this model"
UNKNOWN = "unknown"

#: OSDI library stem -> rule-set name
RULESET_OF_OSDI = {
    "bsim4v8": "bsim4v8",
    "psp103": "psp103",
    "psp103_nqs": "psp103",
    "vbic_1p3_3t": "vbic_1p3",
    "vbic_1p3_4t": "vbic_1p3",
    "vbic_1p3_5t": "vbic_1p3",
    "hicum_l2": "hicum_l2",
    "hicum_l0": "hicum_l0",
    "r3_cmc": "r3_cmc",
    "diode": "diode",
    "bjt": "bjt",
}

CATEGORY_ORDER = (
    "dc",
    "geometry",
    "tunneling",
    "breakdown",
    "capacitance",
    "dynamic",
    "noise",
    "thermal",
    "parasitics",
    "temperature",
)


class RuleError(ValueError):
    """A rule file is malformed or an expression is not allowed."""


# --- safe expression evaluator ----------------------------------------------------------------
_BIN = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_CMP = {
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}
_FUNCS: dict[str, Callable[..., float]] = {"abs": abs, "min": min, "max": max, "sqrt": math.sqrt}


class MissingParameter(KeyError):
    """The expression refers to a parameter the model does not have."""


def _mangle(text: str) -> str:
    """``is`` (BJT/diode saturation current) is a Python keyword: parse it as ``is_``."""
    return re.sub(r"\bis\b", "is_", text.strip())


def evaluate(text: str, values: Mapping[str, float]) -> float | bool:
    """Evaluate a rule expression; names are looked up in ``values`` (lower case)."""
    try:
        tree = ast.parse(_mangle(text), mode="eval")
    except SyntaxError as exc:
        raise RuleError(f"bad expression {text!r}: {exc.msg}") from exc
    return _eval(tree.body, values, text)


#: PSP103 with geometry scaling takes global parameters ``<name>`` + one of these suffixes
#: (offset, length, width, area term); ``fam(x)`` is the largest magnitude of all that exist.
FAMILY_SUFFIXES = ("", "o", "l", "w", "lw")


def family_names(base: str, values: Mapping[str, Any]) -> list[str]:
    """Existing members ``base``, ``baseo``, ``basel``, ... of a parameter family."""
    return [base + s for s in FAMILY_SUFFIXES if base + s in values]


def _fam_bases(tree: ast.AST) -> set[str]:
    out: set[str] = set()
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Name)
            and n.func.id == "fam"
            and n.args
            and isinstance(n.args[0], ast.Name)
        ):
            out.add(n.args[0].id)
    return out


def names_in(text: str) -> list[str]:
    """Parameter names used by an expression (functions excluded; ``fam`` arguments are
    returned with a ``~`` prefix)."""
    tree = ast.parse(_mangle(text), mode="eval")
    bases = _fam_bases(tree)
    names = {
        "is" if n.id == "is_" else n.id
        for n in ast.walk(tree)
        if isinstance(n, ast.Name) and n.id not in _FUNCS and n.id != "fam" and n.id not in bases
    }
    return sorted(names | {"~" + b for b in bases})


def _eval(node: ast.AST, v: Mapping[str, float], src: str) -> Any:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float | bool):
        return node.value
    if isinstance(node, ast.Name):
        name = "is" if node.id == "is_" else node.id
        if name not in v:
            raise MissingParameter(name)
        return v[name]
    if isinstance(node, ast.UnaryOp):
        x = _eval(node.operand, v, src)
        if isinstance(node.op, ast.Not):
            return not x
        if isinstance(node.op, ast.USub):
            return -x
        if isinstance(node.op, ast.UAdd):
            return +x
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN:
        return _BIN[type(node.op)](_eval(node.left, v, src), _eval(node.right, v, src))
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(_eval(x, v, src) for x in node.values)
        return any(_eval(x, v, src) for x in node.values)
    if isinstance(node, ast.Compare):
        left = _eval(node.left, v, src)
        for op, comp in zip(node.ops, node.comparators, strict=True):
            right = _eval(comp, v, src)
            if type(op) not in _CMP or not _CMP[type(op)](left, right):
                if type(op) not in _CMP:
                    raise RuleError(f"operator not allowed in {src!r}")
                return False
            left = right
        return True
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "fam"
        and len(node.args) == 1
        and isinstance(node.args[0], ast.Name)
    ):
        base = node.args[0].id
        members = family_names(base, v)
        if not members:
            raise MissingParameter(base)
        return max(abs(v[m]) for m in members)
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _FUNCS
        and not node.keywords
    ):
        return _FUNCS[node.func.id](*[_eval(a, v, src) for a in node.args])
    raise RuleError(f"construct not allowed in expression {src!r}")


# --- rule files -------------------------------------------------------------------------------
@dataclass(frozen=True)
class Perturbation:
    """Parameter changes and the probes that must (not) react.

    ``disable`` is applied when the effect is modelled, ``enable`` when it is switched off.
    ``with_`` is a stress setting for *modelled* effects that are negligible at the nominal
    operating point (e.g. a huge breakdown voltage): applied to base and perturbed run alike.
    """

    disable: dict[str, float] = field(default_factory=dict)
    enable: dict[str, float] = field(default_factory=dict)
    with_: dict[str, float] = field(default_factory=dict)
    expect_change: tuple[str, ...] = ()
    expect_same: tuple[str, ...] = ()


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    label: str
    modelled_if: str = ""
    available_if: str = ""
    not_in_model: bool = False
    evidence: tuple[str, ...] = ()
    note: str = ""
    reference: str = ""
    perturb: Perturbation | None = None


@dataclass(frozen=True)
class RuleSet:
    model: str
    device_class: str
    title: str
    rules: tuple[Rule, ...]

    def rule(self, rule_id: str) -> Rule:
        for r in self.rules:
            if r.id == rule_id:
                return r
        raise KeyError(rule_id)


def _num_dict(raw: Mapping[str, Any] | None, where: str) -> dict[str, float]:
    out: dict[str, float] = {}
    for k, v in (raw or {}).items():
        if isinstance(v, str):  # PyYAML reads "1e6" (no sign in the exponent) as a string
            with contextlib.suppress(ValueError):
                v = float(v)
        if isinstance(v, bool) or not isinstance(v, int | float):
            raise RuleError(f"{where}: value of {k!r} must be a number")
        out[str(k).lower()] = float(v)
    return out


def parse_ruleset(raw: Mapping[str, Any], source: str = "") -> RuleSet:
    rules: list[Rule] = []
    seen: set[str] = set()
    for e in raw["effects"]:
        rid = str(e["id"])
        if rid in seen:
            raise RuleError(f"{source}: duplicate effect id {rid!r}")
        seen.add(rid)
        perturb = None
        p = e.get("perturb")
        if p:
            perturb = Perturbation(
                disable=_num_dict(p.get("disable"), f"{rid}.disable"),
                enable=_num_dict(p.get("enable"), f"{rid}.enable"),
                with_=_num_dict(p.get("with"), f"{rid}.with"),
                expect_change=tuple(p.get("expect_change", ())),
                expect_same=tuple(p.get("expect_same", ())),
            )
        rule = Rule(
            id=rid,
            category=str(e["category"]),
            label=str(e["label"]),
            modelled_if=str(e.get("modelled_if", "")),
            available_if=str(e.get("available_if", "")),
            not_in_model=bool(e.get("not_in_model", False)),
            evidence=tuple(str(x).lower() for x in e.get("evidence", ())),
            note=str(e.get("note", "")).strip(),
            reference=str(e.get("reference", "")).strip(),
            perturb=perturb,
        )
        if not rule.not_in_model and not rule.modelled_if:
            raise RuleError(f"{source}: effect {rid!r} needs modelled_if or not_in_model")
        for expr in (rule.modelled_if, rule.available_if):
            if expr:
                evaluate_syntax(expr)
        rules.append(rule)
    return RuleSet(
        str(raw["model"]), str(raw["class"]), str(raw.get("title", raw["model"])), tuple(rules)
    )


def evaluate_syntax(expr: str) -> None:
    """Raise :class:`RuleError` unless ``expr`` only uses allowed constructs."""
    try:
        used = names_in(expr)
    except SyntaxError as exc:
        raise RuleError(f"bad expression {expr!r}: {exc.msg}") from exc
    probe = dict.fromkeys((n.lstrip("~") for n in used), 1.0)
    with contextlib.suppress(ZeroDivisionError):
        evaluate(expr, probe)


_RULESETS: dict[str, RuleSet] | None = None


def load_rulesets() -> dict[str, RuleSet]:
    """All rule files of the package, keyed by model name."""
    global _RULESETS
    if _RULESETS is None:
        out: dict[str, RuleSet] = {}
        root = resources.files("pdkinspector.core.effects") / "rules"
        for item in sorted(root.iterdir(), key=lambda p: p.name):
            if item.name.endswith(".yaml") and item.name != "probes.yaml":
                rs = parse_ruleset(yaml.safe_load(item.read_text(encoding="utf-8")), item.name)
                out[rs.model] = rs
        _RULESETS = out
    return _RULESETS


# --- effective parameter values ----------------------------------------------------------------
@dataclass
class ModelView:
    """The primary compact-model element of a device and its effective parameter values."""

    element: str
    osdi: str
    ruleset: str
    values: dict[str, float]  # lower-case names and aliases
    given: frozenset[str]  # parameters set by the card or instance (not defaults)
    extra_elements: list[str] = field(default_factory=list)


def model_views(dut: DeviceUnderTest) -> list[ModelView]:
    """One view per OSDI element of the device that a rule set exists for."""
    ckt, _ = dut.circuit({})
    system = ckt.compile()
    views: list[ModelView] = []
    for slot in system.osdi:
        stem = _osdi_stem(slot.element.model.device.library.path if slot.element.model else "")
        ruleset = RULESET_OF_OSDI.get(stem)
        if ruleset is None:
            continue
        inst = slot.inst
        values: dict[str, float] = {}
        given: set[str] = set()
        model = slot.element.model
        assert model is not None
        for p in inst.device.params:
            try:
                val = inst.get_param(p.name)
            except Exception:
                continue
            if isinstance(val, str):
                continue
            if isinstance(val, list | tuple):
                continue
            for n in p.names:
                values[n.lower()] = float(val)
        for k in list(model.params) + list(slot.element.params):
            given.add(str(k).lower())
        # ``given_<name>``: 1 if the card or instance sets the parameter. Some models only use a
        # parameter that was given (e.g. the diode's ISR), whatever its default value.
        canon = {n.lower(): p.name.lower() for p in inst.device.params for n in p.names}
        given_canon = {canon.get(g, g) for g in given}
        for p in inst.device.params:
            for n in p.names:
                values[f"given_{n.lower()}"] = float(p.name.lower() in given_canon)
        for s in RULESET_OF_OSDI:
            values[f"osdi_{s}"] = float(s == stem)
        views.append(ModelView(slot.element.name, stem, ruleset, values, frozenset(given)))
    return views


def _osdi_stem(path: object) -> str:
    from pathlib import Path

    return Path(str(path)).stem


def primary_view(dut: DeviceUnderTest) -> ModelView | None:
    """The view whose rule set matches the device class best (first one otherwise)."""
    views = model_views(dut)
    if not views:
        return None
    rulesets = load_rulesets()
    for v in views:
        if rulesets[v.ruleset].device_class == dut.device.device_class:
            v.extra_elements = [w.element for w in views if w is not v]
            return v
    views[0].extra_elements = [w.element for w in views[1:]]
    return views[0]


# --- status -----------------------------------------------------------------------------------
@dataclass(frozen=True)
class EffectStatus:
    rule: Rule
    status: str
    evidence: tuple[tuple[str, float | None], ...]  # (parameter, effective value)
    detail: str = ""

    @property
    def id(self) -> str:
        return self.rule.id

    @property
    def can_prove(self) -> bool:
        p = self.rule.perturb
        if p is None or self.status not in (MODELLED, SWITCHED_OFF):
            return False
        return bool(p.disable if self.status == MODELLED else p.enable)

    def evidence_text(self) -> str:
        return ", ".join(
            f"{n} = {v:.6g}" if v is not None else f"{n} (not in model)" for n, v in self.evidence
        )


def classify(rule: Rule, values: Mapping[str, float]) -> EffectStatus:
    """Status of one rule for the effective parameter values."""
    names = list(rule.evidence)
    for expr in (rule.modelled_if, rule.available_if):
        if expr:
            for n in names_in(expr):
                if n not in names:
                    names.append(n)
    ev_list: list[tuple[str, float | None]] = []
    for n in names:
        if n.startswith("~"):  # a parameter family: show the members that exist
            ev_list.extend((m, values[m]) for m in family_names(n[1:], values))
        elif not n.startswith(("given_", "osdi_")):
            ev_list.append((n, values.get(n)))
    ev = tuple(ev_list)
    if rule.not_in_model:
        return EffectStatus(rule, NOT_IN_MODEL, (), rule.note)
    try:
        if rule.available_if and not evaluate(rule.available_if, values):
            return EffectStatus(rule, NOT_IN_MODEL, ev, rule.note)
        on = bool(evaluate(rule.modelled_if, values))
    except MissingParameter as exc:
        return EffectStatus(rule, UNKNOWN, ev, f"parameter {exc.args[0]!r} not in this model")
    return EffectStatus(rule, MODELLED if on else SWITCHED_OFF, ev, rule.note)


def inspect_device(dut: DeviceUnderTest) -> tuple[ModelView | None, list[EffectStatus]]:
    """Effect table of a device; ``(None, [])`` if its model has no rule set."""
    view = primary_view(dut)
    if view is None:
        return None, []
    rs = load_rulesets()[view.ruleset]
    rank = {c: i for i, c in enumerate(CATEGORY_ORDER)}
    table = [classify(r, view.values) for r in rs.rules]
    table.sort(key=lambda s: rank.get(s.rule.category, len(rank)))
    return view, table
