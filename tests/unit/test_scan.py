# SPDX-License-Identifier: GPL-3.0-or-later
"""Folder scanner on fixtures: VER-CAT-03 (FR-SCAN-01…07) and PDK layout detection (FR-SCAN-06)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from pdkinspector.core.scan.layouts import detect_entries, pick_nominal
from pdkinspector.core.scan.scanner import (
    CancelToken,
    ScanCache,
    ScanLimits,
    scan_folder,
)

MODEL = ".subckt dev a b\nr1 a b 1k\n.ends\n"


def write(path: Path, text: str | bytes = MODEL) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, bytes):
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8", newline="\n")
    return path


def names(res) -> list[str]:  # type: ignore[no-untyped-def]
    return sorted(f.path.name for f in res.files)


# --- FR-SCAN-02: depth -------------------------------------------------------------------------
def test_depth_limit(tmp_path: Path) -> None:
    write(tmp_path / "a.spice")
    write(tmp_path / "d1" / "b.spice")
    write(tmp_path / "d1" / "d2" / "c.spice")
    write(tmp_path / "d1" / "d2" / "d3" / "d.spice")
    write(tmp_path / "d1" / "d2" / "d3" / "d4" / "e.spice")
    assert names(scan_folder(tmp_path, ScanLimits(max_depth=0))) == ["a.spice"]
    assert names(scan_folder(tmp_path, ScanLimits(max_depth=1))) == ["a.spice", "b.spice"]
    assert names(scan_folder(tmp_path)) == ["a.spice", "b.spice", "c.spice", "d.spice"]  # default 3
    assert len(scan_folder(tmp_path, ScanLimits(max_depth=10)).files) == 5
    with pytest.raises(ValueError):
        ScanLimits(max_depth=11)
    with pytest.raises(ValueError):
        ScanLimits(max_depth=-1)


# --- FR-SCAN-03: recognition -------------------------------------------------------------------
def test_recognition_by_extension_and_content(tmp_path: Path) -> None:
    for ext in (".lib", ".spice", ".sp", ".mod", ".ngspice", ".inc", ".cir", ".l", ".scs"):
        write(tmp_path / f"x{ext}")
    write(tmp_path / "model.va", "module m(a); endmodule\n")
    write(tmp_path / "model.osdi", b"\x7fELF binary but an osdi")
    write(tmp_path / "unknown.dat", "* comment\n.model nm nmos level=1\n")  # sniffed
    write(tmp_path / "noext", "\n  .LIB tt\n.endl\n")  # sniffed, case-insensitive
    write(tmp_path / "notes.txt", "this file talks about .subckt only in prose\n")
    write(tmp_path / "layout.gds", b"\x00\x01\x02")
    write(tmp_path / "script.py", "print(1)\n")
    res = scan_folder(tmp_path)
    kinds = {f.path.name: (f.kind, f.sniffed) for f in res.files}
    assert kinds["x.lib"] == ("netlist", False)
    assert kinds["model.va"][0] == "veriloga"
    assert kinds["model.osdi"][0] == "osdi"
    assert kinds["unknown.dat"] == ("netlist", True)
    assert kinds["noext"] == ("netlist", True)
    assert "notes.txt" not in kinds  # only sniffed at line start
    assert "layout.gds" not in kinds and "script.py" not in kinds
    assert sum(k[0] == "netlist" for k in kinds.values()) == 11


# --- FR-SCAN-04: safety limits ------------------------------------------------------------------
def test_oversized_and_binary_files_are_skipped(tmp_path: Path) -> None:
    write(tmp_path / "big.spice", MODEL + "* pad\n" * 5000)
    write(tmp_path / "ok.spice")
    write(tmp_path / "fake.spice", b"\x00\x01\x02binary" * 100)
    write(tmp_path / "blob.dat", b"\x00" * 200)
    res = scan_folder(tmp_path, ScanLimits(max_file_bytes=1000))
    assert names(res) == ["ok.spice"]
    reasons = {s.path.name: s.reason for s in res.skipped}
    assert reasons == {"big.spice": "too-large", "fake.spice": "binary", "blob.dat": "binary"}
    assert not res.truncated and not res.cancelled


def test_file_limit_stops_the_scan(tmp_path: Path) -> None:
    for i in range(10):
        write(tmp_path / f"f{i:02d}.spice")
    res = scan_folder(tmp_path, ScanLimits(max_files=4))
    assert res.truncated
    assert len(res.files) == 4
    assert res.reasons() == {"limit": 1}


def test_missing_folder_is_reported(tmp_path: Path) -> None:
    res = scan_folder(tmp_path / "nope")
    assert not res.files and res.reasons() == {"unreadable": 1}


def test_symlink_loop_is_detected(tmp_path: Path) -> None:
    write(tmp_path / "sub" / "a.spice")
    try:
        os.symlink(tmp_path, tmp_path / "sub" / "loop", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symbolic links here")
    res = scan_folder(tmp_path, ScanLimits(max_depth=6))
    assert names(res) == ["a.spice"]  # the loop does not duplicate files
    assert res.reasons() == {"symlink-loop": 1}


def test_symlink_loop_simulated(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Same as above where symbolic links cannot be created: ``loop`` resolves to the root."""
    write(tmp_path / "sub" / "a.spice")
    (tmp_path / "sub" / "loop").mkdir()
    real = os.path.realpath

    def realpath(p, *a, **k):  # type: ignore[no-untyped-def]
        if Path(p).name == "loop":
            return real(tmp_path)
        return real(p, *a, **k)

    monkeypatch.setattr(os.path, "realpath", realpath)
    res = scan_folder(tmp_path, ScanLimits(max_depth=6))
    assert names(res) == ["a.spice"]
    assert res.reasons() == {"symlink-loop": 1}


