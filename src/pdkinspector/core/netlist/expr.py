# SPDX-License-Identifier: GPL-3.0-or-later
"""ngspice parameter expressions: parser and evaluator (FR-PARSE-01, FR-PARSE-03/04).

The semantics follow ngspice's *numparam* evaluator, determined by probing ngspice-47 (see
``tests/golden/parse/expr.json`` and ``tools/refsim/ngspice_expr.py``):

* precedence, lowest to highest: ``?:`` (right), ``||``, ``&&``, all comparisons
  (``== != <> = < > <= >=``: one level, left-associative), ``+ -``, ``* / %``, prefix
  ``- + !``, ``** ^`` (left-associative; the exponent may carry a sign). ``||``, ``&&`` and
  ``?:`` short-circuit;
* ``**`` and ``^`` use the magnitude of the base (``(-2)**3 == 8``), like ``pwr``; ``pow`` is
  C ``pow``;
* ``%`` is ``x - y*trunc(x/y)``; ``log`` is the natural logarithm; ``nint`` rounds half to even;
* number suffixes ``a f p n u m k meg g t`` (``mil`` reads as ``m``, as in ngspice); unknown
  trailing letters are ignored (``5kHz``); ``0x`` hex literals are accepted;
* arithmetic is IEEE (``1/0`` is infinity, ``sqrt(-1)`` NaN); only a non-finite *final* result
  is an error, as in ngspice (``0.5 > 1/0`` is valid);
* statistical functions (``agauss gauss unif aunif limit``) return their nominal value
  (FR-PARSE-04).

Known, intended difference: ngspice accepts function calls with the wrong number of arguments
(``pow(2) == 1``); pdkInspector reports an error (DISC-004).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import lru_cache

Value = float | str


class ExprError(ValueError):
    """Syntax or evaluation error in an expression."""


class UndefinedParameter(ExprError):
    """A parameter name that no scope defines."""

    def __init__(self, name: str) -> None:
        super().__init__(f"undefined parameter {name!r}")
        self.name = name


# --- numbers ----------------------------------------------------------------------------------
_NUM = r"0[xX][0-9a-fA-F]+|(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?"
_NUM_RE = re.compile(_NUM)
_SUFFIX_RE = re.compile(r"[A-Za-z]*")
_NUMBER_FULL = re.compile(rf"(?:{_NUM})[A-Za-z]*")

_SCALES = (
    ("meg", 1e6),
    ("mil", 1e-3),
    ("t", 1e12),
    ("g", 1e9),
    ("k", 1e3),
    ("m", 1e-3),
    ("u", 1e-6),
    ("n", 1e-9),
    ("p", 1e-12),
    ("f", 1e-15),
    ("a", 1e-18),
)


def _scale(letters: str) -> float:
    low = letters.lower()
    for prefix, factor in _SCALES:
        if low.startswith(prefix):
            return factor
    return 1.0


def _number_value(mantissa: str, suffix: str) -> float:
    value = float(int(mantissa, 16)) if mantissa[:2] in ("0x", "0X") else float(mantissa)
    return value * _scale(suffix) if suffix else value


def try_number(text: str) -> float | None:
    """Value of ``text`` if it is exactly one number with optional suffix/unit, else ``None``."""
    s = text.strip()
    if not s:
        return None
    sign = 1.0
    if s[0] in "+-":
        sign = -1.0 if s[0] == "-" else 1.0
        s = s[1:]
    if not _NUMBER_FULL.fullmatch(s):
        return None
    m = _NUM_RE.match(s)
    assert m is not None
    return sign * _number_value(m.group(), s[m.end() :])


# --- AST ---------------------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Num:
    value: float


@dataclass(frozen=True, slots=True)
class Var:
    name: str


@dataclass(frozen=True, slots=True)
class Unary:
    op: str
    arg: Node


@dataclass(frozen=True, slots=True)
class Binary:
    op: str
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Ternary:
    cond: Node
    then: Node
    other: Node


@dataclass(frozen=True, slots=True)
class Call:
    name: str
    args: tuple[Node, ...]


Node = Num | Var | Unary | Binary | Ternary | Call


@dataclass(frozen=True)
class UserFunc:
    """``.func name(a, b) {body}``."""

    params: tuple[str, ...]
    body: Node


# --- lexer -------------------------------------------------------------------------------------
_TOKEN_RE = re.compile(
    rf"""\s*(?:
        (?P<num>{_NUM})(?P<suffix>[A-Za-z]*)
      | (?P<id>[A-Za-z_][A-Za-z0-9_]*)
      | (?P<op>\*\*|&&|\|\||==|!=|<>|<=|>=|[-+*/%^!<>=?:(),])
    )""",
    re.VERBOSE,
)


def _tokenize(text: str) -> list[tuple[str, object]]:
    tokens: list[tuple[str, object]] = []
    pos = 0
    n = len(text)
    while pos < n:
        if text[pos:].isspace():
            break
        m = _TOKEN_RE.match(text, pos)
        if m is None or m.end() == pos:
            raise ExprError(f"unexpected character {text[pos:].strip()[:1]!r} in {text!r}")
        pos = m.end()
        if m.group("num") is not None:
            tokens.append(("num", _number_value(m.group("num"), m.group("suffix"))))
        elif m.group("id") is not None:
            tokens.append(("id", m.group("id").lower()))
        else:
            tokens.append(("op", m.group("op")))
    return tokens


# --- parser ------------------------------------------------------------------------------------
_BINARY_LEVELS: tuple[frozenset[str], ...] = (
    frozenset({"||"}),
    frozenset({"&&"}),
    frozenset({"==", "!=", "<>", "=", "<", ">", "<=", ">="}),
    frozenset({"+", "-"}),
    frozenset({"*", "/", "%"}),
)


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.toks = _tokenize(text)
        self.i = 0

    def _peek(self) -> tuple[str, object] | None:
        return self.toks[self.i] if self.i < len(self.toks) else None

    def _is_op(self, *ops: str) -> bool:
        t = self._peek()
        return t is not None and t[0] == "op" and t[1] in ops

    def _expect(self, op: str) -> None:
        if not self._is_op(op):
            raise ExprError(f"expected {op!r} in {self.text!r}")
        self.i += 1

    def parse(self) -> Node:
        if not self.toks:
            raise ExprError("empty expression")
        node = self.ternary()
        if self.i != len(self.toks):
            raise ExprError(f"unexpected token {self.toks[self.i][1]!r} in {self.text!r}")
        return node

    def ternary(self) -> Node:
        cond = self.binary(0)
        if self._is_op("?"):
            self.i += 1
            then = self.ternary()
            self._expect(":")
            other = self.ternary()
            return Ternary(cond, then, other)
        return cond

    def binary(self, level: int) -> Node:
        if level == len(_BINARY_LEVELS):
            return self.unary()
        left = self.binary(level + 1)
        ops = _BINARY_LEVELS[level]
        while True:
            t = self._peek()
            if t is None or t[0] != "op" or t[1] not in ops:
                return left
            self.i += 1
            right = self.binary(level + 1)
            left = Binary(str(t[1]), left, right)

    def unary(self) -> Node:
        if self._is_op("-", "+"):
            op = str(self.toks[self.i][1])
            self.i += 1
            return Unary(op, self.unary())
        return self.power()

    def logical_not(self) -> Node:
        if self._is_op("!"):
            self.i += 1
            return Unary("!", self.logical_not())
        return self.primary()

    def power(self) -> Node:
        base = self.logical_not()
        while self._is_op("**", "^"):
            self.i += 1
            base = Binary("**", base, self.power_operand())
        return base

    def power_operand(self) -> Node:
        if self._is_op("-", "+"):
            op = str(self.toks[self.i][1])
            self.i += 1
            return Unary(op, self.power_operand())
        return self.logical_not()

    def primary(self) -> Node:
        t = self._peek()
        if t is None:
            raise ExprError(f"unexpected end of expression {self.text!r}")
        kind, val = t
        self.i += 1
        if kind == "num":
            return Num(float(val))  # type: ignore[arg-type]
        if kind == "id":
            name = str(val)
            if self._is_op("("):
                self.i += 1
                args: list[Node] = []
                if not self._is_op(")"):
                    args.append(self.ternary())
                    while self._is_op(","):
                        self.i += 1
                        args.append(self.ternary())
                self._expect(")")
                return Call(name, tuple(args))
            return Var(name)
        if val == "(":
            node = self.ternary()
            self._expect(")")
            return node
        raise ExprError(f"unexpected {val!r} in {self.text!r}")


@lru_cache(maxsize=1 << 16)
def parse_expr(text: str) -> Node:
    """Parse ``text`` (surrounding quotes/braces already removed)."""
    return _Parser(text).parse()


def strip_expr_delimiters(text: str) -> str:
    """Remove the ``'...'``, ``"..."`` and ``{...}`` layers around an expression (``{"a+b"}``)."""
    s = text.strip()
    while len(s) >= 2 and ((s[0] == s[-1] and s[0] in "'\"") or (s[0] == "{" and s[-1] == "}")):
        s = s[1:-1].strip()
    return s


# --- evaluation --------------------------------------------------------------------------------
# ngspice evaluates with plain IEEE doubles (inf and NaN propagate through comparisons and
# logical operators) and only rejects a non-finite *final* result.
_INF = math.inf
_NAN = math.nan


def _checked(x: float) -> float:
    if math.isinf(x) or math.isnan(x):
        raise ExprError("result is not finite")
    return x


def _div(x: float, y: float) -> float:
    if y == 0:
        if x == 0 or math.isnan(x):
            return _NAN
        return math.copysign(_INF, x) * math.copysign(1.0, y)
    return x / y


def _is_odd_integer(y: float) -> bool:
    return math.isfinite(y) and y == math.floor(y) and math.fmod(y, 2) != 0


def _pow(x: float, y: float) -> float:
    """C ``pow`` without Python's exceptions."""
    try:
        return math.pow(x, y)
    except OverflowError:
        return -_INF if x < 0 and _is_odd_integer(y) else _INF
    except ValueError:
        if x == 0 and y < 0:
            return -_INF if math.copysign(1.0, x) < 0 and _is_odd_integer(y) else _INF
        return _NAN


