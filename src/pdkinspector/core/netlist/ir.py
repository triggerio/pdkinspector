# SPDX-License-Identifier: GPL-3.0-or-later
"""Dialect-neutral intermediate representation of a parsed netlist (decision D-2).

Everything after the parser (library resolution, elaboration, binning, model mapping) works only
on these classes. Expressions stay as text (``"{w*2}"``, ``"1u"``) and are parsed lazily by
:mod:`.expr`; names are lower-cased by the ngspice parser, file paths keep their case.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from .diagnostics import SourceLoc
from .lexer import split_assignments, split_tokens

Assigns = tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class ParamDef:
    """``.param name = expr``."""

    name: str
    expr: str
    loc: SourceLoc


@dataclass(frozen=True, slots=True)
class FuncDef:
    """``.func name(a,b) {expr}``."""

    name: str
    params: tuple[str, ...]
    body: str
    loc: SourceLoc


@dataclass(frozen=True)
class ModelCard:
    """``.model name type (param = value ...)``; the parameter list is split on first use."""

    name: str
    mtype: str
    raw: str
    loc: SourceLoc

    @cached_property
    def params(self) -> Assigns:
        text = self.raw.strip()
        if text.startswith("(") and text.endswith(")"):
            text = text[1:-1]
        positional, assigns = split_assignments(split_tokens(text))
        if positional:  # bare flags such as ``pj`` are kept with an empty value
            assigns = [(p.lower(), "") for p in positional] + assigns
        return tuple(assigns)

    def param_dict(self) -> dict[str, str]:
        return dict(self.params)


@dataclass(frozen=True, slots=True)
class Instance:
    """Device or subcircuit instance.

    ``positional`` holds all tokens before the first ``name=value`` pair: nodes followed by the
    model or subcircuit name (and, depending on the element, values such as the resistance).
    """

    name: str
    positional: tuple[str, ...]
    params: Assigns
    loc: SourceLoc

    @property
    def letter(self) -> str:
        return self.name[:1]


@dataclass(frozen=True, slots=True)
class Option:
    """``.option name=value ...`` (flags have an empty value)."""

    items: Assigns
    loc: SourceLoc


@dataclass(frozen=True, slots=True)
class Include:
    path: str
    loc: SourceLoc


@dataclass(frozen=True, slots=True)
class LibUse:
    """``.lib file section``: include one section of a library file."""

    path: str
    section: str
    loc: SourceLoc


@dataclass(slots=True)
class LibDef:
    """``.lib section ... .endl``: a library section (inactive unless selected by ``LibUse``)."""

    name: str
    body: list[Stmt]
    loc: SourceLoc


@dataclass(slots=True)
class Subckt:
    name: str
    ports: tuple[str, ...]
    defaults: Assigns
    body: list[Stmt]
    loc: SourceLoc


@dataclass(slots=True)
class IfBlock:
    """``.if / .elseif / .else / .endif``; ``cond`` is ``None`` for the ``.else`` branch."""

    branches: list[tuple[str | None, list[Stmt]]]
    loc: SourceLoc


@dataclass(frozen=True, slots=True)
class Ignored:
    """A recognised but irrelevant statement (analysis commands, ``.global``, ...)."""

    keyword: str
    loc: SourceLoc


Stmt = (
    ParamDef | FuncDef | ModelCard | Instance | Option | Include | LibUse | LibDef | Subckt
    | IfBlock | Ignored
)  # fmt: skip


@dataclass
class ParsedFile:
    """Result of parsing one file: top-level statements plus the library sections it defines."""

    path: str
    statements: list[Stmt]
    sections: dict[str, LibDef] = field(default_factory=dict)
    encrypted: bool = False
    size: int = 0
    sha256: str = ""
