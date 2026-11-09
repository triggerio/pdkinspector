# SPDX-License-Identifier: GPL-3.0-or-later
"""Open PDK folders (FR-WS, decision D-8): several folders side by side, each with a short name.

* :class:`PdkFolder` is one scanned folder with one session per corner library, keyed by the
  library's path relative to the folder (:func:`load_folder`);
* :class:`Workspace` holds the open folders and which folder is a *version* of which (two
  releases of one PDK; their libraries and devices are paired by name, :mod:`.versions`);
* :func:`find_counterpart` finds the device of another folder that corresponds to a device:
  the same name in the paired library for a version; otherwise the same name if it exists,
  else the best match of the same class (polarity, nominal supply, name);
* :func:`map_corner` finds the corner of a library that corresponds to a corner name
  (``tt`` ↔ ``mos_tt`` ↔ ``typical``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .session import Session

Progress = Callable[[float, str], None]


# --- folders ---------------------------------------------------------------------------------
def library_key(root: Path, path: Path) -> str:
    """``path`` relative to ``root`` (POSIX form), or the absolute path if it is outside."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).resolve().as_posix()


@dataclass
class PdkFolder:
    """One PDK folder: its root and one session per corner library (nominal corner)."""

    root: Path
    sessions: dict[str, Session]  # library key (path relative to ``root``) -> session
    label: str = ""
    scan: Any = field(default=None, repr=False)  # the scan result (file count for the GUI)
    _corners: dict[tuple[str, str], Session] = field(default_factory=dict, repr=False)

    @classmethod
    def from_sessions(
        cls, root: str | Path, sessions: Iterable[Session], label: str = ""
    ) -> PdkFolder:
        root = Path(root)
        return cls(root, {library_key(root, s.entry.path): s for s in sessions}, label)

    @property
    def name(self) -> str:
        return self.label or self.root.name

    def key_of(self, session: Session) -> str:
        return library_key(self.root, session.entry.path)

    def session(self, key: str, corner: str | None = None) -> Session | None:
        """The session of library ``key`` at ``corner`` (nominal if ``None``); ``None`` if the
        library or the corner does not exist in this folder."""
        base = self.sessions.get(key)
        if base is None:
            return None
        if corner is None or corner == base.corner:
            return base
        if corner not in base.entry.sections:
            return None
        s = self._corners.get((key, corner))
        if s is None:
            s = self._corners[(key, corner)] = base.with_corner(corner)
        return s

    def libraries_with(self, device: str) -> list[str]:
        """Keys of the libraries that list ``device``."""
        return [k for k, s in self.sessions.items() if device in s.catalog.devices]

    def device_count(self) -> int:
        return sum(len(s.catalog.listed()) for s in self.sessions.values())


def load_folder(
    root: str | Path,
    osdi_dir: str | Path,
    *,
    label: str = "",
    progress: Progress | None = None,
    cancel: Any = None,
    scan_cache: Any = None,
) -> PdkFolder:
    """Scan ``root`` and build the catalogue of every corner library."""
    from .scan.layouts import detect_entries
    from .scan.scanner import ScanLimits, scan_folder

    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"{root}: no such folder")
    if progress is not None:
        progress(0.0, f"scanning {root.name} ...")
    res = scan_folder(root, ScanLimits(), cancel=cancel, cache=scan_cache)
    entries = [e for e in detect_entries(res) if e.kind == "corner-library"]
    cache: dict = {}
    sessions: list[Session] = []
    for k, e in enumerate(entries):
        _check(cancel)
        if progress is not None:
            progress(0.1 + 0.9 * k / max(len(entries), 1), f"reading {e.path.name} ...")
        s = Session(e, osdi_dir=osdi_dir, parse_cache=cache)
        _ = s.catalog
        sessions.append(s)
    folder = PdkFolder.from_sessions(root, sessions, label)
    folder.scan = res
    return folder


def _check(cancel: Any) -> None:
    if cancel is not None and getattr(cancel, "cancelled", False):
        from .testbench.framework import Cancelled

        raise Cancelled


def pair_libraries(a: PdkFolder, b: PdkFolder) -> list[tuple[str | None, str | None]]:
    """``(key in A, key in B)`` per library; ``None`` on the side that lacks it.

    Libraries are paired by relative path, then by file name when that is unique on both sides,
    then a single leftover library on each side is paired with the other."""
    pairs: list[tuple[str | None, str | None]] = [(k, k) for k in a.sessions if k in b.sessions]
    left_a = [k for k in a.sessions if k not in b.sessions]
    left_b = [k for k in b.sessions if k not in a.sessions]
    for ka in list(left_a):
        name = Path(ka).name
        same_a = [k for k in left_a if Path(k).name == name]
        same_b = [k for k in left_b if Path(k).name == name]
        if len(same_a) == 1 and len(same_b) == 1:
            pairs.append((ka, same_b[0]))
            left_a.remove(ka)
            left_b.remove(same_b[0])
    if len(left_a) == 1 and len(left_b) == 1:
        pairs.append((left_a.pop(), left_b.pop()))
    pairs += [(k, None) for k in left_a]
    pairs += [(None, k) for k in left_b]
    return pairs


