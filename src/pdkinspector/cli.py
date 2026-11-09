# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line interface: ``pdkinspector <command> ...``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from . import __version__
from .core.osdi.library import OsdiError, OsdiLibrary, ParamKind


class UsageError(Exception):
    """A bad command-line value; ``main`` prints the message and returns 2."""


def _numbers(pairs: Sequence[str] | None, what: str) -> dict[str, float]:
    """``NAME=EXPR`` pairs as numbers (SPICE suffixes and expressions allowed)."""
    from .core.netlist.expr import ExprError, evaluate_text

    out: dict[str, float] = {}
    for text in pairs or []:
        name, eq, expr = text.partition("=")
        if not eq or not name.strip():
            raise UsageError(f"{what} {text!r}: expected NAME=VALUE")
        try:
            value = evaluate_text(expr)
        except ExprError as exc:
            raise UsageError(f"{what} {text!r}: {exc}") from None
        if not isinstance(value, float):
            raise UsageError(f"{what} {text!r}: not a number")
        out[name.strip().lower()] = value
    return out


def _check_section(section: str | None, sections: Sequence[str], path: object) -> None:
    if section is not None and sections and section.lower() not in sections:
        raise UsageError(f"{path} has no section {section!r}; sections: {', '.join(sections)}")


def _cmd_osdi_info(ns: argparse.Namespace) -> int:
    try:
        lib = OsdiLibrary.load(ns.file)
    except (OSError, OsdiError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"file      {lib.path}")
    print(f"sha256    {lib.sha256}")
    print(f"OSDI      {lib.version[0]}.{lib.version[1]}")
    for dev in lib.devices:
        print(f"\ndevice    {dev.name}")
        print(f"terminals {' '.join(dev.terminals)}")
        internal = [n.name for n in dev.nodes[dev.num_terminals :]]
        print(f"internal  {' '.join(internal) if internal else '-'}")
        print(f"jacobian  {len(dev.jacobian)} entries, collapsible pairs {len(dev.collapsible)}")
        n_inst = sum(p.kind is ParamKind.INSTANCE for p in dev.params)
        print(f"params    {len(dev.params)} ({n_inst} instance), opvars {len(dev.opvars)}")
        print(f"noise     {', '.join(s.name for s in dev.noise_sources) or '-'}")
        if ns.params:
            print("\n  kind      type  name (aliases)  [units]  description")
            for p in dev.params:
                alias = f" ({', '.join(p.aliases)})" if p.aliases else ""
                print(
                    f"  {p.kind.value:9s} {p.type.value:5s} {p.name}{alias}  [{p.units}]  "
                    f"{p.description}"
                )
        if ns.opvars:
            print("\n  opvar  [units]  description")
            for p in dev.opvars:
                print(f"  {p.name}  [{p.units}]  {p.description}")
    return 0


def _cmd_elaborate(ns: argparse.Namespace) -> int:
    from pathlib import Path

    from .core.export.ngspice import emit
    from .core.netlist.elaborate import Elaborator
    from .core.netlist.library import DeckLoader

    if any("=" not in v for v in ns.var or []):
        raise UsageError("--var: expected NAME=PATH")
    loader = DeckLoader(variables=dict(v.split("=", 1) for v in ns.var or []))
    path = Path(ns.library)
    if not path.is_file():
        raise UsageError(f"{path}: no such file")
    params = _numbers(ns.param, "--param")
    sections = list(loader.parse_file(path.resolve()).sections)
    if ns.list_sections:
        for name in sections:
            print(name)
        return 0
    _check_section(ns.section, sections, path)
    deck = loader.load(
        path,
        ns.section,
        preamble=[Path(p) for p in ns.preamble or []],
        defines={k: v for k, _, v in (d.partition("=") for d in ns.define or [])},
    )
    if ns.subckt is None:
        for name in deck.toplevel_subckts():
            print(name)
        return 0
    if ns.subckt.lower() not in deck.subckts:
        raise UsageError(f"{ns.subckt!r} is not a subcircuit of {path.name}")
    el = Elaborator(deck, temperature=ns.temp)
    flat = el.elaborate_subckt(ns.subckt, params)
    for d in [*deck.diagnostics, *el.diags]:
        print(d, file=sys.stderr)
    text = emit(flat, title=f"flat {ns.subckt}", temperature=ns.temp)
    if ns.emit:
        Path(ns.emit).write_text(text, encoding="utf-8", newline="\n")
        print(f"{len(flat.elements)} elements -> {ns.emit}")
    else:
        sys.stdout.write(text)
    return 1 if el.diags.errors() else 0