def _pwr(x: float, y: float) -> float:
    return _pow(abs(x), y)


def _mod(x: float, y: float) -> float:
    """ngspice ``%``: ``x - y*trunc(x/y)`` (not C ``fmod``: ``1000 % 0.1 == 0``)."""
    q = _div(x, y)
    if not math.isfinite(q):
        return _NAN
    return x - y * float(math.trunc(q))


def _domain(fn: Callable[[float], float]) -> Callable[[float], float]:
    """Map Python's domain/overflow exceptions to C results (NaN, +-inf)."""

    def wrapped(x: float) -> float:
        try:
            return fn(x)
        except OverflowError:
            return math.copysign(_INF, x) if fn in (math.sinh, math.asinh) else _INF
        except ValueError:
            return _NAN

    return wrapped


def _log(fn: Callable[[float], float]) -> Callable[[float], float]:
    def wrapped(x: float) -> float:
        if x == 0:
            return -_INF
        if math.isnan(x) or x < 0:
            return _NAN
        return _INF if math.isinf(x) else fn(x)

    return wrapped


def _atanh(x: float) -> float:
    if abs(x) == 1:
        return math.copysign(_INF, x)
    return _domain(math.atanh)(x)


def _round_like(fn: Callable[[float], float]) -> Callable[[float], float]:
    def wrapped(x: float) -> float:
        return fn(x) if math.isfinite(x) else x

    return wrapped


