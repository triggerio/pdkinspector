# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate the golden data for VER-PARSE-02 (expression evaluator vs. ngspice).

``uv run python -m tools.refsim.ngspice_expr_golden`` writes ``tests/golden/parse/expr.json``:
a curated list of probes plus seeded random expressions, each with the value ngspice computes
(``null`` where ngspice reports an error).

Not included on purpose (documented differences, see DISC-004):

* wrong function arity (ngspice returns a value, e.g. ``pow(2) == 1``);
* a prefix operator after a binary operator other than ``+ - * **`` and after ``?``/``:``
  (ngspice rejects or mis-evaluates it), consecutive prefix operators (``- - -1`` is ``1``),
  unparenthesised nested ternaries (``1?0?5:6:7`` is ``5``);
* ``%`` with operands of very different magnitude (ngspice and pdkInspector scale suffixes such as
  ``n`` and ``meg`` differ in the last bit; ``%`` amplifies it);
* random functions with non-zero spread (ngspice draws random numbers; pdkInspector returns the
  nominal value).
"""

from __future__ import annotations

import json
import random
import re

from .docker import REPO, tool_versions
from .ngspice_expr import evaluate

OUT = REPO / "tests" / "golden" / "parse" / "expr.json"

CURATED = """
2**3**2|2^3^2|-2**2|-2^2|2**-1|1-2-3|8/4/2|2*3%4|7%3|-7%3|!0|!1|!2|1<2<3|3>2>1|1==1==1|1+2*3
1||0&&0|1&&0||1|0?1:2|1?2:3?4:5|0?1:0?4:5|1<2?10:20|2+3>4|2*3>5|1+1==2|-3**2|(-3)**2|4**0.5
abs(-3)|sqrt(16)|sin(1)|cos(1)|tan(1)|atan(1)|asin(0.5)|acos(0.5)|sinh(1)|cosh(1)|tanh(1)
asinh(1)|acosh(2)|atanh(0.5)|exp(1)|ln(2)|log(100)|log10(100)|pow(2,3)|pwr(-2,3)|pwr(2,0.5)
pow(-2,3)|pow(-2,0.5)|max(1,2)|min(1,2)|floor(-1.5)|ceil(-1.5)|int(-1.5)|nint(1.5)|nint(2.5)
sgn(-3)|sgn(0)|sqr(3)|cbrt(27)|atan2(1,2)|hypot(3,4)|if(1,2,3)|ternary_fcn(0,2,3)|u(1)|uramp(2)
1k|1meg|1m|1u|1n|1p|1f|1g|1t|1a|1mil|1e3|1.5e-3|2.5u|3x|1ohm|1V|5kHz|1MEG|1Meg|0x10|1_000|1e
pi|e|1/0|0/0|sqrt(-1)|ln(0)|ln(-1)|log(-1)|2**1000|10**400|3.0e|1.e3|.5|5.|- 3|+3|--3|!!2
~1|1 + 2|2 **3|max(1,2,3)|min(3,2)|abs(-0)|exp(710)|1<=1|1>=2|1!=1|1<>2|1<>1|2=2|3&&4|3||0
1&1|1|0|1&2|round(2.5)|trunc(2.5)|fabs(-2)|sinh(0)|ceil(2)|floor(2)|pow(2,-1)|pwr(2,-1)
pwr(0,0)|0**0|1e-5%3|5.5%2|-5%3|5%-3|5%0|2*-3|2--3|2+-3|2^-1|1e3+1|1-1e-3|1z|1K|1U|1MIL|1G
1T|1P|1F|1N|1.5meg|1mA|1uF|3.3V|1k5|1e3k|1e-3k|1E3|1d3|1 2|1mx|1megx|1ms|1MEGHz|1fF|1aF|10f
!1==0|!0+1|-!1|- -2|2*!0|-2%3|2%3*4|2*3%4*5|7%2**2|2**2%3|-2**-2|2**3*2|2*3**2|1+2<4-1
1<2==1|1==1<2|0==0&&1|1||0==0|1&&2<3|1?2:3+4|1?2+1:3|0?1:2+3|(1?2:3)+1|1+1?2:3
1<0||1?7:8|max(2,max(1,3))|min(1,2,3)|pow(2,pow(2,2))|pwr(-2,2)|pwr(-8,1/3)|pwr(-2,-3)
pow(0,0)|pow(0,-1)|pwr(0,-1)|0**-1|(-8)**(1/3)|(-2)**3|(-2)**2|(-2)**0.5|2**0.5|-2**0.5
agauss(1,0.038,0)|agauss(1,0,0)|agauss(1,0,1)|gauss(1,0.1,0)|gauss(1,0,1)|unif(1,0)|aunif(1,0)
limit(1,0)|floor(2.5)|floor(-0.5)|int(2.9)|int(-2.9)|nint(-2.5)|nint(0.5)|nint(3.5)|sgn(1e-300)
sqr(-3)|sqr(0.1)|ln(1)|log10(0.001)|exp(0)|exp(-745)|exp(1000)|atan(1e300)|acosh(0.5)
atanh(1)|atanh(2)|asin(2)|acos(-2)|1e308*10|123456789012345678901234567890|0.1+0.2|1/3|2/3*3
tanh(0.5)*2|cosh(0)|sinh(-1)|10**-3|2**10|2**0.5**2|2^0.5|2^(1/2)|1e3**2|+1e+3
3 > 2 ? 1 : 0|3>=3|3<=2|3!=3|1==1.0|0.1+0.2==0.3|1e-20==0|5%2==1|(5)|((5))|(5)(2)|2(3)|2 3
2**-2**2|2**(-2)**2|-(-2)**2|-1**2|!2**2|!0**2|2**3!=8|1+!0*3|5-3-1|2/3/4|2*3/4|2/4*3|1-2+3
2**2*3**2|1<2&&2<3|1<2||2>3&&0|1&&0||1&&0|(1||0)&&0|4%3%2|10%4*3|10-4%3|10%4-3|0.5%2|-0.5%2
2%0.5|3%0.7|7%-2|1==1&&2==2|!(1==2)|!1+1|!1*5|!!1|+-1|1||(1/0)|0&&(1/0)|1?2:(1/0)
0?(1/0):2|2*3==6|0.1*3==0.3|1/3*3==1|10*0.1==1|100*1.1==110|3*1.1==3.3|0.3-0.1==0.2
0==0>1|1>0==0|1>=1==1|1!=1<2|0<>0>1|2==2<1|1==1>0|3==3>2|(1<2)==(2<3)
""".replace("\n", "|")
# split on single pipes only; "||" is the logical-or operator
CURATED_LIST = [*re.split(r"(?<!\|)\|(?!\|)", CURATED), "1|0"]

_UNIT_NUMBERS = ["0", "1", "2", "3", "5", "7", "10", "0.5", "2.5", "1.25", "100", "0.1", "3.3"]
_SUFFIX_NUMBERS = ["1k", "2.2u", "3meg", "10n", "5p", "1e3", "2.5e-2", "1e-6", "0.5m", "4f", "7g"]
_UNARY_FUNCS = [
    "abs", "sqrt", "sin", "cos", "tan", "atan", "asin", "acos", "sinh", "cosh", "tanh",
    "asinh", "acosh", "atanh", "exp", "ln", "log", "log10", "floor", "ceil", "int", "nint",
    "sgn", "sqr",
]  # fmt: skip
_BINARY_OPS = ["||", "&&", "==", "!=", "<>", "<", ">", "<=", ">=", "+", "-", "*", "/",
               "**", "^"]  # fmt: skip


def _atom(rng: random.Random, depth: int) -> str:
    r = rng.random()
    if depth > 3 or r < 0.45:
        return rng.choice(_UNIT_NUMBERS if rng.random() < 0.75 else _SUFFIX_NUMBERS)
    if r < 0.60:
        return f"({random_expr(rng, depth + 1)})"
    if r < 0.72:
        c = random_expr(rng, depth + 1)
        return f"({c} ? {_atom(rng, depth + 1)} : {_atom(rng, depth + 1)})"
    if r < 0.90:
        return f"{rng.choice(_UNARY_FUNCS)}({random_expr(rng, depth + 1)})"
    fn = rng.choice(["pow", "pwr", "max", "min"])
    return f"{fn}({random_expr(rng, depth + 1)}, {random_expr(rng, depth + 1)})"


def random_expr(rng: random.Random, depth: int = 0) -> str:
    """Random expression in the subset PDK netlists use.

    Never generated (ngspice quirks, DISC-004): a prefix operator after a binary operator,
    consecutive prefix operators, ternaries that are not parenthesised.
    """
    n_operands = 1 if depth > 1 else rng.choice([1, 1, 2, 2, 3])
    out = []
    for i in range(n_operands):
        prefix = rng.choice(["-", "!"]) if i == 0 and rng.random() < 0.25 else ""
        out.append(prefix + _atom(rng, depth))
        if i < n_operands - 1:
            sp = rng.choice([" ", ""])
            out.append(f"{sp}{rng.choice(_BINARY_OPS)}{sp}")
    return "".join(out)


def main(count: int = 1500, seed: int = 20261107) -> None:
    rng = random.Random(seed)
    exprs = [e.strip() for e in CURATED_LIST if e.strip()]
    base = len(exprs)
    while len(exprs) < base + count:
        e = random_expr(rng)
        if len(e) <= 90:
            exprs.append(e)
    exprs = list(dict.fromkeys(exprs))
    values = evaluate(exprs)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "meta": {"simulator": tool_versions().get("ngspice"), "seed": seed, "count": len(exprs)},
        "cases": [{"expr": e, "value": v} for e, v in zip(exprs, values, strict=True)],
    }
    OUT.write_text(json.dumps(payload, indent=0) + "\n", encoding="utf-8", newline="\n")
    errors = sum(v is None for v in values)
    print(f"{len(exprs)} expressions ({errors} errors) -> {OUT}")


if __name__ == "__main__":
    main()