def counterpart(a: PdkFolder, b: PdkFolder, key_a: str) -> str | None:
    """The library of B that corresponds to library ``key_a`` of A."""
    for ka, kb in pair_libraries(a, b):
        if ka == key_a:
            return kb
    return None


def looks_like_version(a: PdkFolder, b: PdkFolder) -> bool:
    """Whether ``b`` is probably another release of ``a``: most libraries pair up and most
    device names of A exist in B."""
    if not a.sessions or not b.sessions:
        return False
    pairs = pair_libraries(a, b)
    paired = sum(1 for ka, kb in pairs if ka and kb)
    if paired < 0.5 * max(len(a.sessions), len(b.sessions)):
        return False
    names_a = {d.name for s in a.sessions.values() for d in s.catalog.listed()}
    names_b = {d.name for s in b.sessions.values() for d in s.catalog.listed()}
    return bool(names_a) and len(names_a & names_b) >= 0.5 * len(names_a)


# --- workspace -------------------------------------------------------------------------------
@dataclass
class Workspace:
    """The open folders by name (in the order they were opened) and the version relation."""

    folders: dict[str, PdkFolder] = field(default_factory=dict)
    #: candidate folder -> baseline folder (``B`` is a version of ``A``)
    version_of: dict[str, str] = field(default_factory=dict)
    #: user's choice of counterpart: (folder, device, other folder) -> (library key, device)
    matches: dict[tuple[str, str, str], tuple[str, str]] = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.folders)

    def unique_name(self, base: str) -> str:
        base = base or "pdk"
        name, k = base, 2
        while name in self.folders:
            name, k = f"{base}-{k}", k + 1
        return name

    def add(self, folder: PdkFolder, name: str | None = None) -> str:
        """Add ``folder`` (replacing an open folder with the same root); returns its name:
        ``name``, else the folder's label, else its directory name (made unique)."""
        for old, f in list(self.folders.items()):
            if Path(f.root).resolve() == Path(folder.root).resolve():
                self.folders[old] = folder
                folder.label = old
                return old
        name = self.unique_name(name or folder.label or Path(folder.root).name)
        folder.label = name
        self.folders[name] = folder
        return name

    def remove(self, name: str) -> None:
        self.folders.pop(name, None)
        self.version_of = {
            b: a for b, a in self.version_of.items() if name not in (a, b) and b in self.folders
        }
        self.matches = {k: v for k, v in self.matches.items() if name not in (k[0], k[2])}

    def folder(self, name: str) -> PdkFolder:
        return self.folders[name]

    def set_version(self, candidate: str, baseline: str | None) -> None:
        """Mark ``candidate`` as a version of ``baseline`` (``None`` removes the mark)."""
        if baseline is None or baseline == candidate:
            self.version_of.pop(candidate, None)
        else:
            self.version_of[candidate] = baseline
            self.version_of.pop(baseline, None)

    def are_versions(self, a: str, b: str) -> bool:
        return self.version_of.get(a) == b or self.version_of.get(b) == a

    def version_pair(self) -> tuple[str, str] | None:
        """(baseline, candidate) of the first version relation, if any."""
        for b, a in self.version_of.items():
            if a in self.folders and b in self.folders:
                return a, b
        return None

    def locate(self, session: Session) -> tuple[str, str] | None:
        """(folder name, library key) of a session of an open folder."""
        for name, f in self.folders.items():
            key = f.key_of(session)
            if key in f.sessions:
                return name, key
        return None


# --- counterparts ------------------------------------------------------------------------------
_SYNONYMS = {"nfet": "nmos", "pfet": "pmos", "nch": "nmos", "pch": "pmos"}
_P_TOKENS = {"pmos", "pnp"}
#: words of variant devices (not the plain device of a class), with their penalty; sky130 calls
#: the PDK form of its plain MOSFETs "special_..." (the plain ones are internal helpers)
_SPECIAL = {
    "special": 0.25,
    **dict.fromkeys(
        ("esd", "dss", "asym", "cl", "nmoscl", "pmoscl", "rf", "lvt", "hvt", "mvt", "ulvt",
         "nvt", "zvt", "native", "iso", "hv", "lv", "latch"),
        0.5,
    ),
}  # fmt: skip
#: an internal helper subcircuit is a counterpart only if no listed device is as good
HELPER_PENALTY = 0.3
#: a fixed geometry in the name (sky130 rf_nfet_01v8_bm02w1p65l0p15)
_GEOMETRY_CODE = re.compile(r"w\d+p\d+l\d+p\d+")


def name_tokens(name: str) -> set[str]:
    """Words of a device name (``sky130_fd_pr__nfet_01v8`` → sky130 fd pr nmos 01v8)."""
    return {_SYNONYMS.get(t, t) for t in re.split(r"[^a-z0-9]+", name.lower()) if t}


