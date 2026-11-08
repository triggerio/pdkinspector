# SPDX-License-Identifier: GPL-3.0-or-later
"""Compile the pinned Verilog-A sources into OSDI libraries.

Runs OpenVAF-Reloaded inside the ``pdkinspector/osdi-build`` Docker image (reference image plus a
MinGW-w64 linker, see ``tools/osdi-build``). Produces

* ``models/osdi/win_x64/*.osdi``   - Windows DLLs used by pdkInspector (committed),
* ``models/osdi/linux_x64/*.osdi`` - Linux libraries from the same sources and the same compiler,
  used by the reference simulators (VACASK, ngspice) when generating golden data (not committed),
* ``models/osdi/manifest.json``    - compiler version, flags and SHA-256 of sources and outputs.

Usage::

    uv run python models/build_models.py [--only NAME ...] [--no-linux]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
IMAGE = "pdkinspector/osdi-build:2026.10"
BASE_IMAGE = "hpretl/iic-osic-tools:2026.10"

# name -> (source relative to models/va, extra openvaf arguments)
MODELS: dict[str, tuple[str, list[str]]] = {
    "diode": ("vacask/spice/diode.va", []),
    "bjt": ("vacask/spice/bjt.va", []),
    "bsim4v8": ("vacask/spice/bsim4v8.va", []),
    "psp103": ("ihp/psp103/psp103.va", []),
    "psp103_nqs": ("ihp/psp103/psp103_nqs.va", []),
    "vbic_1p3_3t": ("ihp/vbic_1p3/vbic_1p3.va", ["-DthreeTerminal"]),
    "vbic_1p3_4t": ("ihp/vbic_1p3/vbic_1p3.va", []),
    "vbic_1p3_5t": ("ihp/vbic_1p3/vbic_1p3.va", ["-DfiveTerminal"]),
    "r3_cmc": ("ihp/r3_cmc/r3_cmc.va", []),
    "mosvar": ("ihp/mosvar/mosvar.va", []),
    "cap_cmomi": ("ihp/cap_cmomi/cap_cmomi.va", []),
    "cap_cmomf": ("ihp/cap_cmomf/cap_cmomf.va", []),
    "hicum_l2": ("hicum/l2/hicumL2V2p4p0.va", []),
    "hicum_l0": ("hicum/l0/hicumL0_v2p1p0.va", []),
}

# Analytic test devices (models/test_va); compiled for both targets as well.
TEST_DIR = REPO / "models" / "test_va"

TARGETS = {"win_x64": "x86_64-pc-windows", "linux_x64": "x86_64-unknown-linux"}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def docker(script: str) -> subprocess.CompletedProcess[str]:
    cmd = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{REPO.as_posix()}:/work",
        "-w",
        "/work",
        IMAGE,
        "bash",
        "-c",
        "export PATH=/foss/tools/bin:$PATH; " + script,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def ensure_image() -> None:
    probe = subprocess.run(["docker", "image", "inspect", IMAGE], capture_output=True, check=False)
    if probe.returncode != 0:
        print(f"building {IMAGE} ...", flush=True)
        subprocess.run(
            ["docker", "build", "-t", IMAGE, str(REPO / "tools" / "osdi-build")], check=True
        )


def all_models() -> dict[str, tuple[Path, list[str]]]:
    models = {name: (REPO / "models" / "va" / src, args) for name, (src, args) in MODELS.items()}
    if TEST_DIR.is_dir():
        for va in sorted(TEST_DIR.glob("*.va")):
            models[f"test_{va.stem}"] = (va, [])
    return models


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("--only", nargs="*", help="compile only these models")
    ap.add_argument("--no-linux", action="store_true", help="skip the Linux reference build")
    ns = ap.parse_args(argv)

    ensure_image()
    version = docker("openvaf-r --version").stdout.strip()
    models = all_models()
    if ns.only:
        unknown = set(ns.only) - set(models)
        if unknown:
            ap.error(f"unknown model(s): {', '.join(sorted(unknown))}")
        models = {k: v for k, v in models.items() if k in ns.only}
    targets = {k: v for k, v in TARGETS.items() if not (ns.no_linux and k == "linux_x64")}

    manifest_path = REPO / "models" / "osdi" / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    manifest["compiler"] = version
    manifest.setdefault("models", {})

    failed = []
    for name, (src, args) in models.items():
        rel = src.relative_to(REPO).as_posix()
        entry: dict[str, object] = {"source": rel, "args": args, "outputs": {}}
        for tdir, triple in targets.items():
            out = REPO / "models" / "osdi" / tdir / f"{name}.osdi"
            out.parent.mkdir(parents=True, exist_ok=True)
            out_rel = out.relative_to(REPO).as_posix()
            cmd = (
                f"openvaf-r -A all --target {triple} --target_cpu generic "
                f"{' '.join(args)} -o {out_rel} {rel}"
            )
            res = docker(cmd)
            if res.returncode != 0 or not out.exists():
                print(f"FAIL {name} [{tdir}]\n{res.stdout}\n{res.stderr}", file=sys.stderr)
                failed.append(f"{name}[{tdir}]")
                continue
            entry["outputs"][tdir] = {"file": out_rel, "sha256": sha256(out)}  # type: ignore[index]
            print(f"ok   {name:14s} [{tdir}]", flush=True)
        entry["source_sha256"] = sha256(src)
        manifest["models"][name] = entry

    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    if failed:
        print("failed: " + ", ".join(failed), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