def _open_dut(ns: argparse.Namespace):  # type: ignore[no-untyped-def]
    """The device under test named by the common ``library -s -d -p --temp`` options."""
    from pathlib import Path

    from .core.paths import default_osdi_dir
    from .core.scan.layouts import detect_entries
    from .core.scan.scanner import ScanLimits, scan_folder
    from .core.session import Session, SessionError

    path = Path(ns.library).resolve()
    if not path.is_file():
        raise UsageError(f"{path}: no such file")
    params = _numbers(ns.param, "--param")
    res = scan_folder(path.parent, ScanLimits(max_depth=0))
    entry = next((e for e in detect_entries(res) if e.path == path), None)
    if entry is None:
        print(f"error: {path} is not a model entry point", file=sys.stderr)
        return None
    _check_section(ns.section, entry.sections, path.name)
    section = ns.section.lower() if ns.section else None
    session = Session(entry, section, osdi_dir=ns.osdi or default_osdi_dir())
    try:
        return session.instantiate(ns.device, params, temperature=ns.temp)
    except SessionError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return None


def _cmd_report(ns: argparse.Namespace) -> int:
    from pathlib import Path

    from .core.export.report import device_report
    from .core.testbench import REGISTRY

    unknown = [b for b in ns.bench or [] if b not in REGISTRY]
    if unknown:
        raise UsageError(f"unknown bench {', '.join(unknown)}; benches: {', '.join(REGISTRY)}")
    dut = _open_dut(ns)
    if dut is None:
        return 2
    text = device_report(dut, ns.bench or None)
    Path(ns.output).write_text(text, encoding="utf-8", newline="\n")
    print(f"{ns.output}: {len(text) // 1024} kB")
    return 0


def _cmd_reference(ns: argparse.Namespace) -> int:
    from pathlib import Path

    from .core.export.reference import ReferenceExportError, reference_netlist

    dut = _open_dut(ns)
    if dut is None:
        return 2
    try:
        text = reference_netlist(ns.bench, dut)
    except ReferenceExportError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    Path(ns.output).write_text(text, encoding="utf-8", newline="\n")
    print(f"{ns.output}: {len(text.splitlines())} lines")
    return 0


def _cmd_effects(ns: argparse.Namespace) -> int:
    import json

    from .core.effects import inspect_device, prove

    dut = _open_dut(ns)
    if dut is None:
        return 2
    view, table = inspect_device(dut)
    if view is None:
        print(f"{ns.device}: no effect rules for this model", file=sys.stderr)
        return 1
    cache: dict[tuple[str, str], float] = {}
    rows = []
    failed = 0
    for st in table:
        row = {
            "id": st.id,
            "category": st.rule.category,
            "label": st.rule.label,
            "status": st.status,
            "evidence": st.evidence_text(),
        }
        if ns.prove and st.can_prove:
            pr = prove(dut, view, st, cache=cache)
            row["proof"] = "ok" if pr.ok else "FAILED"
            row["proof_detail"] = pr.summary()
            failed += not pr.ok
        rows.append(row)
    if ns.json:
        print(json.dumps({"device": ns.device, "model": view.osdi, "effects": rows}, indent=1))
    else:
        print(f"{ns.device}: {view.osdi} (element {view.element})")
        for r in rows:
            print(f"  {r['category']:12s} {r['label']:62s} {r['status']:18s} {r['evidence']}")
            if "proof" in r:
                print(f"  {'':12s} -> {r['proof']}: {r['proof_detail']}")
    return 1 if failed else 0


