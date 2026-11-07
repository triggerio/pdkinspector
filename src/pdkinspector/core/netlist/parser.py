# SPDX-License-Identifier: GPL-3.0-or-later
"""ngspice-dialect parser: logical lines -> dialect-neutral statements (FR-PARSE-01/02/05/06/07).

The parser is lenient (FR-PARSE-09): malformed or unsupported statements are reported through
:class:`~.diagnostics.Diagnostics` and skipped, parsing continues. Names and values are lower-cased;
file paths of ``.include`` / ``.lib`` keep their case.
"""

from __future__ import annotations

import hashlib
import re

from .diagnostics import Diagnostics, SourceLoc
from .ir import (
    FuncDef,
    IfBlock,
    Ignored,
    Include,
    Instance,
    LibDef,
    LibUse,
    ModelCard,
    Option,
    ParamDef,
    ParsedFile,
    Stmt,
    Subckt,
)
from .lexer import LogicalLine, logical_lines, split_assignments, split_tokens

# dot commands that carry no information for device inspection
_IGNORED = frozenset(
    {
        ".op", ".dc", ".ac", ".tran", ".noise", ".tf", ".sens", ".pz", ".disto", ".four",
        ".fourier", ".print", ".plot", ".probe", ".save", ".meas", ".measure", ".temp",
        ".nodeset", ".ic", ".width", ".global", ".title", ".csparam", ".savecurrents", ".endc",
        ".spice", ".data", ".enddata", ".hdl", ".osdi", ".pre_osdi", ".dcvars", ".step",
    }
)  # fmt: skip
_PROTECT = frozenset({".protect", ".prot", ".encrypt"})
_UNPROTECT = frozenset({".unprotect", ".unprot", ".decrypt"})
_FUNC_RE = re.compile(r"^\.func\s+(\w+)\s*\(([^)]*)\)\s*=?\s*(.*)$", re.IGNORECASE | re.DOTALL)


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


class _Frame:
    """An open block: ``.subckt``, ``.lib`` section or ``.if``."""

    __slots__ = ("body", "node")

    def __init__(self, node: Subckt | LibDef | IfBlock, body: list[Stmt]) -> None:
        self.node = node
        self.body = body


def parse_text(text: str, file: str, diags: Diagnostics, *, title: bool = False) -> ParsedFile:
    """Parse the text of one netlist file."""
    top: list[Stmt] = []
    stack: list[_Frame] = []
    result = ParsedFile(path=file, statements=top, size=len(text))
    in_control = False
    in_protect = False

    def body() -> list[Stmt]:
        return stack[-1].body if stack else top

    def close(kind: type, line: LogicalLine, keyword: str) -> None:
        if not stack or not isinstance(stack[-1].node, kind):
            diags.error("unbalanced-block", f"{keyword} without matching block", line.loc)
            return
        frame = stack.pop()
        body().append(frame.node)

    for line in logical_lines(text, file, title=title):
        s = line.text
        loc = line.loc
        if not s:
            continue
        head = s.split(None, 1)[0].lower()
        if in_control:
            if head == ".endc":
                in_control = False
            continue
        if in_protect:
            if head in _UNPROTECT:
                in_protect = False
            continue
        if s[0] == ".":
            rest = s[len(head) :].strip()
            if head in _PROTECT:
                in_protect = True
                result.encrypted = True
                diags.warning("encrypted-block", "protected/encrypted block skipped", loc)
            elif head == ".control":
                in_control = True
            elif head == ".end":
                break
            elif head in (".param", ".params"):
                _param(rest, loc, body(), diags)
            elif head == ".func":
                m = _FUNC_RE.match(s)
                if m is None:
                    diags.error("bad-func", f"cannot parse {s!r}", loc)
                else:
                    names = tuple(p.strip().lower() for p in m.group(2).split(",") if p.strip())
                    body().append(FuncDef(m.group(1).lower(), names, m.group(3).strip(), loc))
            elif head == ".model":
                _model(s, loc, body(), diags)
            elif head == ".subckt":
                _subckt(rest, loc, stack, diags)
            elif head == ".ends":
                close(Subckt, line, ".ends")
            elif head == ".lib":
                _lib(rest, loc, stack, body(), diags)
            elif head == ".endl":
                close(LibDef, line, ".endl")
            elif head in (".include", ".inc"):
                body().append(Include(_unquote(rest), loc))
            elif head == ".if":
                node = IfBlock([(rest, [])], loc)
                stack.append(_Frame(node, node.branches[0][1]))
            elif head in (".elseif", ".elsif", ".else"):
                if not stack or not isinstance(stack[-1].node, IfBlock):
                    diags.error("unbalanced-block", f"{head} without .if", loc)
                else:
                    node = stack[-1].node
                    new_body: list[Stmt] = []
                    node.branches.append((None if head == ".else" else rest, new_body))
                    stack[-1].body = new_body
            elif head == ".endif":
                close(IfBlock, line, ".endif")
            elif head in (".option", ".options", ".opt"):
                positional, assigns = split_assignments(split_tokens(rest.lower()))
                body().append(Option(tuple([(p, "") for p in positional] + assigns), loc))
            elif head in _IGNORED:
                body().append(Ignored(head, loc))
            else:
                diags.info("unsupported-dot-command", f"{head} ignored", loc)
                body().append(Ignored(head, loc))
        elif s[0].isalpha():
            _instance(s, loc, body(), diags)
        else:
            diags.error("bad-statement", f"cannot parse {s[:60]!r}", loc)

    while stack:
        frame = stack.pop()
        diags.error("unterminated-block", f"{type(frame.node).__name__} not closed", frame.node.loc)
        body().append(frame.node)
    for stmt in top:
        if isinstance(stmt, LibDef):
            result.sections[stmt.name] = stmt
    result.sha256 = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()
    return result


