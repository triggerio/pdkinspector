# SPDX-License-Identifier: GPL-3.0-or-later
"""Library resolution: ``.include`` / ``.lib file section`` into a :class:`Deck` (FR-PARSE-02).

A deck is the dialect-neutral result of reading an entry file with all includes and the selected
library sections inlined. Global parameters, functions, models, subcircuits and options are
indexed; nothing is evaluated here (see :mod:`.elaborate`).

Path rules (as ngspice): relative paths are tried relative to the including file, then relative to
the extra search directories; ``$VAR``, ``${VAR}`` and ``%VAR%`` are expanded from the ``variables``
given to the loader and then from the environment. Include cycles are detected.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path

from .diagnostics import Diagnostics, SourceLoc
from .expr import ExprError, evaluate_text
from .ir import (
    FuncDef,
    IfBlock,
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
from .parser import parse_text

_VAR_RE = re.compile(r"\$\{(\w+)\}|\$(\w+)|%(\w+)%")
_BIN_RE = re.compile(r"^(.*)\.(\d+)$")


@dataclass
class FileRecord:
    path: str
    size: int
    sha256: str


@dataclass
class Deck:
    """Parsed entry file with includes and selected library sections inlined."""

    entry: str = ""
    section: str | None = None
    diagnostics: Diagnostics = field(default_factory=Diagnostics)
    params: dict[str, ParamDef] = field(default_factory=dict)
    funcs: dict[str, FuncDef] = field(default_factory=dict)
    subckts: dict[str, Subckt] = field(default_factory=dict)
    models: dict[str, ModelCard] = field(default_factory=dict)
    instances: list[Instance] = field(default_factory=list)
    options: dict[str, str] = field(default_factory=dict)
    files: list[FileRecord] = field(default_factory=list)
    encrypted_files: list[str] = field(default_factory=list)
    bins: dict[str, list[ModelCard]] = field(default_factory=dict)

    def add_model(self, card: ModelCard) -> None:
        self.models[card.name] = card
        m = _BIN_RE.match(card.name)
        if m:
            self.bins.setdefault(m.group(1), []).append(card)

    def toplevel_subckts(self) -> list[str]:
        """Subcircuits that no other subcircuit instantiates (device candidates, plan §4.9)."""
        used: set[str] = set()

        def walk(body: list[Stmt]) -> None:
            for st in body:
                if isinstance(st, Instance) and st.letter == "x" and st.positional:
                    used.add(st.positional[-1])
                elif isinstance(st, IfBlock):
                    for _, b in st.branches:
                        walk(b)
                elif isinstance(st, Subckt):
                    walk(st.body)

        for sub in self.subckts.values():
            walk(sub.body)
        return [n for n in self.subckts if n not in used]

    def scale(self) -> float:
        """Value of ``.option scale`` (1 if unset or not a number)."""
        raw = self.options.get("scale")
        if raw is None:
            return 1.0
        try:
            return float(evaluate_text(raw))
        except ExprError:
            return 1.0


class DeckLoader:
    def __init__(
        self,
        *,
        variables: Mapping[str, str] | None = None,
        search_dirs: Sequence[str | Path] = (),
        diagnostics: Diagnostics | None = None,
        cache: dict[str, ParsedFile] | None = None,
    ) -> None:
        self.variables = dict(variables or {})
        self.search_dirs = [Path(d) for d in search_dirs]
        self.diags = diagnostics or Diagnostics()
        self.cache: dict[str, ParsedFile] = cache if cache is not None else {}
        self.deck = Deck(diagnostics=self.diags)
        self._active: list[str] = []
        self._seen_files: set[str] = set()

    # --- files ------------------------------------------------------------------------------
    def _expand(self, raw: str) -> str:
        def sub(m: re.Match[str]) -> str:
            name = next(g for g in m.groups() if g)
            return self.variables.get(name, os.environ.get(name, m.group(0)))

        return _VAR_RE.sub(sub, raw)

    def resolve(self, raw: str, from_file: str) -> Path | None:
        s = self._expand(raw.strip())
        p = Path(s)
        candidates = [p] if p.is_absolute() else [Path(from_file).parent / p]
        if not p.is_absolute():
            candidates += [d / p for d in self.search_dirs] + [Path.cwd() / p]
        for c in candidates:
            if c.is_file():
                return c.resolve()
        return None

    def parse_file(self, path: Path, *, title: bool = False) -> ParsedFile:
        key = str(path)
        pf = self.cache.get(key)
        if pf is None:
            text = path.read_text(encoding="utf-8", errors="replace")
            pf = parse_text(text, key, self.diags, title=title)
            self.cache[key] = pf
        if key not in self._seen_files:
            self._seen_files.add(key)
            self.deck.files.append(FileRecord(key, pf.size, pf.sha256))
            if pf.encrypted:
                self.deck.encrypted_files.append(key)
        return pf

    # --- loading ----------------------------------------------------------------------------
    def load(
        self,
        path: str | Path,
        section: str | None = None,
        *,
        title: bool = True,
        preamble: Sequence[str | Path] = (),
        defines: Mapping[str, str | float] | None = None,
    ) -> Deck:
        """Load ``path``. With ``section`` the file is a library and that section is selected
        (equivalent to ``.lib path section``); otherwise it is a deck whose first line is a title.

        ``defines`` are global ``.param`` values and ``preamble`` files are included first, before
        the entry (PDKs such as gf180mcu expect the user's ``design.ngspice`` this way).
        """
        p = Path(path).resolve()
        self.deck.entry = str(p)
        self.deck.section = section
        for name, value in (defines or {}).items():
            text = repr(value) if isinstance(value, float) else str(value)
            self.deck.params[name.lower()] = ParamDef(name.lower(), text, SourceLoc("<defines>", 0))
        for pre in preamble:
            self._include(Include(str(pre), SourceLoc("<preamble>", 0)), str(p))
        if not p.is_file():
            self.diags.error("missing-file", f"entry file not found: {p}", SourceLoc(str(p), 0))
            return self.deck
        if section is not None:
            self._use_section(p, section.lower(), SourceLoc(str(p), 0))
        else:
            pf = self.parse_file(p, title=title)
            self._active.append(str(p))
            self._process(pf.statements, str(p))
            self._active.pop()
        return self.deck

    def add_section(self, path: str | Path, section: str) -> None:
        """Select one more library section of ``path`` (``.lib path section``)."""
        self._use_section(Path(path).resolve(), section.lower(), SourceLoc(str(path), 0))

    def load_text(self, text: str, name: str = "<memory>", *, title: bool = False) -> Deck:
        pf = parse_text(text, name, self.diags, title=title)
        self.deck.entry = name
        self._process(pf.statements, str(Path.cwd() / name))
        return self.deck

    def _use_section(self, path: Path, section: str, loc: SourceLoc) -> None:
        pf = self.parse_file(path)
        lib = pf.sections.get(section)
        if lib is None:
            known = ", ".join(sorted(pf.sections)) or "none"
            self.diags.error(
                "missing-section", f"section {section!r} not in {path.name} (has: {known})", loc
            )
            return
        if str(path) + "#" + section in self._active:
            self.diags.error("include-cycle", f"library section {section} includes itself", loc)
            return
        self._active.append(str(path) + "#" + section)
        self._process(lib.body, str(path))
        self._active.pop()

    def _process(self, stmts: list[Stmt], from_file: str) -> None:
        deck = self.deck
        for st in stmts:
            if isinstance(st, ParamDef):
                old = deck.params.get(st.name)
                if old is not None and old.expr != st.expr:
                    self.diags.info(
                        "param-redefined",
                        f"parameter {st.name!r} redefined ({old.expr!r} at {old.loc} -> "
                        f"{st.expr!r})",
                        st.loc,
                    )
                deck.params[st.name] = st
            elif isinstance(st, ModelCard):
                deck.add_model(st)
            elif isinstance(st, Subckt):
                expanded = self._expand_body(st.body, from_file)
                deck.subckts[st.name] = replace(st, body=expanded) if expanded is not None else st
            elif isinstance(st, Instance):
                deck.instances.append(st)
            elif isinstance(st, FuncDef):
                deck.funcs[st.name] = st
            elif isinstance(st, Option):
                for name, value in st.items:
                    deck.options[name] = value
            elif isinstance(st, Include):
                self._include(st, from_file)
            elif isinstance(st, LibUse):
                target = self.resolve(st.path, from_file)
                if target is None:
                    self.diags.error("missing-file", f".lib file not found: {st.path}", st.loc)
                else:
                    self._use_section(target, st.section, st.loc)
            elif isinstance(st, IfBlock):
                self._global_if(st, from_file)
            elif isinstance(st, LibDef):
                continue  # definition only; selected through LibUse

    def _include(self, st: Include, from_file: str) -> None:
        target = self.resolve(st.path, from_file)
        if target is None:
            self.diags.error("missing-file", f".include file not found: {st.path}", st.loc)
            return
        if str(target) in self._active:
            self.diags.error("include-cycle", f"{target.name} includes itself", st.loc)
            return
        pf = self.parse_file(target)
        self._active.append(str(target))
        self._process(pf.statements, str(target))
        self._active.pop()

    def _expand_body(self, body: list[Stmt], from_file: str) -> list[Stmt] | None:
        """Inline ``.include`` / ``.lib`` inside a subcircuit body.

        Returns a new body, or ``None`` if there was nothing to inline (the cached parse result
        is shared between decks and must not be modified).
        """
        out: list[Stmt] = []
        changed = False
        for st in body:
            if isinstance(st, Include | LibUse):
                changed = True
                out.extend(self._included_statements(st, from_file))
            elif isinstance(st, IfBlock):
                branches = []
                any_changed = False
                for cond, b in st.branches:
                    nb = self._expand_body(b, from_file)
                    any_changed |= nb is not None
                    branches.append((cond, nb if nb is not None else b))
                if any_changed:
                    changed = True
                    out.append(IfBlock(branches, st.loc))
                else:
                    out.append(st)
            elif isinstance(st, Subckt):
                nested = self._expand_body(st.body, from_file)
                if nested is not None:
                    changed = True
                    out.append(replace(st, body=nested))
                else:
                    out.append(st)
            else:
                out.append(st)
        return out if changed else None

    def _included_statements(self, st: Include | LibUse, from_file: str) -> list[Stmt]:
        target = self.resolve(st.path, from_file)
        kind = ".include" if isinstance(st, Include) else ".lib"
        if target is None:
            self.diags.error("missing-file", f"{kind} file not found: {st.path}", st.loc)
            return []
        pf = self.parse_file(target)
        if isinstance(st, LibUse):
            lib = pf.sections.get(st.section)
            if lib is None:
                self.diags.error("missing-section", f"section {st.section!r} not found", st.loc)
                return []
            stmts = lib.body
            key = f"{target}#{st.section}"
        else:
            stmts = pf.statements
            key = str(target)
        if key in self._active:
            self.diags.error("include-cycle", f"{target.name} includes itself", st.loc)
            return []
        self._active.append(key)
        try:
            nested = self._expand_body(stmts, str(target))
        finally:
            self._active.pop()
        return list(nested if nested is not None else stmts)

    def _global_if(self, st: IfBlock, from_file: str) -> None:
        env = {name: pd.expr for name, pd in self.deck.params.items()}

        def lookup(name: str) -> float:
            if name not in env:
                raise ExprError(f"undefined parameter {name!r}")
            v = evaluate_text(env.pop(name), lookup)
            env[name] = str(v)
            return float(v)

        for cond, body in st.branches:
            if cond is None:
                self._process(body, from_file)
                return
            try:
                taken = float(evaluate_text(cond, lookup)) != 0
            except ExprError as exc:
                self.diags.error("bad-condition", f".if {cond!r}: {exc}", st.loc)
                return
            if taken:
                self._process(body, from_file)
                return


def load_deck(
    path: str | Path,
    section: str | None = None,
    *,
    variables: Mapping[str, str] | None = None,
    search_dirs: Sequence[str | Path] = (),
    cache: dict[str, ParsedFile] | None = None,
    diagnostics: Diagnostics | None = None,
    preamble: Sequence[str | Path] = (),
    defines: Mapping[str, str | float] | None = None,
) -> Deck:
    """Load a deck or a library section; see :meth:`DeckLoader.load`."""
    loader = DeckLoader(
        variables=variables, search_dirs=search_dirs, cache=cache, diagnostics=diagnostics
    )
    return loader.load(path, section, preamble=preamble, defines=defines)
