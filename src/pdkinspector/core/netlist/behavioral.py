# SPDX-License-Identifier: GPL-3.0-or-later
"""Expressions of node voltages: behavioural resistors and capacitors (``r='f(v(a,b))'``).

ngspice-47 turns ``R a b r='expr'`` into a B source ``I = V(a,b)/(expr)``, ``C a b c='expr'``
into ``I = (expr)*ddt(V(a,b))`` and ``C a b q='expr'`` into ``I = ddt(expr)``. The expression is
then evaluated by the B-source parser, whose functions differ from ``.param`` arithmetic. Measured
in the reference container (``tools/refsim/work/bprobe``, DISC-016):

* ``**``, ``^`` and ``pow`` are the real power: ``(-2)**3 = -8`` (``.param``: ``+8``); a negative
  base with a non-integer exponent gives 0;
* ``pwr(x, y) = sgn(x)*|x|**y``; ``exp`` saturates at ``1e99`` (argument 227.9559242);
* ``sqrt``, ``ln``/``log``, ``log10`` of a negative number are errors (here NaN);
* ``limit(x, lo, hi)`` clamps (``.param``: statistical nominal value); ``u()`` is the unit step
  (0.5 at 0), ``uramp(x) = x*u(x)``;
* derivatives are exact (ngspice differentiates symbolically): forward-mode automatic
  differentiation here.

Parameters are folded to numbers when the element is elaborated (``temper`` is the circuit
temperature), ``v()`` arguments become flat node names; ``i()`` (current control) is unsupported.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
import numpy.typing as npt

from .expr import (
    Binary,
    Call,
    ExprError,
    Lookup,
    Node,
    Num,
    Ternary,
    Unary,
    UserFunc,
    Var,
    parse_expr,
    strip_expr_delimiters,
)

FloatArray = npt.NDArray[np.float64]

#: ngspice's PTexp limit: exp(227.9559242) = 1e99
_EXP_ARG_MAX = 227.9559242


class BehavioralError(ExprError):
    """An expression of node voltages that pdkInspector cannot evaluate."""


# --- reduction ---------------------------------------------------------------------------------
@dataclass(frozen=True)
class NodeExpr:
    """A reduced expression: numbers, operators, functions and ``v(node[, node])``."""

    text: str  # as written in the PDK
    ast: Node
    controls: tuple[str, ...]  # flat node names referenced by v(), gradient order

    @cached_property
    def _fn(self) -> _Fn:
        return _compile(self.ast, {n: k for k, n in enumerate(self.controls)}, len(self.controls))

    def evaluate(self, voltages: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
        """Value and gradient with respect to the voltages of :attr:`controls` (same order)."""
        return self._fn(voltages)

    def to_text(self) -> str:
        """ngspice B-source text (numbers and flat node names only)."""
        return _text(self.ast)


def reduce_expression(
    text: str,
    lookup: Lookup,
    funcs: Mapping[str, UserFunc] | None,
    node_of: Callable[[str], str],
) -> NodeExpr:
    """Fold parameters (``lookup``) and user functions; map ``v()`` nodes with ``node_of``."""
    ast = parse_expr(strip_expr_delimiters(text))
    controls: dict[str, None] = {}
    reduced = _reduce(ast, lookup, funcs or {}, node_of, controls, 0)
    return NodeExpr(text, reduced, tuple(controls))


def _node_token(arg: Node) -> str:
    if isinstance(arg, Var):
        return arg.name
    if isinstance(arg, Num) and arg.value >= 0 and arg.value == int(arg.value):
        return str(int(arg.value))  # v(1,2): numeric node names
    raise BehavioralError("v() takes node names")


def _reduce(
    node: Node,
    lookup: Lookup,
    funcs: Mapping[str, UserFunc],
    node_of: Callable[[str], str],
    controls: dict[str, None],
    depth: int,
) -> Node:
    if depth > 50:
        raise BehavioralError("user functions nested too deeply")

    def red(n: Node) -> Node:
        return _reduce(n, lookup, funcs, node_of, controls, depth)

    if isinstance(node, Num):
        return node
    if isinstance(node, Var):
        if node.name in ("time", "hertz"):
            raise BehavioralError(f"{node.name!r} is not supported in a behavioural element")
        value = lookup(node.name)
        if isinstance(value, str):
            raise BehavioralError(f"string parameter {node.name!r} in an expression")
        return Num(float(value))
    if isinstance(node, Unary):
        return _fold(Unary(node.op, red(node.arg)))
    if isinstance(node, Binary):
        return _fold(Binary(node.op, red(node.left), red(node.right)))
    if isinstance(node, Ternary):
        cond = red(node.cond)
        if isinstance(cond, Num):
            return red(node.then if cond.value != 0 else node.other)
        return Ternary(cond, red(node.then), red(node.other))
    assert isinstance(node, Call)
    if node.name == "v":
        if not 1 <= len(node.args) <= 2:
            raise BehavioralError("v() takes one or two nodes")
        names = [node_of(_node_token(a)) for a in node.args]
        for n in names:
            controls.setdefault(n, None)
        return Call("v", tuple(Var(n) for n in names))
    if node.name == "i":
        raise BehavioralError("current-controlled expressions (i()) are not supported")
    if node.name in funcs:
        uf = funcs[node.name]
        if len(node.args) != len(uf.params):
            raise BehavioralError(f"{node.name}() takes {len(uf.params)} arguments")
        # substitute the arguments as written and reduce once (node names are mapped once)
        args = dict(zip(uf.params, node.args, strict=True))
        return _reduce(_substitute(uf.body, args), lookup, funcs, node_of, controls, depth + 1)
    if node.name not in _FUNCS:
        raise BehavioralError(f"unknown function {node.name!r} in a behavioural element")
    lo, hi = _FUNCS[node.name][:2]
    if len(node.args) < lo or (hi is not None and len(node.args) > hi):
        raise BehavioralError(f"{node.name}() called with {len(node.args)} arguments")
    return _fold(Call(node.name, tuple(red(a) for a in node.args)))


def _substitute(node: Node, args: Mapping[str, Node]) -> Node:
    if isinstance(node, Var):
        return args.get(node.name, node)
    if isinstance(node, Unary):
        return Unary(node.op, _substitute(node.arg, args))
    if isinstance(node, Binary):
        return Binary(node.op, _substitute(node.left, args), _substitute(node.right, args))
    if isinstance(node, Ternary):
        return Ternary(
            _substitute(node.cond, args),
            _substitute(node.then, args),
            _substitute(node.other, args),
        )
    if isinstance(node, Call):
        return Call(node.name, tuple(_substitute(a, args) for a in node.args))
    return node


def _is_constant(node: Node) -> bool:
    if isinstance(node, Num):
        return True
    if isinstance(node, Unary):
        return _is_constant(node.arg)
    if isinstance(node, Binary):
        return _is_constant(node.left) and _is_constant(node.right)
    if isinstance(node, Ternary):
        return _is_constant(node.cond) and _is_constant(node.then) and _is_constant(node.other)
    if isinstance(node, Call):
        return node.name != "v" and all(_is_constant(a) for a in node.args)
    return False


def _fold(node: Node) -> Node:
    """Constant subtrees become numbers (evaluated with B-source semantics)."""
    if _is_constant(node):
        return Num(_compile(node, {}, 0)(())[0])
    return node


# --- forward-mode differentiation --------------------------------------------------------------
_Fn = Callable[[Sequence[float] | FloatArray], tuple[float, FloatArray]]


def _safe(fn: Callable[[float], float], x: float) -> float:
    try:
        return fn(x)
    except (OverflowError, ZeroDivisionError):
        return math.inf
    except ValueError:
        return math.nan


def _real_pow(x: float, y: float) -> float:
    if x < 0 and y != math.floor(y):
        return 0.0  # measured: (-2)**2.5 == 0
    try:
        return math.pow(x, y)
    except OverflowError:
        return math.inf
    except ValueError:
        return math.nan if x != 0 else math.inf


def _d_pow(x: float, y: float, val: float) -> tuple[float, float]:
    if x < 0 and y != math.floor(y):
        return 0.0, 0.0
    dx = y * _real_pow(x, y - 1) if y != 0 else 0.0
    dy = val * math.log(abs(x)) if x != 0 else 0.0
    return dx, dy


def _d_pwr(x: float, y: float, val: float) -> tuple[float, float]:
    ax = abs(x)
    dx = y * _real_pow(ax, y - 1) if y != 0 and ax != 0 else 0.0
    dy = val * math.log(ax) if ax != 0 else 0.0
    return dx, dy


def _pwr(x: float, y: float) -> float:
    return math.copysign(_real_pow(abs(x), y), x) if x != 0 else _real_pow(0.0, y)


def _ustep(x: float) -> float:
    return 1.0 if x > 0 else (0.5 if x == 0 else 0.0)


def _exp(x: float) -> float:
    return math.exp(min(x, _EXP_ARG_MAX))


def _dexp(x: float) -> float:
    return math.exp(x) if x <= _EXP_ARG_MAX else 0.0


def _neg_nan(fn: Callable[[float], float]) -> Callable[[float], float]:
    def wrapped(x: float) -> float:
        if x < 0:
            return math.nan
        if x == 0 and fn is not math.sqrt:
            return -math.inf
        return fn(x)

    return wrapped


def _div(x: float, y: float) -> float:
    if y == 0:
        return math.nan if x == 0 else math.copysign(math.inf, x)
    return x / y


# one-argument functions: (value, derivative)
_UNARY: dict[str, tuple[Callable[[float], float], Callable[[float], float]]] = {
    "abs": (abs, lambda x: math.copysign(1.0, x) if x != 0 else 0.0),
    "sqrt": (_neg_nan(math.sqrt), lambda x: _div(0.5, math.sqrt(x)) if x > 0 else math.nan),
    "exp": (_exp, _dexp),
    "ln": (_neg_nan(math.log), lambda x: _div(1.0, x)),
    "log": (_neg_nan(math.log), lambda x: _div(1.0, x)),
    "log10": (_neg_nan(math.log10), lambda x: _div(1.0, x * math.log(10.0))),
    "sin": (math.sin, math.cos),
    "cos": (math.cos, lambda x: -math.sin(x)),
    "tan": (math.tan, lambda x: 1.0 / math.cos(x) ** 2),
    "atan": (math.atan, lambda x: 1.0 / (1.0 + x * x)),
    "asin": (math.asin, lambda x: 1.0 / math.sqrt(1.0 - x * x)),
    "acos": (math.acos, lambda x: -1.0 / math.sqrt(1.0 - x * x)),
    "sinh": (math.sinh, math.cosh),
    "cosh": (math.cosh, math.sinh),
    "tanh": (math.tanh, lambda x: 1.0 - math.tanh(x) ** 2),
    "asinh": (math.asinh, lambda x: 1.0 / math.sqrt(x * x + 1.0)),
    "acosh": (math.acosh, lambda x: 1.0 / math.sqrt(x * x - 1.0)),
    "atanh": (math.atanh, lambda x: 1.0 / (1.0 - x * x)),
    "sqr": (lambda x: x * x, lambda x: 2.0 * x),
    "uramp": (lambda x: x if x > 0 else 0.0, _ustep),
    # piecewise constant: zero derivative
    "sgn": (lambda x: float((x > 0) - (x < 0)), lambda x: 0.0),
    "u": (_ustep, lambda x: 0.0),
    "floor": (lambda x: float(math.floor(x)), lambda x: 0.0),
    "ceil": (lambda x: float(math.ceil(x)), lambda x: 0.0),
    "int": (lambda x: float(math.trunc(x)), lambda x: 0.0),
    "nint": (lambda x: float(round(x)), lambda x: 0.0),
}

# name -> (min args, max args); the implementation is in _compile
_FUNCS: dict[str, tuple[int, int | None]] = {name: (1, 1) for name in _UNARY}
_FUNCS.update(
    {
        "pow": (2, 2),
        "pwr": (2, 2),
        "min": (1, None),
        "max": (1, None),
        "limit": (3, 3),
        "ternary_fcn": (3, 3),
        "agauss": (3, 3),
        "gauss": (3, 3),
        "unif": (2, 2),
        "aunif": (2, 2),
    }
)

_COMPARE: dict[str, Callable[[float, float], bool]] = {
    "==": lambda a, b: a == b,
    "=": lambda a, b: a == b,
    "!=": lambda a, b: a != b,
    "<>": lambda a, b: a != b,
    "<": lambda a, b: a < b,
    ">": lambda a, b: a > b,
    "<=": lambda a, b: a <= b,
    ">=": lambda a, b: a >= b,
}


_ZEROS: dict[int, FloatArray] = {}


def _zero(k: int) -> FloatArray:
    """The shared (read-only) zero gradient of length ``k``: constants are recognised by
    identity."""
    z = _ZEROS.get(k)
    if z is None:
        z = np.zeros(k)
        z.setflags(write=False)
        _ZEROS[k] = z
    return z


def _compile(node: Node, index: Mapping[str, int], k: int) -> _Fn:
    zero = _zero(k)

    def sub(n: Node) -> _Fn:
        return _compile(n, index, k)

    if isinstance(node, Num):
        c = node.value
        return lambda v: (c, zero)
    if isinstance(node, Call) and node.name == "v":
        names = [a.name for a in node.args if isinstance(a, Var)]
        i = index[names[0]]
        if len(names) == 1:
            g1 = np.zeros(k)
            g1[i] = 1.0
            return lambda v: (float(v[i]), g1)
        j = index[names[1]]
        g2 = np.zeros(k)
        g2[i] += 1.0
        g2[j] -= 1.0
        return lambda v: (float(v[i] - v[j]), g2)
    if isinstance(node, Unary):
        a = sub(node.arg)
        if node.op == "-":

            def neg(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
                x, g = a(v)
                return -x, -g

            return neg
        if node.op == "+":
            return a
        return lambda v: (1.0 if a(v)[0] == 0 else 0.0, zero)
    if isinstance(node, Ternary):
        c_, t_, o_ = sub(node.cond), sub(node.then), sub(node.other)
        return lambda v: t_(v) if c_(v)[0] != 0 else o_(v)
    if isinstance(node, Binary):
        return _binary(node.op, sub(node.left), sub(node.right), zero)
    assert isinstance(node, Call)
    name = node.name
    args = [sub(a) for a in node.args]
    if name in _UNARY:
        fn, dfn = _UNARY[name]
        (a,) = args

        def unary(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            x, g = a(v)
            val = _safe(fn, x)
            if g is zero:
                return val, zero
            return val, _safe(dfn, x) * g

        return unary
    if name in ("pow", "pwr"):
        return _binary("**" if name == "pow" else "pwr", args[0], args[1], zero)
    if name in ("min", "max"):
        better = (lambda a, b: a < b) if name == "min" else (lambda a, b: a > b)

        def extreme(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            best = args[0](v)
            for f in args[1:]:
                cand = f(v)
                if better(cand[0], best[0]):
                    best = cand
            return best

        return extreme
    if name == "limit":
        x_, lo_, hi_ = args

        def clamp(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            x, lo, hi = x_(v), lo_(v), hi_(v)
            if x[0] < lo[0]:
                return lo
            if x[0] > hi[0]:
                return hi
            return x

        return clamp
    if name == "ternary_fcn":
        c_, t_, o_ = args
        return lambda v: t_(v) if c_(v)[0] != 0 else o_(v)
    # statistical functions: nominal value
    return args[0]


def _binary(op: str, a: _Fn, b: _Fn, zero: FloatArray) -> _Fn:
    if op == "+":

        def add(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            (x, gx), (y, gy) = a(v), b(v)
            return x + y, gx + gy

        return add
    if op == "-":

        def sub(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            (x, gx), (y, gy) = a(v), b(v)
            return x - y, gx - gy

        return sub
    if op == "*":

        def mul(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            (x, gx), (y, gy) = a(v), b(v)
            return x * y, gx * y + gy * x

        return mul
    if op == "/":

        def div(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            (x, gx), (y, gy) = a(v), b(v)
            q = _div(x, y)
            if y == 0:
                return q, gx * math.nan
            return q, (gx - gy * q) / y

        return div
    if op in ("**", "pwr"):
        value = _real_pow if op == "**" else _pwr
        deriv = _d_pow if op == "**" else _d_pwr

        def power(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            (x, gx), (y, gy) = a(v), b(v)
            val = value(x, y)
            if gx is zero and gy is zero:
                return val, zero
            dx, dy = deriv(x, y, val)
            return val, dx * gx + dy * gy

        return power
    if op == "%":

        def mod(v: Sequence[float] | FloatArray) -> tuple[float, FloatArray]:
            (x, gx), (y, gy) = a(v), b(v)
            t = math.trunc(x / y) if y != 0 else math.nan
            return x - y * t, gx - gy * t

        return mod
    if op == "&&":
        return lambda v: (1.0 if a(v)[0] != 0 and b(v)[0] != 0 else 0.0, zero)
    if op == "||":
        return lambda v: (1.0 if a(v)[0] != 0 or b(v)[0] != 0 else 0.0, zero)
    cmp = _COMPARE.get(op)
    if cmp is None:
        raise BehavioralError(f"unknown operator {op!r}")
    return lambda v: (1.0 if cmp(a(v)[0], b(v)[0]) else 0.0, zero)


# --- text --------------------------------------------------------------------------------------
def _text(node: Node) -> str:
    if isinstance(node, Num):
        return f"({node.value!r})" if node.value < 0 else repr(node.value)
    if isinstance(node, Var):
        return node.name
    if isinstance(node, Unary):
        return f"({node.op}{_text(node.arg)})"
    if isinstance(node, Binary):
        return f"({_text(node.left)}{node.op}{_text(node.right)})"
    if isinstance(node, Ternary):
        return f"({_text(node.cond)}?{_text(node.then)}:{_text(node.other)})"
    assert isinstance(node, Call)
    return f"{node.name}({','.join(_text(a) for a in node.args)})"