def _param(rest: str, loc: SourceLoc, out: list[Stmt], diags: Diagnostics) -> None:
    positional, assigns = split_assignments(split_tokens(rest.lower()))
    for tok in positional:
        diags.error("bad-param", f".param: {tok!r} is not an assignment", loc)
    for name, expr in assigns:
        out.append(ParamDef(name, expr, loc))


def _model(s: str, loc: SourceLoc, out: list[Stmt], diags: Diagnostics) -> None:
    parts = s.split(None, 3)
    if len(parts) < 3:
        diags.error("bad-model", f"cannot parse {s[:60]!r}", loc)
        return
    name = parts[1].lower()
    mtype = parts[2].lower()
    raw = parts[3].lower() if len(parts) > 3 else ""
    if "(" in mtype:  # ".model name nmos(level=1 ...)"
        mtype, _, tail = mtype.partition("(")
        raw = "(" + tail + " " + raw
    out.append(ModelCard(name, mtype, raw, loc))


def _subckt(rest: str, loc: SourceLoc, stack: list[_Frame], diags: Diagnostics) -> None:
    tokens = [t for t in split_tokens(rest.lower()) if t != "params:"]
    tokens = [t[:-7] if t.endswith("params:") else t for t in tokens]
    positional, assigns = split_assignments(tokens)
    if not positional:
        diags.error("bad-subckt", ".subckt without a name", loc)
        positional = ["<anonymous>"]
    node = Subckt(positional[0], tuple(positional[1:]), tuple(assigns), [], loc)
    stack.append(_Frame(node, node.body))


def _lib(
    rest: str, loc: SourceLoc, stack: list[_Frame], out: list[Stmt], diags: Diagnostics
) -> None:
    tokens = split_tokens(rest)
    if len(tokens) == 1:
        node = LibDef(tokens[0].lower(), [], loc)
        stack.append(_Frame(node, node.body))
    elif len(tokens) == 2:
        out.append(LibUse(_unquote(tokens[0]), tokens[1].lower(), loc))
    else:
        diags.error("bad-lib", f".lib needs 'section' or 'file section', got {rest!r}", loc)


def _instance(s: str, loc: SourceLoc, out: list[Stmt], diags: Diagnostics) -> None:
    positional, assigns = split_assignments(split_tokens(s.lower()))
    if not positional:
        diags.error("bad-instance", f"cannot parse {s[:60]!r}", loc)
        return
    out.append(Instance(positional[0], tuple(positional[1:]), tuple(assigns), loc))
