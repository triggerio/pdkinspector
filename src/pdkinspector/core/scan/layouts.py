# SPDX-License-Identifier: GPL-3.0-or-later
"""PDK layout detection and entry-point proposal (FR-SCAN-06).

From the scanned files this finds *entry points*: files that a simulation would load first.

* **Corner libraries**: files that define ``.lib <section>`` blocks which no other file calls
  with ``.lib <file> <section>``; their root sections are the process corners (sky130's
  ``sky130.lib.spice`` with ``tt ss ff …``, IHP's ``cornerMOSlv.lib``, gf180mcu's
  ``sm141064.ngspice``). Sections that other files call are helpers.
* **Plain files**: files with ``.model``/``.subckt`` that no other scanned file includes.

Known PDKs add a preamble, nominal switch values and section dependencies from
:mod:`pdkinspector.core.catalog.hints`. Detection reads the files with regular expressions only (no
parsing), so it is fast enough for NFR-02 (IHP model folder < 5 s).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..catalog.hints import PdkHint, hint_for
from .scanner import ScannedFile, ScanResult

_LIB_LINE = re.compile(r"^[ \t]*\.lib[ \t]+(.+?)[ \t]*(?:[;$].*)?$", re.IGNORECASE | re.MULTILINE)
_INC_LINE = re.compile(r"^[ \t]*\.(?:include|inc)[ \t]+(.+?)[ \t]*(?:[;$].*)?$", re.I | re.M)
_CONTENT = re.compile(r"^[ \t]*\.(?:model|subckt)\b", re.IGNORECASE | re.MULTILINE)


def _unquote(s: str) -> str:
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in "'\"":
        return s[1:-1]
    return s


def _split_args(arg: str) -> list[str]:
    """Split ``'file name' section`` into tokens, keeping quoted paths whole."""
    out: list[str] = []
    for m in re.finditer(r"""'[^']*'|"[^"]*"|\S+""", arg):
        out.append(m.group())
    return out


@dataclass
class FileFacts:
    path: Path
    sections: list[str] = field(default_factory=list)  # .lib definitions (lower case)
    calls: list[tuple[str, str]] = field(default_factory=list)  # (file basename, section)
    includes: list[str] = field(default_factory=list)  # basenames of included files
    has_devices: bool = False  # .model / .subckt


def read_facts(f: ScannedFile) -> FileFacts:
    facts = FileFacts(f.path)
    try:
        text = f.path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return facts
    for m in _LIB_LINE.finditer(text):
        args = _split_args(m.group(1))
        if len(args) == 1:
            facts.sections.append(args[0].lower())
        elif len(args) == 2:
            facts.calls.append((Path(_unquote(args[0]).replace("\\", "/")).name, args[1].lower()))
    for m in _INC_LINE.finditer(text):
        args = _split_args(m.group(1))
        if args:
            facts.includes.append(Path(_unquote(args[0]).replace("\\", "/")).name)
    facts.sections = list(dict.fromkeys(facts.sections))  # a section may be defined twice
    facts.has_devices = bool(_CONTENT.search(text))
    return facts


@dataclass
class EntryPoint:
    """A file to load first, with the corner sections it offers and how to load it."""

    path: Path
    kind: str  # "corner-library" or "include-file"
    sections: list[str] = field(default_factory=list)  # root sections = corners
    nominal: str | None = None  # the nominal corner among ``sections``
    preamble: list[Path] = field(default_factory=list)
    defines: dict[str, float | str] = field(default_factory=dict)
    depends: dict[str, list[tuple[Path, str]]] = field(default_factory=dict)
    pdk: str | None = None
    statistical: list[str] = field(default_factory=list)  # sections that are MC/mismatch variants
    corner_list: list[str] = field(default_factory=list)  # explicit corners from a hint
    class_overrides: dict[str, str] = field(default_factory=dict)  # device -> class (hint)
    addons: list[str] = field(default_factory=list)  # section templates, {c} = corner
    addon_alias: dict[str, str] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def addons_for(self, corner: str) -> list[str]:
        """Device-family sections that belong to ``corner`` (only those that exist)."""
        c = self.addon_alias.get(corner, corner)
        names = [t.replace("{c}", c) for t in self.addons]
        return [n for n in names if n in self.sections]

    @property
    def corners(self) -> list[str]:
        """Process corners: the hint's list, else root sections that are not statistical."""
        if self.corner_list:
            return [s for s in self.sections if s in self.corner_list]
        return [s for s in self.sections if s not in self.statistical]


def pick_nominal(sections: list[str], hint: PdkHint | None) -> str | None:
    """The nominal corner: hint, else ``tt``/``typ``/``typical``, else the first section."""
    if hint is not None:
        for name in hint.nominal:
            if name in sections:
                return name
    for name in ("tt", "typ", "typical", "nom", "nominal"):
        if name in sections:
            return name
    for s in sections:
        if re.search(r"(^|_)(tt|typ|typical)$", s):
            return s
    return sections[0] if sections else None


def detect_entries(scan: ScanResult, extra_hints: tuple[PdkHint, ...] = ()) -> list[EntryPoint]:
    """Entry points of a scanned folder, corner libraries first.

    Files that another scanned file calls (``.lib file section``) or includes are parts of a
    library, not entries. Plain model files nobody includes are entries only if they sit next to a
    corner library or if the folder has no corner library at all.
    """
    facts = {f.path: read_facts(f) for f in scan.of_kind("netlist")}
    called = {(f.lower(), s) for fc in facts.values() for f, s in fc.calls}
    referenced = {f.lower() for fc in facts.values() for f, _ in fc.calls}
    referenced |= {inc.lower() for fc in facts.values() for inc in fc.includes}
    libs: list[EntryPoint] = []
    plain: list[EntryPoint] = []
    for path, fc in facts.items():
        if path.name.lower() in referenced:
            continue
        roots = [s for s in fc.sections if (path.name.lower(), s) not in called]
        if roots:
            libs.append(_entry(path, "corner-library", roots, extra_hints))
        elif fc.has_devices and not fc.sections:
            plain.append(_entry(path, "include-file", [], extra_hints))
    lib_dirs = {e.path.parent for e in libs}
    keep = [e for e in plain if not libs or e.path.parent in lib_dirs]
    entries = sorted(libs, key=lambda e: str(e.path)) + sorted(keep, key=lambda e: str(e.path))
    return entries


def _entry(path: Path, kind: str, roots: list[str], extra_hints: tuple[PdkHint, ...]) -> EntryPoint:
    hint = hint_for(path, extra_hints)
    ep = EntryPoint(path, kind, roots, pdk=hint.name if hint else None)
    if hint is not None:
        ep.nominal = pick_nominal(roots, hint)
        ep.preamble = [path.parent / p for p in hint.preamble if (path.parent / p).is_file()]
        ep.defines = dict(hint.defines)
        ep.depends = {
            sec: [(path.parent / f, s) for f, s in deps] for sec, deps in hint.depends.items()
        }
        ep.statistical = [s for s in roots if hint.is_statistical(s)]
        ep.corner_list = list(hint.corners)
        ep.class_overrides = dict(hint.classes)
        ep.addons = list(hint.addons)
        ep.addon_alias = dict(hint.addon_alias)
        missing = [p for p in hint.preamble if not (path.parent / p).is_file()]
        if missing:
            ep.notes.append(f"preamble file(s) not found: {', '.join(missing)}")
    else:
        ep.nominal = pick_nominal(roots, None)
        if kind == "corner-library":
            ep.notes.append("unknown PDK layout: entry point derived from .lib sections")
    return ep