def _cmd_diff(ns: argparse.Namespace) -> int:
    """PDK version comparison (FR-PDKV-04/05): folder A (baseline) against folder B."""
    from pathlib import Path

    from .core.export.version_report import version_report
    from .core.paths import default_osdi_dir
    from .core.workspace import load_folder

    for folder in (ns.folder_a, ns.folder_b):
        if not Path(folder).is_dir():
            raise UsageError(f"{folder}: no such folder")
    if not ns.threshold > 0:
        raise UsageError("--threshold must be positive (percent)")
    osdi = ns.osdi or default_osdi_dir()
    a = load_folder(ns.folder_a, osdi, label="A")
    b = load_folder(ns.folder_b, osdi, label="B")
    if not a.sessions or not b.sessions:
        print("error: no corner library found in one of the folders", file=sys.stderr)
        return 2

    def progress(fraction: float, text: str) -> None:
        if not ns.quiet:
            print(f"\r{100 * fraction:5.1f} % {text[:60]:60s}", end="", file=sys.stderr)

    from .core.versions import compare_versions

    diff = compare_versions(
        a, b, level=ns.level, devices=ns.device, threshold_pct=ns.threshold, progress=progress
    )
    if not ns.quiet:
        print(file=sys.stderr)
    text = version_report(diff, plot_devices=ns.plots)
    Path(ns.output).write_text(text, encoding="utf-8", newline="\n")
    counts = ", ".join(f"{v} {k}" for k, v in diff.counts().items() if v)
    print(
        f"{ns.output}: {len(diff.devices)} devices ({counts or 'none'}), "
        f"{len(diff.files)} files differ, {diff.seconds:.1f} s"
    )
    return 0


def _split_subject(text: str) -> tuple[str, str | None]:
    """``FOLDER`` (an existing folder: the counterpart of the first device) or
    ``FOLDER:DEVICE`` (the last colon separates, so ``C:\\pdk:dev`` works)."""
    from pathlib import Path

    if Path(text).is_dir():
        return text, None
    folder, colon, device = text.rpartition(":")
    if not colon or not device or not Path(folder).is_dir():
        raise UsageError(f"{text!r}: expected FOLDER:DEVICE or an existing FOLDER")
    return folder, device


def _cmd_compare(ns: argparse.Namespace) -> int:
    """Devices of one or more PDK folders side by side (FR-CMP-06): HTML report."""
    from pathlib import Path

    from .core.compare import (
        Comparison,
        Link,
        Selection,
        Subject,
        corner_sweep,
        temperature_sweep,
    )
    from .core.export.compare_report import compare_report
    from .core.paths import default_osdi_dir
    from .core.workspace import Workspace, load_folder

    items = [_split_subject(t) for t in ns.subjects]
    if items[0][1] is None:
        raise UsageError("the first subject needs a device: FOLDER:DEVICE")
    if len(items) < 2 and not (ns.temps or ns.corners):
        raise UsageError("give at least two subjects, or a sweep (--temps, --corners)")
    osdi = ns.osdi or default_osdi_dir()
    ws = Workspace()
    names: dict[str, str] = {}
    for folder, _ in items:
        key = str(Path(folder).resolve())
        if key not in names:
            names[key] = ws.add(load_folder(folder, osdi))
    if ns.versions and len(ws.folders) == 2:
        a, b = list(ws.folders)
        ws.set_version(b, a)
    first_folder, first_device = items[0]
    fname = names[str(Path(first_folder).resolve())]
    libs = ws.folders[fname].libraries_with(str(first_device))
    if not libs:
        raise UsageError(f"{first_folder}: no device {first_device}")
    session = ws.folders[fname].sessions[libs[0]]
    corner = ns.corner or session.corner
    sel = Selection(fname, libs[0], str(first_device), corner, _numbers(ns.param, "--param"),
                    ns.temp)  # fmt: skip
    subjects = [Subject()]
    for folder, device in items[1:]:
        f = names[str(Path(folder).resolve())]
        subjects.append(Subject(folder=f, device=device))
    sweep = []
    if ns.temps:
        sweep = temperature_sweep([float(t) for t in ns.temps.split(",")])
    elif ns.corners:
        sweep = corner_sweep([c.strip() for c in ns.corners.split(",") if c.strip()])
    try:
        link = Link(ns.geometry, ns.bias, ns.normalise)
        cmp = Comparison(subjects, sweep, link, ns.delta)
    except ValueError as exc:
        raise UsageError(str(exc)) from None

    def progress(fraction: float, text: str) -> None:
        if not ns.quiet:
            print(f"\r{100 * fraction:5.1f} % {text[:60]:60s}", end="", file=sys.stderr)

    try:
        text = compare_report(ws, sel, cmp, ns.bench, progress=progress)
    except ValueError as exc:
        raise UsageError(str(exc)) from None
    if not ns.quiet:
        print(file=sys.stderr)
    Path(ns.output).write_text(text, encoding="utf-8", newline="\n")
    print(f"{ns.output}: {len(subjects)} devices, {len(sweep) or 1} conditions")
    return 0


