# SPDX-License-Identifier: GPL-3.0-or-later
"""Folder scanner (FR-SCAN-01…07): find the netlist, Verilog-A and OSDI files of a PDK folder.

The walk is iterative and depth-limited; it never follows a directory twice (symbolic-link loops),
skips oversized and binary files, records every file it could not read together with the reason,
stops at a file limit, reports progress and can be cancelled. Candidate files are recognised by
extension and, for unknown extensions, by sniffing the first 64 kB for ``.model``, ``.subckt`` or
``.lib``. Sniff results are cached by (path, size, mtime), so a rescan of an unchanged folder does
not read the files again.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

MODEL_EXTENSIONS = frozenset(
    [".lib", ".spice", ".sp", ".spi", ".mod", ".ngspice", ".inc", ".cir", ".l", ".scs"]
)  # netlist-like
VA_EXTENSIONS = frozenset({".va", ".vams"})
OSDI_EXTENSIONS = frozenset({".osdi"})
# never worth sniffing: layout, images, archives, binaries, documentation, scripts
SKIP_EXTENSIONS = frozenset(
    [
        ".gds",
        ".oas",
        ".mag",
        ".ext",
        ".lef",
        ".def",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".svg",
        ".pdf",
        ".zip",
        ".gz",
        ".xz",
        ".bz2",
        ".tar",
        ".so",
        ".dll",
        ".exe",
        ".a",
        ".o",
        ".py",
        ".pyc",
        ".md",
        ".rst",
        ".html",
        ".htm",
        ".json",
        ".yaml",
        ".yml",
        ".csv",
        ".tcl",
        ".sh",
        ".bat",
        ".xml",
        ".git",
        ".v",
        ".vh",
        ".sv",
        ".vhd",
        ".lyp",
        ".lyt",
        ".drc",
        ".lvs",
        ".rul",
        ".ps",
        ".eps",
        ".tiff",
        ".bmp",
        ".ico",
        ".db",
        ".sqlite",
        ".log",
    ]
)
_SNIFF = re.compile(rb"^[ \t]*\.(model|subckt|lib)\b", re.IGNORECASE | re.MULTILINE)
SNIFF_BYTES = 64 * 1024
CACHE_VERSION = 1


@dataclass(frozen=True)
class ScanLimits:
    """Safety limits (FR-SCAN-02/04); all configurable."""

    max_depth: int = 3
    max_file_bytes: int = 50 * 1024 * 1024
    max_files: int = 20_000
    follow_symlinks: bool = True  # symlinked directories are followed, loops are detected

    def __post_init__(self) -> None:
        if not 0 <= self.max_depth <= 10:
            raise ValueError("max_depth must be between 0 and 10")


class CancelToken:
    """Thread-safe cancellation flag handed to long-running scans."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()


@dataclass(frozen=True)
class ScannedFile:
    path: Path
    size: int
    mtime_ns: int
    kind: str  # "netlist", "veriloga", "osdi"
    sniffed: bool = False  # recognised by content, not by extension


@dataclass(frozen=True)
class Skipped:
    path: Path
    reason: str  # "too-large", "binary", "permission", "symlink-loop", "unreadable", "limit"


