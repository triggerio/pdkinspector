# SPDX-License-Identifier: GPL-3.0-or-later
"""Command line interface: ``pdkinspector <command> ...``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from . import __version__
from .core.osdi.library import OsdiError, OsdiLibrary, ParamKind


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


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pdkinspector", description=__doc__)
    ap.add_argument("--version", action="version", version=f"pdkinspector {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    p = sub.add_parser("osdi-info", help="show the descriptor of a compiled OSDI model")
    p.add_argument("file")
    p.add_argument("--params", action="store_true", help="list all parameters")
    p.add_argument("--opvars", action="store_true", help="list operating-point variables")
    p.set_defaults(func=_cmd_osdi_info)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    ns = build_parser().parse_args(argv)
    return int(ns.func(ns))


if __name__ == "__main__":
    sys.exit(main())