def test_symlinked_directory_is_followed_once(tmp_path: Path) -> None:
    real = tmp_path / "real"
    write(real / "a.spice")
    write(tmp_path / "root" / "b.spice")
    try:
        os.symlink(real, tmp_path / "root" / "link", target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symbolic links here")
    assert names(scan_folder(tmp_path / "root")) == ["a.spice", "b.spice"]
    assert names(scan_folder(tmp_path / "root", ScanLimits(follow_symlinks=False))) == ["b.spice"]


def test_permission_errors_are_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    write(tmp_path / "ok.spice")
    secret = write(tmp_path / "locked" / "inner.spice")
    locked_file = write(tmp_path / "locked.spice")
    real_scandir = os.scandir
    real_open = Path.open

    def scandir(path):  # type: ignore[no-untyped-def]
        if Path(path) == secret.parent:
            raise PermissionError(13, "denied")
        return real_scandir(path)

    def open_(self, *a, **k):  # type: ignore[no-untyped-def]
        if self == locked_file:
            raise PermissionError(13, "denied")
        return real_open(self, *a, **k)

    monkeypatch.setattr(os, "scandir", scandir)
    monkeypatch.setattr(Path, "open", open_)
    res = scan_folder(tmp_path)
    assert names(res) == ["ok.spice"]
    assert sorted((s.path.name, s.reason) for s in res.skipped) == [
        ("locked", "permission"),
        ("locked.spice", "permission"),
    ]


# --- FR-SCAN-05: progress and cancellation ------------------------------------------------------
def test_progress_and_cancellation(tmp_path: Path) -> None:
    for i in range(600):
        write(tmp_path / f"f{i:03d}.spice")
    seen: list[int] = []
    token = CancelToken()

    def progress(n: int, path: Path) -> None:
        seen.append(n)
        if n >= 400:
            token.cancel()

    res = scan_folder(tmp_path, progress=progress, cancel=token)
    assert seen == [200, 400]
    assert res.cancelled
    assert 400 <= len(res.files) < 600  # partial result is kept
    assert scan_folder(tmp_path).cancelled is False


def test_cancelled_before_start(tmp_path: Path) -> None:
    write(tmp_path / "a.spice")
    token = CancelToken()
    token.cancel()
    res = scan_folder(tmp_path, cancel=token)
    assert res.cancelled and not res.files


# --- FR-SCAN-07: cache --------------------------------------------------------------------------
def test_cache_by_path_size_mtime(tmp_path: Path) -> None:
    a = write(tmp_path / "a.spice")
    write(tmp_path / "b.dat", MODEL)
    cache_file = tmp_path / "cache" / "scan.json"
    r1 = scan_folder(tmp_path, cache=ScanCache(cache_file))
    assert r1.cache_hits == 0 and cache_file.is_file()
    r2 = scan_folder(tmp_path, cache=ScanCache(cache_file))
    assert r2.cache_hits == 2
    assert names(r2) == names(r1)
    write(a, MODEL + "* changed\n")  # size and mtime change: that entry is read again
    r3 = scan_folder(tmp_path, cache=ScanCache(cache_file))
    assert r3.cache_hits == 1
    # a corrupt or foreign cache file is ignored
    cache_file.write_text("{not json", encoding="utf-8")
    assert len(ScanCache(cache_file)) == 0
    cache_file.write_text('{"version": 0, "entries": {"x": "netlist"}}', encoding="utf-8")
    assert len(ScanCache(cache_file)) == 0


# --- FR-SCAN-06: layouts --------------------------------------------------------------------------
LIB = (
    "* corners\n"
    ".lib tt\n.param p=1\n.include 'models/dev.spice'\n.endl tt\n"
    ".lib ss\n.param p=2\n.include 'models/dev.spice'\n.endl ss\n"
    ".lib tt_mm\n.param p=1\n.endl tt_mm\n"
    ".lib helper\n.param h=1\n.endl helper\n"
    ".lib tt\n"  # ignored duplicate definition does not matter for detection
    ".endl\n"
)


def test_entry_points_of_a_generic_pdk(tmp_path: Path) -> None:
    write(tmp_path / "tech" / "mylib.lib", LIB + ".lib 'other.lib' deep\n")
    write(tmp_path / "tech" / "other.lib", ".lib deep\n.param d=1\n.endl\n.lib alone\n.endl\n")
    write(tmp_path / "tech" / "models" / "dev.spice")  # included by the corner library
    write(tmp_path / "tech" / "bond.spice")  # plain file next to a corner library: kept
    write(tmp_path / "far" / "orphan.spice")  # plain file elsewhere: dropped
    res = scan_folder(tmp_path)
    entries = {e.path.name: e for e in detect_entries(res)}
    # other.lib is called by mylib.lib (``.lib 'other.lib' deep``): a part of it, not an entry
    assert set(entries) == {"mylib.lib", "bond.spice"}
    mylib = entries["mylib.lib"]
    assert mylib.kind == "corner-library"
    assert mylib.sections == ["tt", "ss", "tt_mm", "helper"]
    assert mylib.nominal == "tt"
    assert mylib.pdk is None and mylib.notes  # unknown layout is said so
    assert entries["bond.spice"].kind == "include-file"


def test_plain_files_are_entries_when_there_is_no_corner_library(tmp_path: Path) -> None:
    write(tmp_path / "m1.spice")
    write(tmp_path / "sub" / "m2.spice", MODEL + ".include '../m1.spice'\n")
    entries = detect_entries(scan_folder(tmp_path))
    assert [e.path.name for e in entries] == ["m2.spice"]  # m1 is included by m2


def test_known_pdk_hints(tmp_path: Path) -> None:
    sky = tmp_path / "sky130A" / "libs.tech" / "ngspice"
    write(sky / "sky130.lib.spice", ".lib tt\n.endl\n.lib ss\n.endl\n.lib tt_mm\n.endl\n")
    gf = tmp_path / "gf180mcuD" / "libs.tech" / "ngspice"
    write(gf / "sm141064.ngspice", ".lib typical\n.endl\n.lib ff\n.endl\n.lib res_typical\n.endl\n")
    write(gf / "design.ngspice", ".param sw_stat_mismatch=0\n")
    entries = {e.path.name: e for e in detect_entries(scan_folder(tmp_path))}
    s = entries["sky130.lib.spice"]
    assert s.pdk == "sky130" and s.nominal == "tt"
    assert s.statistical == ["tt_mm"] and s.corners == ["tt", "ss"]
    g = entries["sm141064.ngspice"]
    assert g.pdk == "gf180mcu" and g.nominal == "typical"
    assert [p.name for p in g.preamble] == ["design.ngspice"]
    assert g.defines["sw_stat_mismatch"] == 0
    assert g.corners == ["typical", "ff"]  # explicit corner list, res_typical is a family
    assert g.addons_for("typical") == ["res_typical"]
    assert g.addons_for("fs") == ["res_typical"]  # skew corners use the typical families


def test_missing_preamble_is_noted(tmp_path: Path) -> None:
    gf = tmp_path / "gf180mcuD" / "libs.tech" / "ngspice"
    write(gf / "sm141064.ngspice", ".lib typical\n.endl\n")
    (entry,) = detect_entries(scan_folder(tmp_path))
    assert not entry.preamble
    assert any("design.ngspice" in n for n in entry.notes)


def test_pick_nominal() -> None:
    assert pick_nominal(["ss", "tt", "ff"], None) == "tt"
    assert pick_nominal(["x_typ", "x_ss"], None) == "x_typ"
    assert pick_nominal(["a", "b"], None) == "a"
    assert pick_nominal([], None) is None