def _sgn(x: float) -> float:
    return float((x > 0) - (x < 0))


def _max(*a: float) -> float:
    m = a[0]
    for v in a[1:]:
        if v > m:
            m = v
    return m


def _min(*a: float) -> float:
    m = a[0]
    for v in a[1:]:
        if v < m:
            m = v
    return m


def _nominal(nom: float, *_: float) -> float:
    return nom


def _ternary_fcn(c: float, a: float, b: float) -> float:
    return a if c != 0 else b


# name -> (min args, max args or None for variadic, implementation)
_FUNCS: dict[str, tuple[int, int | None, Callable[..., float]]] = {
    "abs": (1, 1, abs),
    "sqrt": (1, 1, _domain(math.sqrt)),
    "sin": (1, 1, _domain(math.sin)),
    "cos": (1, 1, _domain(math.cos)),
    "tan": (1, 1, _domain(math.tan)),
    "atan": (1, 1, math.atan),
    "asin": (1, 1, _domain(math.asin)),
    "acos": (1, 1, _domain(math.acos)),
    "sinh": (1, 1, _domain(math.sinh)),
    "cosh": (1, 1, _domain(math.cosh)),
    "tanh": (1, 1, math.tanh),
    "asinh": (1, 1, _domain(math.asinh)),
    "acosh": (1, 1, _domain(math.acosh)),
    "atanh": (1, 1, _atanh),
    "exp": (1, 1, _domain(math.exp)),
    "ln": (1, 1, _log(math.log)),
    "log": (1, 1, _log(math.log)),
    "log10": (1, 1, _log(math.log10)),
    "floor": (1, 1, _round_like(lambda x: float(math.floor(x)))),
    "ceil": (1, 1, _round_like(lambda x: float(math.ceil(x)))),
    "int": (1, 1, _round_like(lambda x: float(math.trunc(x)))),
    "nint": (1, 1, _round_like(lambda x: float(round(x)))),
    "sgn": (1, 1, _sgn),
    "sqr": (1, 1, lambda x: x * x),
    "pow": (2, 2, _pow),
    "pwr": (2, 2, _pwr),
    "max": (1, None, _max),
    "min": (1, None, _min),
    "ternary_fcn": (3, 3, _ternary_fcn),
    "agauss": (3, 3, _nominal),
    "gauss": (3, 3, _nominal),
    "unif": (2, 2, _nominal),
    "aunif": (2, 2, _nominal),
    "limit": (2, 3, _nominal),
}