def _scan(ns: argparse.Namespace):  # type: ignore[no-untyped-def]
    from pathlib import Path

    from .core.scan.layouts import detect_entries
    from .core.scan.scanner import ScanCache, ScanLimits, default_cache_path, scan_folder

    if not Path(ns.folder).is_dir():
        raise UsageError(f"{ns.folder}: no such folder")
    if not 0 <= ns.depth <= 10:
        raise UsageError("--depth must be between 0 and 10")
    cache = None if ns.no_cache else ScanCache(default_cache_path())
    res = scan_folder(Path(ns.folder), ScanLimits(max_depth=ns.depth), cache=cache)
    return res, detect_entries(res)


def _cmd_scan(ns: argparse.Namespace) -> int:
    res, entries = _scan(ns)
    print(
        f"{len(res.files)} files ({len(res.of_kind('netlist'))} netlist, "
        f"{len(res.of_kind('veriloga'))} Verilog-A, {len(res.of_kind('osdi'))} OSDI) in "
        f"{res.directories} folders, {res.seconds:.2f} s"
        + (f", skipped {res.reasons()}" if res.skipped else "")
        + (" [file limit reached]" if res.truncated else "")
    )
    for e in entries:
        pdk = f" ({e.pdk})" if e.pdk else ""
        print(f"\n{e.kind}: {e.path}{pdk}")
        if e.kind == "corner-library":
            corners = e.corners
            more = " ..." if len(corners) > 12 else ""
            print(f"  corners ({len(corners)}): {' '.join(corners[:12])}{more}")
            print(f"  nominal: {e.nominal}")
        if e.preamble:
            print(f"  preamble: {', '.join(p.name for p in e.preamble)}")
        for n in e.notes:
            print(f"  note: {n}")
    return 0


