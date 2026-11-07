# SPDX-License-Identifier: GPL-3.0-or-later
"""Netlist lexer: logical lines and tokens with source positions (FR-PARSE-01).

``logical_lines`` joins ``+`` continuation lines, drops comment lines (``*`` at the start of a
line, also between continuation lines) and trailing comments (``;``, `` $``, ``//``) outside quotes
and braces. ``split_tokens`` cuts a logical line into whitespace-separated tokens, keeping quoted
strings, ``{...}`` and ``(...)`` groups intact and isolating ``=`` of assignments.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from .diagnostics import SourceLoc


@dataclass(frozen=True, slots=True)
class LogicalLine:
    text: str
    loc: SourceLoc


def strip_comment(s: str) -> str:
    """Remove a trailing ``;``, `` $`` or ``//`` comment that is not inside quotes or braces."""
    if ";" not in s and "$" not in s and "//" not in s:
        return s
    quote = ""
    depth = 0
    n = len(s)
    for i, ch in enumerate(s):
        if quote:
            if ch == quote:
                quote = ""
            continue
        if ch in "'\"":
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            if ch == ";":
                return s[:i]
            if ch == "$" and (i == 0 or s[i - 1].isspace()):
                return s[:i]
            if ch == "/" and i + 1 < n and s[i + 1] == "/":
                return s[:i]
    return s


def logical_lines(text: str, file: str, *, title: bool = False) -> Iterator[LogicalLine]:
    """Yield logical lines of ``text``; with ``title`` the first line (SPICE title) is dropped."""
    current: list[str] = []
    start = 0
    first = True
    for lineno, raw in enumerate(text.splitlines(), start=1):
        if first and title:
            first = False
            continue
        first = False
        s = raw.strip()
        if not s or s[0] == "*":
            continue
        if s[0] == "+":
            if current:
                current.append(strip_comment(s[1:]).strip())
            continue
        if current:
            yield LogicalLine(" ".join(p for p in current if p), SourceLoc(file, start))
        current = [strip_comment(s).strip()]
        start = lineno
    if current:
        yield LogicalLine(" ".join(p for p in current if p), SourceLoc(file, start))


_PLAIN = frozenset("'\"{}()[]<>!")
_OPEN = {"(": ")", "{": "}", "[": "]"}
_CLOSE = frozenset(_OPEN.values())


def split_tokens(s: str) -> list[str]:
    """Split ``s`` into tokens; ``=`` at depth 0 (not part of ``== != <= >=``) is its own token."""
    if _PLAIN.isdisjoint(s):  # fast path: no quotes, groups or comparison operators
        return s.replace("=", " = ").split()
    tokens: list[str] = []
    cur: list[str] = []
    quote = ""
    depth = 0
    n = len(s)
    i = 0
    while i < n:
        ch = s[i]
        if quote:
            cur.append(ch)
            if ch == quote:
                quote = ""
        elif ch in "'\"":
            quote = ch
            cur.append(ch)
        elif ch in _OPEN:
            depth += 1
            cur.append(ch)
        elif ch in _CLOSE:
            depth = max(0, depth - 1)
            cur.append(ch)
        elif depth == 0 and ch.isspace():
            if cur:
                tokens.append("".join(cur))
                cur = []
        elif depth == 0 and ch == "=":
            prev = s[i - 1] if i else " "
            nxt = s[i + 1] if i + 1 < n else " "
            if prev in "=!<>" or nxt == "=":
                cur.append(ch)
                if nxt == "=":
                    cur.append("=")
                    i += 1
            else:
                if cur:
                    tokens.append("".join(cur))
                    cur = []
                tokens.append("=")
        else:
            cur.append(ch)
        i += 1
    if cur:
        tokens.append("".join(cur))
    return tokens


def split_assignments(tokens: list[str]) -> tuple[list[str], list[tuple[str, str]]]:
    """Separate leading positional tokens from ``name = value`` assignments.

    A value extends up to the next ``name =`` pair, so unquoted expressions with blanks work
    (``.param a = b + c d = 3``). Names are lower-cased, values keep their text.
    """
    positional: list[str] = []
    assigns: list[tuple[str, str]] = []
    n = len(tokens)
    # indices i where tokens[i] is a name followed by "="
    starts = [i for i in range(n - 1) if tokens[i + 1] == "=" and tokens[i] != "="]
    if not starts:
        return [t for t in tokens if t != "="], assigns
    positional = [t for t in tokens[: starts[0]] if t != "="]
    for k, i in enumerate(starts):
        end = starts[k + 1] if k + 1 < len(starts) else n
        assigns.append((tokens[i].lower(), " ".join(tokens[i + 2 : end])))
    return positional, assigns