BUILTIN_FUNCTIONS = frozenset(_FUNCS)

Lookup = Callable[[str], Value]


def _num(v: Value, what: str) -> float:
    if isinstance(v, str):
        raise ExprError(f"string {v!r} used as number in {what}")
    return v


def evaluate(node: Node, lookup: Lookup, funcs: Mapping[str, UserFunc] | None = None) -> Value:
    """Evaluate ``node``. ``lookup(name)`` returns a parameter value or raises ``ExprError``.

    A non-finite numeric result is an error (ngspice: "cannot compute substitute").
    """
    v = _eval(node, lookup, funcs)
    if not isinstance(v, str):
        _checked(v)
    return v


def _eval(node: Node, lookup: Lookup, funcs: Mapping[str, UserFunc] | None) -> Value:
    if isinstance(node, Num):
        return node.value
    if isinstance(node, Var):
        return lookup(node.name)
    if isinstance(node, Unary):
        a = _num(_eval(node.arg, lookup, funcs), "unary operator")
        if node.op == "-":
            return -a
        if node.op == "+":
            return a
        return 1.0 if a == 0 else 0.0
    if isinstance(node, Binary):
        return _binary(node, lookup, funcs)
    if isinstance(node, Ternary):
        c = _num(_eval(node.cond, lookup, funcs), "condition")
        return _eval(node.then if c != 0 else node.other, lookup, funcs)
    return _call(node, lookup, funcs)