@dataclass
class ScanResult:
    root: Path
    files: list[ScannedFile] = field(default_factory=list)
    skipped: list[Skipped] = field(default_factory=list)
    directories: int = 0
    cancelled: bool = False
    truncated: bool = False  # stopped at max_files
    seconds: float = 0.0
    cache_hits: int = 0

    def of_kind(self, kind: str) -> list[ScannedFile]:
        return [f for f in self.files if f.kind == kind]

    def reasons(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for s in self.skipped:
            out[s.reason] = out.get(s.reason, 0) + 1
        return out


class ScanCache:
    """Sniff results keyed by (path, size, mtime); optionally persisted as JSON (FR-SCAN-07)."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self._data: dict[str, str] = {}
        self.dirty = False
        if path is not None and path.is_file():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if raw.get("version") == CACHE_VERSION:
                    self._data = dict(raw.get("entries", {}))
            except (OSError, ValueError):
                self._data = {}

    @staticmethod
    def _key(path: Path, size: int, mtime_ns: int) -> str:
        return f"{path}|{size}|{mtime_ns}"

    def get(self, path: Path, size: int, mtime_ns: int) -> str | None:
        """Cached classification ("netlist" or "none"), or ``None`` if not cached."""
        return self._data.get(self._key(path, size, mtime_ns))

    def put(self, path: Path, size: int, mtime_ns: int, verdict: str) -> None:
        self._data[self._key(path, size, mtime_ns)] = verdict
        self.dirty = True

    def save(self) -> None:
        if self.path is None or not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": CACHE_VERSION, "entries": self._data}
        self.path.write_text(json.dumps(payload), encoding="utf-8", newline="\n")
        self.dirty = False

    def __len__(self) -> int:
        return len(self._data)


def default_cache_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME")
    root = Path(base) if base else Path.home() / ".cache"
    return root / "pdkinspector" / "scan_cache.json"


def _classify_by_content(path: Path) -> str:
    """``"netlist"``, ``"binary"`` or ``"none"`` from the first 64 kB."""
    with path.open("rb") as fh:
        head = fh.read(SNIFF_BYTES)
    if b"\x00" in head[:4096]:
        return "binary"
    return "netlist" if _SNIFF.search(head) else "none"


ProgressFn = Callable[[int, Path], None]


def scan_folder(
    root: str | Path,
    limits: ScanLimits | None = None,
    *,
    cancel: CancelToken | None = None,
    progress: ProgressFn | None = None,
    cache: ScanCache | None = None,
) -> ScanResult:
    """Scan ``root`` for model files. Never raises for unreadable files (see ``skipped``)."""
    limits = limits or ScanLimits()
    root_path = Path(root)
    res = ScanResult(root=root_path)
    t0 = time.perf_counter()
    if not root_path.is_dir():
        res.skipped.append(Skipped(root_path, "unreadable"))
        return res
    seen_dirs: set[str] = set()
    stack: list[tuple[Path, int]] = [(root_path, 0)]
    n_seen = 0
    while stack:
        if cancel is not None and cancel.cancelled:
            res.cancelled = True
            break
        directory, depth = stack.pop()
        try:
            real = os.path.realpath(directory)
        except OSError:
            res.skipped.append(Skipped(directory, "unreadable"))
            continue
        if real in seen_dirs:
            res.skipped.append(Skipped(directory, "symlink-loop"))
            continue
        seen_dirs.add(real)
        res.directories += 1
        try:
            with os.scandir(directory) as it:
                entries = sorted(it, key=lambda e: e.name)
        except PermissionError:
            res.skipped.append(Skipped(directory, "permission"))
            continue
        except OSError:
            res.skipped.append(Skipped(directory, "unreadable"))
            continue
        subdirs: list[Path] = []
        for entry in entries:
            if cancel is not None and cancel.cancelled:
                res.cancelled = True
                break
            path = Path(entry.path)
            try:
                is_link = entry.is_symlink()
                if entry.is_dir(follow_symlinks=limits.follow_symlinks):
                    if depth < limits.max_depth and not entry.name.startswith(".git"):
                        subdirs.append(path)
                    continue
                if is_link and not limits.follow_symlinks:
                    continue
                if not entry.is_file():
                    continue
                st = entry.stat()
            except PermissionError:
                res.skipped.append(Skipped(path, "permission"))
                continue
            except OSError:
                res.skipped.append(Skipped(path, "unreadable"))
                continue
            n_seen += 1
            if progress is not None and n_seen % 200 == 0:
                progress(n_seen, path)
            if n_seen > limits.max_files:
                res.truncated = True
                res.skipped.append(Skipped(path, "limit"))
                break
            _consider(path, st.st_size, st.st_mtime_ns, limits, cache, res)
        if res.truncated or res.cancelled:
            break
        stack.extend((d, depth + 1) for d in reversed(subdirs))
    res.files.sort(key=lambda f: str(f.path))
    res.seconds = time.perf_counter() - t0
    if cache is not None:
        cache.save()
    return res


def _consider(
    path: Path,
    size: int,
    mtime_ns: int,
    limits: ScanLimits,
    cache: ScanCache | None,
    res: ScanResult,
) -> None:
    ext = path.suffix.lower()
    if ext in VA_EXTENSIONS:
        kind = "veriloga"
    elif ext in OSDI_EXTENSIONS:
        res.files.append(ScannedFile(path, size, mtime_ns, "osdi"))
        return
    elif ext in MODEL_EXTENSIONS:
        kind = "netlist"
    elif ext in SKIP_EXTENSIONS:
        return
    else:
        kind = "sniff"
    if size > limits.max_file_bytes:
        res.skipped.append(Skipped(path, "too-large"))
        return
    if kind == "veriloga":
        res.files.append(ScannedFile(path, size, mtime_ns, "veriloga"))
        return
    if kind == "netlist":
        # extension says netlist; a binary file with such an extension is still skipped
        verdict = cache.get(path, size, mtime_ns) if cache is not None else None
        if verdict is not None:
            res.cache_hits += 1
        else:
            try:
                verdict = _classify_by_content(path) if size else "none"
            except PermissionError:
                res.skipped.append(Skipped(path, "permission"))
                return
            except OSError:
                res.skipped.append(Skipped(path, "unreadable"))
                return
            if cache is not None:
                cache.put(path, size, mtime_ns, verdict)
        if verdict == "binary":
            res.skipped.append(Skipped(path, "binary"))
        else:
            res.files.append(ScannedFile(path, size, mtime_ns, "netlist"))
        return
    # unknown extension: content sniffing
    verdict = cache.get(path, size, mtime_ns) if cache is not None else None
    if verdict is not None:
        res.cache_hits += 1
    else:
        try:
            verdict = _classify_by_content(path) if size else "none"
        except PermissionError:
            res.skipped.append(Skipped(path, "permission"))
            return
        except OSError:
            res.skipped.append(Skipped(path, "unreadable"))
            return
        if cache is not None:
            cache.put(path, size, mtime_ns, verdict)
    if verdict == "netlist":
        res.files.append(ScannedFile(path, size, mtime_ns, "netlist", sniffed=True))
    elif verdict == "binary":
        res.skipped.append(Skipped(path, "binary"))