def device_polarity(dev: Any) -> int:
    """-1 for p-type devices (by name or model type), +1 otherwise."""
    tokens = name_tokens(dev.name)
    if tokens & _P_TOKENS or any(t.startswith(("pmos", "pnp")) for t in tokens):
        return -1
    if any(mt.split("/")[0] in ("pmos", "pnp") for mt in getattr(dev, "model_types", [])):
        return -1
    return 1


def match_score(src: Any, dst: Any) -> float:
    """How well ``dst`` corresponds to ``src`` (same class assumed); larger is better."""
    from .testbench.framework import nominal_supply

    ta, tb = name_tokens(src.name), name_tokens(dst.name)
    score = 4.0 * len(ta & tb) / max(len(ta | tb), 1)
    va = nominal_supply(src.name, src.device_class)
    vb = nominal_supply(dst.name, dst.device_class)
    score -= abs(math.log(vb / va)) if va > 0 and vb > 0 else 0.0
    if device_polarity(src) != device_polarity(dst):
        score -= 100.0
    score -= sum(_SPECIAL.get(t, 0.0) for t in tb - ta)
    score -= 0.5 * sum(1 for t in tb - ta if _GEOMETRY_CODE.search(t))
    return score


def candidates(
    ws: Workspace, folder: str, key: str, device: str, other: str
) -> list[tuple[str, str, float]]:
    """``(library key, device, score)`` of the devices of folder ``other`` of the same class as
    ``device``, best first (the user's earlier choice first of all)."""
    src = ws.folders[folder].sessions[key].catalog.devices[device]
    out: list[tuple[str, str, float]] = []
    for k, s in ws.folders[other].sessions.items():
        # helpers too: sky130 wraps its plain MOSFETs (nfet_01v8 is a helper of special_...)
        for d in s.catalog.listed(show_helpers=True):
            if d.device_class != src.device_class:
                continue
            score = 1000.0 if d.name == src.name else match_score(src, d)
            out.append((k, d.name, score - (HELPER_PENALTY if d.helper else 0.0)))
    chosen = ws.matches.get((folder, device, other))
    out.sort(key=lambda t: (t[:2] != chosen, -t[2], t[1], t[0]))
    return out


def find_counterpart(
    ws: Workspace, folder: str, key: str, device: str, other: str
) -> tuple[tuple[str, str] | None, str]:
    """The device of folder ``other`` that corresponds to ``device`` of ``folder`` and a note
    that says why there is none (or how it was chosen).

    For two versions of a PDK it is the device of the same name in the paired library, and
    nothing else. Otherwise the user's choice, the same name, or the best match of the class."""
    if other == folder:
        return (key, device), ""
    a, b = ws.folders[folder], ws.folders[other]
    if ws.are_versions(folder, other):
        kb = counterpart(a, b, key)
        if kb is None:
            return None, f"{other}: the library {Path(key).name} is not in this version"
        if device not in b.sessions[kb].catalog.devices:
            return None, f"{other}: {device} is not in this version"
        return (kb, device), ""
    chosen = ws.matches.get((folder, device, other))
    if chosen is not None and chosen[0] in b.sessions:
        return chosen, ""
    kb = counterpart(a, b, key)
    if kb is not None and device in b.sessions[kb].catalog.devices:
        return (kb, device), ""
    found = candidates(ws, folder, key, device, other)
    if not found:
        cls = a.sessions[key].catalog.devices[device].device_class
        return None, f"{other}: no device of class {cls}"
    k, n, _ = found[0]
    return (k, n), f"{other}: {n} matched to {device} (class, polarity, supply, name)"


# --- corners -------------------------------------------------------------------------------
_CORNER_KINDS = (
    ("tt", {"tt", "typ", "typical", "nom", "nominal", "mid"}),
    ("ff", {"ff", "fast", "bcs", "best"}),
    ("ss", {"ss", "slow", "wcs", "worst"}),
    ("fs", {"fs", "fnsp"}),
    ("sf", {"sf", "snfp"}),
)


def corner_kind(name: str) -> str:
    tokens = set(re.split(r"[^a-z0-9]+", name.lower()))
    for kind, words in _CORNER_KINDS:
        if tokens & words:
            return kind
    return ""


def map_corner(wanted: str, session: Session, *, exact: bool = False) -> tuple[str | None, str]:
    """The corner of ``session``'s library that corresponds to ``wanted``, and a note when it
    is not the same name. ``exact``: only the same name (two versions of a PDK)."""
    sections = list(session.entry.corners or session.entry.sections)
    if wanted in session.entry.sections:
        return wanted, ""
    if exact:
        return None, f"no corner {wanted}"
    kind = corner_kind(wanted)
    if kind:
        same = [c for c in sections if corner_kind(c) == kind]
        if same:
            best = min(same, key=len)  # tt rather than tt_mm
            return best, f"corner {best} for {wanted}"
    return session.corner, f"no corner like {wanted}: nominal {session.corner}"


__all__ = [
    "PdkFolder",
    "Workspace",
    "candidates",
    "corner_kind",
    "counterpart",
    "device_polarity",
    "find_counterpart",
    "library_key",
    "load_folder",
    "looks_like_version",
    "map_corner",
    "match_score",
    "name_tokens",
    "pair_libraries",
]