def _binary(node: Binary, lookup: Lookup, funcs: Mapping[str, UserFunc] | None) -> Value:
    op = node.op
    a = _eval(node.left, lookup, funcs)
    if op == "&&":
        if _num(a, op) == 0:
            return 0.0
        return 1.0 if _num(_eval(node.right, lookup, funcs), op) != 0 else 0.0
    if op == "||":
        if _num(a, op) != 0:
            return 1.0
        return 1.0 if _num(_eval(node.right, lookup, funcs), op) != 0 else 0.0
    b = _eval(node.right, lookup, funcs)
    if op in ("==", "=", "!=", "<>") and isinstance(a, str) and isinstance(b, str):
        return float((a == b) == (op in ("==", "=")))
    x, y = _num(a, op), _num(b, op)
    if op == "+":
        return x + y
    if op == "-":
        return x - y
    if op == "*":
        return x * y
    if op == "/":
        return _div(x, y)
    if op == "%":
        return _mod(x, y)
    if op == "**":
        return _pwr(x, y)
    if op in ("==", "="):
        return float(x == y)
    if op in ("!=", "<>"):
        return float(x != y)
    if op == "<":
        return float(x < y)
    if op == ">":
        return float(x > y)
    if op == "<=":
        return float(x <= y)
    if op == ">=":
        return float(x >= y)
    raise ExprError(f"unknown operator {op!r}")


def _call(node: Call, lookup: Lookup, funcs: Mapping[str, UserFunc] | None) -> Value:
    name = node.name
    if funcs and name in funcs:
        uf = funcs[name]
        if len(node.args) != len(uf.params):
            raise ExprError(f"{name}() takes {len(uf.params)} arguments, got {len(node.args)}")
        bound = {p: _eval(a, lookup, funcs) for p, a in zip(uf.params, node.args, strict=True)}

        def inner(n: str) -> Value:
            return bound[n] if n in bound else lookup(n)

        return _eval(uf.body, inner, funcs)
    spec = _FUNCS.get(name)
    if spec is None:
        raise ExprError(f"unknown function {name!r}")
    lo, hi, impl = spec
    if len(node.args) < lo or (hi is not None and len(node.args) > hi):
        raise ExprError(f"{name}() called with {len(node.args)} arguments")
    args = [_num(_eval(a, lookup, funcs), name) for a in node.args]
    return impl(*args)


def evaluate_text(
    text: str,
    env: Mapping[str, Value] | Lookup | None = None,
    funcs: Mapping[str, UserFunc] | None = None,
) -> Value:
    """Parse and evaluate ``text``; ``env`` is a mapping or a lookup callable."""
    lookup: Lookup
    if env is None or isinstance(env, Mapping):
        mapping: Mapping[str, Value] = env or {}

        def lookup(name: str) -> Value:
            try:
                return mapping[name]
            except KeyError:
                raise UndefinedParameter(name) from None

    else:
        lookup = env
    return evaluate(parse_expr(strip_expr_delimiters(text)), lookup, funcs)


def split_arguments(text: str) -> list[str]:
    """Split a comma-separated argument list at nesting depth 0."""
    out: list[str] = []
    depth = 0
    cur: list[str] = []
    for ch in text:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    tail = "".join(cur).strip()
    if tail or out:
        out.append(tail)
    return out


def referenced_names(node: Node) -> set[str]:
    """All variable names used by ``node`` (function names excluded)."""
    if isinstance(node, Var):
        return {node.name}
    if isinstance(node, Unary):
        return referenced_names(node.arg)
    if isinstance(node, Binary):
        return referenced_names(node.left) | referenced_names(node.right)
    if isinstance(node, Ternary):
        return (
            referenced_names(node.cond) | referenced_names(node.then) | referenced_names(node.other)
        )
    if isinstance(node, Call):
        names: set[str] = set()
        for a in node.args:
            names |= referenced_names(a)
        return names
    return set()
