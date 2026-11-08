# SPDX-License-Identifier: GPL-3.0-or-later
"""Elaboration: parameter scopes, ``.if``, subcircuit expansion, ``m``, binning (FR-PARSE-05..07).

Semantics follow ngspice-47, established with ``listing expand`` experiments:

* **Dynamic parameter scopes.** A subcircuit instance gets a scope whose parent is the scope of the
  *caller*; lookups walk up the call chain and end at the global parameters. Instance parameters
  (evaluated in the caller's scope) override ``.param`` statements in the subcircuit body, which
  override the defaults of the ``.subckt`` header. Evaluation is lazy; cycles are reported.
* **Multiplier.** If a ``.subckt`` header has no ``m`` parameter, every device and subcircuit call
  inside gets the ``m`` of the enclosing instance (default 1), replacing any ``m`` written on its
  line; nested multipliers are *not* multiplied. If the header declares ``m`` the lines are left
  alone (the netlist is responsible).
* **Models** defined inside a subcircuit are local to it and evaluated in its instance scope;
  global models are evaluated in the global scope. A model name that only exists as binned cards
  ``name.N`` is resolved by geometry (see :func:`select_bin`).
* **Hierarchical names:** device ``r1`` in ``x1`` inside ``x3`` is ``x3.x1.r1``; internal nodes
  ``x3.x1.n``; ground is ``0`` (aliases ``gnd``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from .behavioral import NodeExpr, reduce_expression
from .diagnostics import Diagnostics, SourceLoc
from .expr import (
    ExprError,
    UndefinedParameter,
    UserFunc,
    Value,
    evaluate,
    parse_expr,
    strip_expr_delimiters,
    try_number,
)
from .ir import (
    FuncDef,
    IfBlock,
    Instance,
    ModelCard,
    ParamDef,
    Stmt,
    Subckt,
)
from .library import Deck

GROUND_ALIASES = frozenset({"0", "gnd"})
MAX_DEPTH = 40
BIN_TOLERANCE = 1e-9  # metres; measured on ngspice-47
_BARE_WORD = re.compile(r"[A-Za-z_][\w.]*")
_MOS_SCALE_1 = ("l", "w")
_MOS_SCALE_2 = ("ad", "as")
_MOS_SCALE_1B = ("pd", "ps")

# elements elaborated as leaves; everything else is reported as unsupported
_LEAF_LETTERS = frozenset("rclvieg") | frozenset("mqdn")


class Behavioral(str):
    """Text of an expression that depends on node voltages/currents (``v(a,b)``).

    ``expr`` is the reduced expression (parameters folded, flat node names) once the element is
    elaborated, ``None`` if it cannot be evaluated (``problem`` says why)."""

    expr: NodeExpr | None
    problem: str

    def __new__(cls, text: str, expr: NodeExpr | None = None, problem: str = "") -> Behavioral:
        obj = super().__new__(cls, text)
        obj.expr = expr
        obj.problem = problem
        return obj


_BEHAVIORAL = re.compile(r"(?<![A-Za-z0-9_])(?:v|i)\s*\(")


class _Const:
    """A pre-evaluated parameter value (instance override)."""

    __slots__ = ("value",)

    def __init__(self, value: Value) -> None:
        self.value = value


class Scope:
    """Lexically created, dynamically chained parameter scope with lazy evaluation."""

    __slots__ = ("busy", "defs", "elab", "name", "parent", "values")

    def __init__(self, elab: Elaborator, parent: Scope | None, name: str = "") -> None:
        self.elab = elab
        self.parent = parent
        self.name = name
        self.defs: dict[str, str | _Const] = {}
        self.values: dict[str, Value] = {}
        self.busy: set[str] = set()

    def define(self, name: str, expr: str | _Const) -> None:
        self.defs[name] = expr
        self.values.pop(name, None)

    def get(self, name: str) -> Value:
        sc: Scope | None = self
        while sc is not None:
            if name in sc.values:
                return sc.values[name]
            if name in sc.defs:
                break
            sc = sc.parent
        else:
            raise UndefinedParameter(name)
        if name in sc.busy:
            raise ExprError(
                f"parameter {name!r} is defined in terms of itself (a required parameter "
                "that was not given?)"
            )
        d = sc.defs[name]
        if isinstance(d, _Const):
            sc.values[name] = d.value
            return d.value
        sc.busy.add(name)
        try:
            v = self.elab.eval_value(sc, d)
        finally:
            sc.busy.discard(name)
        sc.values[name] = v
        return v

    def number(self, name: str) -> float:
        v = self.get(name)
        if isinstance(v, str):
            raise ExprError(f"parameter {name!r} is not a number")
        return v


@dataclass
class FlatModel:
    """A model card with all parameters evaluated (after bin selection)."""

    name: str
    mtype: str
    params: dict[str, Value]
    card: ModelCard
    scope_path: str = ""

    @property
    def level(self) -> float | None:
        v = self.params.get("level")
        return None if v is None or isinstance(v, str) else v

    @property
    def version(self) -> float | str | None:
        return self.params.get("version")


@dataclass
class FlatElement:
    """A leaf device with hierarchical name, resolved nodes, model and parameters."""

    name: str  # hierarchical, e.g. "x3.x1.r1"
    letter: str
    nodes: tuple[str, ...]
    model: FlatModel | None
    value: float | None
    params: dict[str, Value]
    loc: SourceLoc
    extra: tuple[str, ...] = ()  # unparsed trailing positional tokens (e.g. BJT area)
    model_name: str = ""  # model name as written (before bin selection)

    @property
    def behavioral(self) -> list[str]:
        """Parameters whose value depends on node voltages (behavioural element)."""
        return [k for k, v in self.params.items() if isinstance(v, Behavioral)]


@dataclass
class FlatNetlist:
    title: str = ""
    elements: list[FlatElement] = field(default_factory=list)
    ports: tuple[str, ...] = ()
    scale: float = 1.0
    diagnostics: Diagnostics = field(default_factory=Diagnostics)

    def by_letter(self, letter: str) -> list[FlatElement]:
        return [e for e in self.elements if e.letter == letter]


@dataclass
class _Frame:
    """Per-subcircuit-instance context while elaborating its body."""

    scope: Scope
    path: tuple[str, ...]
    node_map: dict[str, str]
    forced_m: float | None
    local_models: dict[str, ModelCard] = field(default_factory=dict)
    local_bins: dict[str, list[ModelCard]] = field(default_factory=dict)
    local_subckts: dict[str, Subckt] = field(default_factory=dict)
    instances: list[Instance] = field(default_factory=list)


def declared_params(sub: Subckt) -> set[str]:
    """Parameters an instance of ``sub`` can set: the header and every body ``.param``."""
    names = {name for name, _ in sub.defaults}

    def walk(body: list[Stmt]) -> None:
        for st in body:
            if isinstance(st, ParamDef):
                names.add(st.name)
            elif isinstance(st, IfBlock):
                for _, branch in st.branches:
                    walk(branch)

    walk(sub.body)
    return names


class Elaborator:
    """Elaborate a :class:`~.library.Deck` into flat netlists."""

    def __init__(self, deck: Deck, *, temperature: float = 27.0) -> None:
        self.deck = deck
        self.temperature = temperature
        self.diags = Diagnostics()
        self.funcs: dict[str, UserFunc] = {}
        for fd in deck.funcs.values():
            self._register_func(fd)
        self.scale = deck.scale()
        self.global_scope = Scope(self, None, "<global>")
        self.global_scope.define("temper", _Const(temperature))  # ngspice: circuit temperature, °C
        for name, pd in deck.params.items():
            self.global_scope.define(name, pd.expr)
        self._model_cache: dict[tuple[str, int], FlatModel] = {}
        self._reported: set[tuple[str, str]] = set()
        self._stack: list[Subckt] = []

    # --- evaluation --------------------------------------------------------------------------
    def _register_func(self, fd: FuncDef) -> None:
        try:
            self.funcs[fd.name] = UserFunc(fd.params, parse_expr(strip_expr_delimiters(fd.body)))
        except ExprError as exc:
            self.diags.error("bad-func", f".func {fd.name}: {exc}", fd.loc)

    def eval_value(self, scope: Scope, text: str, *, allow_string: bool = False) -> Value:
        """Evaluate a parameter value.

        With ``allow_string`` (model and device parameters) a bare word that is no parameter is a
        string value (``type=n``); everywhere else it is an error.
        """
        s = strip_expr_delimiters(text)
        num = try_number(s)
        if num is not None:
            return num
        try:
            return evaluate(parse_expr(s), scope.get, self.funcs)
        except ExprError as exc:
            if (
                allow_string
                and isinstance(exc, UndefinedParameter)
                and exc.name == s
                and _BARE_WORD.fullmatch(s)
            ):
                return s
            if _BEHAVIORAL.search(s):
                return Behavioral(s)
            raise

    def forget_reports(self) -> None:
        """Allow already reported once-only diagnostics to be reported again."""
        self._reported.clear()

    def _report_once(
        self, code: str, key: str, message: str, loc: SourceLoc, *, warning: bool = False
    ) -> None:
        if (code, key) not in self._reported:
            self._reported.add((code, key))
            (self.diags.warning if warning else self.diags.error)(code, message, loc)

    def _eval_assigns(
        self,
        assigns: tuple[tuple[str, str], ...],
        scope: Scope,
        loc: SourceLoc,
        what: str,
        *,
        allow_string: bool = True,
    ) -> dict[str, Value]:
        out: dict[str, Value] = {}
        for name, text in assigns:
            try:
                out[name] = self.eval_value(scope, text, allow_string=allow_string)
            except ExprError as exc:
                self.diags.error("bad-param-value", f"{what} {name}={text!r}: {exc}", loc)
        return out

    # --- entry points ------------------------------------------------------------------------
    def elaborate_deck(self, title: str = "") -> FlatNetlist:
        """Flatten the top-level instances of the deck."""
        flat = FlatNetlist(title=title, scale=self.scale, diagnostics=self.diags)
        frame = _Frame(self.global_scope, (), {}, None)
        frame.instances = list(self.deck.instances)
        self._run_frame(frame, flat, 0)
        return flat

    def elaborate_instance(
        self,
        letter: str,
        model: str,
        nodes: tuple[str, ...],
        params: Mapping[str, float] | None = None,
    ) -> FlatNetlist:
        """Flatten one device of a stand-alone model card: ``<letter>1 nodes... model params``."""
        flat = FlatNetlist(scale=self.scale, diagnostics=self.diags, ports=nodes)
        text = tuple((k.lower(), repr(float(v))) for k, v in (params or {}).items())
        inst = Instance(f"{letter}1", (*nodes, model.lower()), text, SourceLoc("<instance>", 0))
        frame = _Frame(self.global_scope, (), {}, None)
        frame.instances = [inst]
        self._run_frame(frame, flat, 0)
        return flat

    def default_params(self, name: str) -> dict[str, tuple[str, Value | None, bool]]:
        """Instance parameters of subcircuit ``name`` with their defaults.

        Returns ``{param: (default text, evaluated value or None, in_header)}`` for the header
        parameters and the ``.param`` statements of the body (including taken ``.if`` branches).
        Values that cannot be evaluated (e.g. required parameters) are ``None``.
        """
        sub = self.deck.subckts.get(name.lower())
        if sub is None:
            return {}
        scope = Scope(self, self.global_scope, sub.name)
        frame = _Frame(scope, (), {}, None)
        header = dict(sub.defaults)
        for pname, dtext in sub.defaults:
            scope.define(pname, dtext)
        self._collect(sub.body, frame, {})
        out: dict[str, tuple[str, Value | None, bool]] = {}
        for pname, dflt in scope.defs.items():
            if isinstance(dflt, _Const):
                continue
            try:
                value: Value | None = scope.get(pname)
            except ExprError:
                value = None
            out[pname] = (dflt, value, pname in header)
        return out

    def elaborate_subckt(
        self,
        name: str,
        params: Mapping[str, float | str] | None = None,
        *,
        m: float | None = None,
    ) -> FlatNetlist:
        """Flatten subcircuit ``name`` with instance parameter overrides ``params``.

        Port names are kept as node names, device and internal node names carry no instance prefix.
        """
        flat = FlatNetlist(scale=self.scale, diagnostics=self.diags)
        sub = self.deck.subckts.get(name.lower())
        if sub is None:
            self.diags.error("unknown-subckt", f"subcircuit {name!r} not defined")
            return flat
        flat.ports = sub.ports
        overrides: dict[str, Value] = {
            k.lower(): v if isinstance(v, str) else float(v) for k, v in (params or {}).items()
        }
        if m is not None:
            overrides["m"] = m
        self._enter(sub, self.global_scope, (), {p: p for p in sub.ports}, overrides, flat, 0)
        return flat

    # --- subcircuits -------------------------------------------------------------------------
    def _enter(
        self,
        sub: Subckt,
        caller: Scope,
        path: tuple[str, ...],
        node_map: dict[str, str],
        overrides: dict[str, Value],
        flat: FlatNetlist,
        depth: int,
        local_subckts: dict[str, Subckt] | None = None,
    ) -> None:
        header = dict(sub.defaults)
        has_m = "m" in header
        # ngspice-47 ignores instance parameters the subcircuit does not declare (header or body
        # .param); only m always reaches it (DISC-017)
        declared = declared_params(sub)
        ignored = sorted(k for k in overrides if k not in declared and k != "m")
        if ignored:
            self._report_once(
                "undeclared-param",
                f"{sub.name}:{','.join(ignored)}",
                f"{sub.name}: {', '.join(ignored)} not declared by the subcircuit (ignored)",
                sub.loc,
                warning=True,
            )
            overrides = {k: v for k, v in overrides.items() if k not in ignored}
        scope = Scope(self, caller, ".".join(path) or sub.name)
        for name, text in sub.defaults:
            scope.define(name, text)
        forced_m: float | None = None
        if not has_m:
            m_val = overrides.get("m", 1.0)
            forced_m = m_val if isinstance(m_val, float) else 1.0
        frame = _Frame(scope, path, node_map, forced_m)
        self._collect(sub.body, frame, overrides)
        if not has_m:
            scope.define("m", _Const(forced_m if forced_m is not None else 1.0))
        for name, value in overrides.items():
            scope.define(name, _Const(value))
        self._run_frame(frame, flat, depth)

    def _collect(self, body: list[Stmt], frame: _Frame, overrides: dict[str, Value]) -> None:
        """Register parameters, models and nested definitions of ``body``; gather instances."""
        scope = frame.scope
        for st in body:
            if isinstance(st, ParamDef):
                scope.define(st.name, st.expr)
        for name, value in overrides.items():  # conditions must already see the overrides
            scope.define(name, _Const(value))
        for st in body:
            if isinstance(st, ModelCard):
                frame.local_models[st.name] = st
                m = re.match(r"^(.*)\.(\d+)$", st.name)
                if m:
                    frame.local_bins.setdefault(m.group(1), []).append(st)
            elif isinstance(st, Subckt):
                frame.local_subckts[st.name] = st
            elif isinstance(st, FuncDef):
                self._register_func(st)
            elif isinstance(st, Instance):
                frame.instances.append(st)
            elif isinstance(st, IfBlock):
                taken = self._take_branch(st, scope)
                if taken is not None:
                    self._collect(taken, frame, overrides)

    def _take_branch(self, st: IfBlock, scope: Scope) -> list[Stmt] | None:
        for cond, body in st.branches:
            if cond is None:
                return body
            try:
                value = self.eval_value(scope, cond)
            except ExprError as exc:
                self.diags.error("bad-condition", f".if {cond!r}: {exc}", st.loc)
                return None
            if isinstance(value, str) or value != 0:
                return body
        return None

    # --- body --------------------------------------------------------------------------------
    def _run_frame(self, frame: _Frame, flat: FlatNetlist, depth: int) -> None:
        for inst in frame.instances:
            if inst.letter == "x":
                self._call(inst, frame, flat, depth)
            elif inst.letter in _LEAF_LETTERS:
                self._leaf(inst, frame, flat)
            else:
                self._report_once(
                    "unsupported-element",
                    inst.letter,
                    f"element type {inst.letter!r} ({inst.name}) is not supported",
                    inst.loc,
                )

    def _node(self, name: str, frame: _Frame) -> str:
        if name in GROUND_ALIASES:
            return "0"
        mapped = frame.node_map.get(name)
        if mapped is not None:
            return mapped
        return ".".join((*frame.path, name)) if frame.path else name

    def _qualified(self, name: str, frame: _Frame) -> str:
        return ".".join((*frame.path, name)) if frame.path else name

    def _call(self, inst: Instance, frame: _Frame, flat: FlatNetlist, depth: int) -> None:
        if not inst.positional:
            self.diags.error("bad-instance", f"{inst.name}: no subcircuit name", inst.loc)
            return
        sub_name = inst.positional[-1]
        sub = frame.local_subckts.get(sub_name) or self.deck.subckts.get(sub_name)
        if sub is None:
            self.diags.error(
                "unknown-subckt", f"{inst.name}: subcircuit {sub_name!r} not defined", inst.loc
            )
            return
        nodes = inst.positional[:-1]
        if len(nodes) != len(sub.ports):
            self.diags.error(
                "port-mismatch",
                f"{inst.name}: {len(nodes)} nodes for {len(sub.ports)} ports of {sub.name}",
                inst.loc,
            )
            return
        if depth >= MAX_DEPTH or any(sub is s for s in self._stack):
            self.diags.error("recursive-subckt", f"{inst.name}: recursion in {sub.name}", inst.loc)
            return
        overrides = self._eval_assigns(
            inst.params, frame.scope, inst.loc, inst.name, allow_string=False
        )
        if frame.forced_m is not None:
            overrides["m"] = frame.forced_m
        node_map = {p: self._node(n, frame) for p, n in zip(sub.ports, nodes, strict=True)}
        path = (*frame.path, inst.name)
        self._stack.append(sub)
        try:
            self._enter(sub, frame.scope, path, node_map, overrides, flat, depth + 1)
        finally:
            self._stack.pop()

    # --- leaf devices ------------------------------------------------------------------------
    def _lookup_model(self, name: str, frame: _Frame) -> tuple[ModelCard | None, Scope, bool]:
        """Return ``(card, evaluation scope, binned)`` for a model name."""
        card = frame.local_models.get(name)
        if card is not None:
            return card, frame.scope, False
        if name in frame.local_bins:
            return None, frame.scope, True
        card = self.deck.models.get(name)
        if card is not None:
            return card, self.global_scope, False
        if name in self.deck.bins:
            return None, self.global_scope, True
        return None, self.global_scope, False

    def _is_model(self, name: str, frame: _Frame) -> bool:
        return (
            name in frame.local_models
            or name in frame.local_bins
            or name in self.deck.models
            or name in self.deck.bins
        )

    def _leaf(self, inst: Instance, frame: _Frame, flat: FlatNetlist) -> None:
        letter = inst.letter
        pos = list(inst.positional)
        n_nodes = {"r": 2, "c": 2, "l": 2, "v": 2, "i": 2, "d": 2, "m": 4, "e": 4, "g": 4}.get(
            letter
        )
        model_token = ""
        extra: tuple[str, ...] = ()
        value: float | None = None
        positional_expr: Behavioral | None = None
        if letter in ("q", "n"):
            idx = next(
                (i for i in range(len(pos) - 1, -1, -1) if self._is_model(pos[i], frame)), None
            )
            if idx is None:
                self.diags.error("unknown-model", f"{inst.name}: no known model in {pos}", inst.loc)
                return
            nodes_tok, model_token, extra = pos[:idx], pos[idx], tuple(pos[idx + 1 :])
        else:
            assert n_nodes is not None
            if len(pos) < n_nodes:
                self.diags.error("bad-instance", f"{inst.name}: too few nodes", inst.loc)
                return
            nodes_tok, rest = pos[:n_nodes], pos[n_nodes:]
            if letter == "m" or letter == "d":
                model_token, extra = (rest[0], tuple(rest[1:])) if rest else ("", ())
            elif letter in "rcl":
                if rest and self._is_model(rest[0], frame):
                    model_token, extra = rest[0], tuple(rest[1:])
                elif rest:
                    v = self._leaf_value(rest[0], inst, frame)
                    if isinstance(v, Behavioral):
                        positional_expr = v  # R1 a b 'f(v(a,b))': the value is the expression
                    else:
                        value = v
                    if len(rest) > 1 and self._is_model(rest[1], frame):
                        model_token = rest[1]
                    extra = tuple(rest[1:])
            else:
                extra = tuple(rest)
        nodes = tuple(self._node(n, frame) for n in nodes_tok)
        params = self._eval_assigns(inst.params, frame.scope, inst.loc, inst.name)
        if frame.forced_m is not None:
            params["m"] = frame.forced_m
        model = self._resolve_model(inst, model_token, frame, params) if model_token else None
        if letter == "m" and model_token and model is None:
            return
        if letter in ("m", "r", "c"):
            self._apply_scale(params, letter)
        if positional_expr is not None:
            params[letter] = positional_expr
        problems = []
        for key, pv in list(params.items()):
            if isinstance(pv, Behavioral):
                params[key] = b = self._behavioral(pv, frame)
                if b.expr is None:
                    problems.append(f"{key}: {b.problem}")
        if problems:
            self._report_once(
                "behavioral-element",
                str(inst.loc),
                f"{inst.name}: expression of node voltages not supported ({'; '.join(problems)})",
                inst.loc,
                warning=True,
            )
        flat.elements.append(
            FlatElement(
                self._qualified(inst.name, frame),
                letter,
                nodes,
                model,
                value,
                params,
                inst.loc,
                extra,
                model_token,
            )
        )

    def _leaf_value(self, token: str, inst: Instance, frame: _Frame) -> float | Behavioral | None:
        try:
            v = self.eval_value(frame.scope, token)
        except ExprError as exc:
            self.diags.error("bad-param-value", f"{inst.name}: value {token!r}: {exc}", inst.loc)
            return None
        if isinstance(v, Behavioral):
            return v
        return None if isinstance(v, str) else v

    def _behavioral(self, text: Behavioral, frame: _Frame) -> Behavioral:
        """Reduce an expression of node voltages in the scope and node map of ``frame``."""
        try:
            expr = reduce_expression(
                text, frame.scope.get, self.funcs, lambda n: self._node(n, frame)
            )
        except ExprError as exc:
            return Behavioral(text, None, str(exc))
        return Behavioral(text, expr)

    def _apply_scale(self, params: dict[str, Value], letter: str) -> None:
        """``.option scale``: L and W of MOS, R and C (PD, PS linear; AD, AS squared for MOS)."""
        s = self.scale
        if s == 1.0:
            return
        keys1 = _MOS_SCALE_1 + (_MOS_SCALE_1B if letter == "m" else ())
        for key in keys1:
            v = params.get(key)
            if isinstance(v, float):
                params[key] = v * s
        if letter == "m":
            for key in _MOS_SCALE_2:
                v = params.get(key)
                if isinstance(v, float):
                    params[key] = v * s * s

    # --- models ------------------------------------------------------------------------------
    def _resolve_model(
        self, inst: Instance, name: str, frame: _Frame, params: dict[str, Value]
    ) -> FlatModel | None:
        card, scope, binned = self._lookup_model(name, frame)
        if card is None and binned:
            bins = frame.local_bins.get(name) or self.deck.bins.get(name, [])
            card = self.select_bin(name, bins, scope, params, inst)
            if card is None:
                return None
        if card is None:
            self._report_once(
                "unknown-model", name, f"{inst.name}: model {name!r} not defined", inst.loc
            )
            return None
        is_global = scope is self.global_scope
        key = (card.name, 0 if is_global else id(scope))
        if is_global:
            cached = self._model_cache.get(key)
            if cached is not None:
                return cached
        flat_params = self._eval_assigns(card.params, scope, card.loc, f"model {card.name}")
        path = "" if is_global else ".".join(frame.path)
        model = FlatModel(card.name, card.mtype, flat_params, card, path)
        if is_global:
            self._model_cache[key] = model
        return model

    def select_bin(
        self,
        base: str,
        bins: list[ModelCard],
        scope: Scope,
        params: Mapping[str, Value],
        inst: Instance | None = None,
    ) -> ModelCard | None:
        """Pick the bin ``base.N`` for the geometry of an instance (ngspice-47 behaviour).

        ``l`` and ``w`` are the instance values times ``.option scale`` (``w`` is the *total*
        width, ``nf`` is not divided out). A bin matches if ``lmin - 1nm <= l <= lmax + 1nm`` and
        likewise for ``w`` (symmetric 1 nm tolerance, also at the outer edges). If several bins
        match, as at a shared edge, the one defined *last* wins. Verified against ngspice at the
        edges of every bin (VER-PARSE-04).
        """
        l_raw, w_raw = params.get("l"), params.get("w")
        if not isinstance(l_raw, float) or not isinstance(w_raw, float):
            self._report_once(
                "bin-geometry",
                f"{base}:{inst.name if inst else ''}",
                f"model {base!r} is binned but l/w of the instance are not numbers",
                inst.loc if inst else SourceLoc(),
            )
            return None
        s = self.scale
        l_val, w_val = l_raw * s, w_raw * s
        tol = BIN_TOLERANCE
        for card in reversed(bins):
            lim = self._bin_limits(card, scope)
            if lim is None:
                continue
            lmin, lmax, wmin, wmax = lim
            if lmin - tol <= l_val <= lmax + tol and wmin - tol <= w_val <= wmax + tol:
                return card
        self._report_once(
            "no-bin",
            f"{base}:{l_val}:{w_val}",
            f"no bin of {base!r} covers l={l_val:g} w={w_val:g}",
            inst.loc if inst else SourceLoc(),
        )
        return None

    def _bin_limits(
        self, card: ModelCard, scope: Scope
    ) -> tuple[float, float, float, float] | None:
        raw = card.param_dict()
        out: list[float] = []
        for key, default in (("lmin", 0.0), ("lmax", math.inf), ("wmin", 0.0), ("wmax", math.inf)):
            text = raw.get(key)
            if text is None:
                out.append(default)
                continue
            try:
                v = self.eval_value(scope, text)
            except ExprError as exc:
                self.diags.error("bad-param-value", f"model {card.name} {key}: {exc}", card.loc)
                return None
            if isinstance(v, str):
                return None
            out.append(v)
        return out[0], out[1], out[2], out[3]