def _cmd_list(ns: argparse.Namespace) -> int:
    import json

    from .core.catalog.catalog import attach_corners, build_catalog
    from .core.catalog.overrides import apply_overrides, load_overrides

    res, entries = _scan(ns)
    entries = [e for e in entries if not ns.entry or ns.entry in e.path.name]
    if not entries:
        print("no entry point found", file=sys.stderr)
        return 1
    rows = []
    for e in entries:
        cat = build_catalog(e, ns.corner)
        for msg in apply_overrides(cat, load_overrides(res.root)):
            print(f"override: {msg}", file=sys.stderr)
        if ns.corners:
            attach_corners(cat)
        for d in cat.listed(show_helpers=ns.helpers):
            if ns.cls and d.device_class != ns.cls:
                continue
            rows.append((e.path.name, cat.corner, d))
    if ns.json:
        print(
            json.dumps(
                [
                    {
                        "entry": f,
                        "corner": c,
                        "name": d.name,
                        "class": d.device_class,
                        "ports": list(d.ports),
                        "roles": d.roles,
                        "models": d.models,
                        "variants": d.variants,
                        "helper": d.helper,
                    }
                    for f, c, d in rows
                ],
                indent=1,
            )
        )
        return 0
    for f, c, d in rows:
        roles = " ".join(f"{p}={r}" for p, r in d.roles.items())
        print(f"{d.device_class:10s} {d.name:45s} {roles:40s} [{f}:{c}]")
    print(f"\n{len(rows)} devices", file=sys.stderr)
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pdkinspector", description=__doc__)
    ap.add_argument("--version", action="version", version=f"pdkinspector {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("osdi-info", help="show the descriptor of a compiled OSDI model")
    p.add_argument("file")
    p.add_argument("--params", action="store_true", help="list all parameters")
    p.add_argument("--opvars", action="store_true", help="list operating-point variables")
    p.set_defaults(func=_cmd_osdi_info)
    p = sub.add_parser(
        "elaborate",
        help="elaborate a subcircuit of a PDK library into a flat ngspice netlist",
        description="Without --subckt: list the device candidates. With --list-sections: list "
        "the .lib sections of the file.",
    )
    p.add_argument("library", help="library or deck file")
    p.add_argument("--section", "-s", help="corner: .lib section to select")
    p.add_argument("--subckt", "-d", help="subcircuit (device) to elaborate")
    p.add_argument("--param", "-p", action="append", metavar="NAME=VALUE", help="instance param")
    p.add_argument("--define", action="append", metavar="NAME=VALUE", help="global .param")
    p.add_argument("--preamble", action="append", help="file included before the library")
    p.add_argument("--var", action="append", metavar="NAME=PATH", help="path variable ($NAME)")
    p.add_argument("--temp", type=float, default=27.0, help="temperature in degC (default 27)")
    p.add_argument("--emit", metavar="FILE", help="write the flat netlist to FILE")
    p.add_argument("--list-sections", action="store_true")
    p.set_defaults(func=_cmd_elaborate)
    p = sub.add_parser(
        "effects",
        help="which physical effects the compact model of a device covers (--prove tests them)",
    )
    p.add_argument("library", help="model entry point (library file)")
    p.add_argument("--section", "-s", help="corner: .lib section")
    p.add_argument("--device", "-d", required=True, help="device name from the catalogue")
    p.add_argument("--param", "-p", action="append", metavar="NAME=VALUE", help="instance param")
    p.add_argument("--temp", type=float, default=27.0, help="temperature in degC (default 27)")
    p.add_argument("--osdi", help="folder with the compiled .osdi models")
    p.add_argument("--prove", action="store_true", help="run each rule's perturbation test")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_effects)
    for name, fn, helptext in (
        ("report", _cmd_report, "write a self-contained HTML report of a device"),
        ("reference", _cmd_reference, "write an ngspice deck that reproduces a bench"),
    ):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("library", help="model entry point (library file)")
        p.add_argument("--section", "-s", help="corner: .lib section")
        p.add_argument("--device", "-d", required=True, help="device name from the catalogue")
        p.add_argument("--param", "-p", action="append", metavar="NAME=VALUE", help="instance")
        p.add_argument("--temp", type=float, default=27.0, help="temperature in degC")
        p.add_argument("--osdi", help="folder with the compiled .osdi models")
        p.add_argument("--output", "-o", required=True, help="file to write")
        if name == "report":
            p.add_argument("--bench", action="append", help="bench id (default: the standard set)")
        else:
            p.add_argument("--bench", "-b", required=True, help="bench id, e.g. mos.id_vgs")
        p.set_defaults(func=fn)
    p = sub.add_parser(
        "diff",
        help="compare two versions of a PDK (folders A and B) and write an HTML summary",
        description="Nominal corner, typical geometry, 27 degC. Levels: files (files, "
        "libraries, corners), model (+ parameters after elaboration, effects), electrical (+ the "
        "standard benches of every device whose elaborated netlist differs).",
    )
    p.add_argument("folder_a", help="version A (baseline)")
    p.add_argument("folder_b", help="version B (candidate)")
    p.add_argument("--output", "-o", required=True, help="HTML file to write")
    p.add_argument("--level", choices=("files", "model", "electrical"), default="electrical")
    p.add_argument("--device", "-d", action="append", help="only this device (repeatable)")
    p.add_argument("--threshold", type=float, default=1.0, help="significant change in %%")
    p.add_argument("--plots", type=int, default=10, help="devices with A/B plots (default 10)")
    p.add_argument("--osdi", help="folder with the compiled .osdi models")
    p.add_argument("--quiet", "-q", action="store_true", help="no progress output")
    p.set_defaults(func=_cmd_diff)
    p = sub.add_parser(
        "compare",
        help="compare devices of one or more PDK folders and write an HTML report",
        description="Subjects are FOLDER:DEVICE, or FOLDER for the counterpart of the first "
        "device (same name in a version, else the best match of the class). The first device "
        "is the reference; its geometry (--param) carries over by --geometry.",
    )
    p.add_argument("subjects", nargs="+", metavar="FOLDER[:DEVICE]")
    p.add_argument("--output", "-o", required=True, help="HTML file to write")
    p.add_argument("--param", "-p", action="append", metavar="NAME=VALUE", help="instance param")
    p.add_argument("--corner", "-c", help="corner of the first device (default: nominal)")
    p.add_argument("--temp", type=float, default=27.0, help="temperature in degC (default 27)")
    p.add_argument(
        "--geometry",
        choices=("physical", "preset:minimum", "preset:typical", "preset:large", "own"),
        default="physical",
        help="same physical W/L (default), each device's preset, or its default",
    )
    p.add_argument(
        "--bias",
        choices=("scaled", "absolute"),
        default="scaled",
        help="bias in vdd of each device (default) or the first device's voltages",
    )
    p.add_argument("--normalise", action="store_true", help="per µm of W, per square, per µm²")
    p.add_argument("--delta", choices=("none", "absolute", "relative"), default="none")
    p.add_argument("--temps", help="temperature sweep, e.g. -40,27,125")
    p.add_argument("--corners", help="corner sweep, e.g. tt,ff,ss")
    p.add_argument("--versions", action="store_true",
                   help="two folders are versions of one PDK: pair by name only")  # fmt: skip
    p.add_argument("--bench", "-b", action="append", help="bench id (default: the standard set)")
    p.add_argument("--osdi", help="folder with the compiled .osdi models")
    p.add_argument("--quiet", "-q", action="store_true", help="no progress output")
    p.set_defaults(func=_cmd_compare)
    p = sub.add_parser("selftest", help="check the installation (analytic tests, one golden case)")
    p.set_defaults(func=_cmd_selftest)
    p = sub.add_parser("scan", help="scan a PDK folder: model files, entry points, corners")
    p.add_argument("folder")
    p.add_argument("--depth", type=int, default=3, help="folder depth (0-10, default 3)")
    p.add_argument("--no-cache", action="store_true")
    p.set_defaults(func=_cmd_scan)
    p = sub.add_parser("list", help="list the devices of a PDK folder")
    p.add_argument("folder")
    p.add_argument("--depth", type=int, default=3)
    p.add_argument("--no-cache", action="store_true")
    p.add_argument("--entry", help="only entry files whose name contains this text")
    p.add_argument("--corner", help="corner section (default: nominal)")
    p.add_argument("--class", dest="cls", help="mos, bjt, resistor, capacitor, diode, other")
    p.add_argument("--helpers", action="store_true", help="include internal helper subcircuits")
    p.add_argument("--corners", action="store_true", help="resolve the corners of every device")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_list)
    return ap


def _cmd_selftest(ns: argparse.Namespace) -> int:
    from .selftest import main as selftest

    return selftest()


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in args:  # `pdkinspector.exe --selftest` (VER-PKG-01)
        return _cmd_selftest(argparse.Namespace())
    ns = build_parser().parse_args(args)
    try:
        return int(ns.func(ns))
    except UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
