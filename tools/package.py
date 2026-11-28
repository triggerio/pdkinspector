# SPDX-License-Identifier: GPL-3.0-or-later
"""Build the Windows release (P10-1, NFR-01, NFR-09).

``uv run python -m tools.package`` runs PyInstaller (``packaging/pdkinspector.spec``), adds what a
release must carry besides the programs (licence texts, the licence inventory, the Verilog-A sources
of every compiled model, the validation report, the OSDI build manifest), runs
``pdkinspector.exe --selftest`` in an environment without Python and writes
``build/pdkinspector-<version>-win64.zip`` and its SHA-256.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from pdkinspector import __version__

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / "build"
DIST = BUILD / "dist"
APP = DIST / "pdkinspector"

README = """pdkInspector {version}

Inspector for the compact models of a PDK: DC, AC, noise and linearity test benches, effects
inspection, comparison, reports.

  pdkinspector-gui.exe   the application
  pdkinspector.exe       command line (scan, list, effects, report, reference, compare, diff,
                         selftest, ...)
  pdkinspector.exe --selftest   checks this installation (about 15 s, no Python or simulator needed)

No installation is required: unzip and run. Nothing is sent anywhere; PDK files are only read.

Contents
  _internal/             Python runtime, libraries and the compiled OSDI models (models/osdi)
  models/va/             Verilog-A sources of every compiled model (and their licences)
  examples/hicum_demo/   HICUM demonstration library (open this folder to try HICUM/L2 and L0)
  LICENSE                GPL-3.0-or-later (pdkInspector)
  THIRD_PARTY_LICENSES.md  every third-party component, with its licence and acknowledgements
  licenses/              licence texts not kept next to their component (Apache-2.0)
  docs/validation/{version}/report.html   accuracy against the reference simulators
"""


def run(cmd: list[str], **kw: object) -> subprocess.CompletedProcess[str]:
    print("+", " ".join(cmd), flush=True)
    return subprocess.run(cmd, cwd=REPO, text=True, check=False, **kw)  # type: ignore[call-overload]


def build() -> None:
    if DIST.exists():
        shutil.rmtree(DIST)
    res = run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "packaging/pdkinspector.spec",
            "--noconfirm",
            "--distpath",
            str(DIST),
            "--workpath",
            str(BUILD / "work"),
        ]
    )
    if res.returncode != 0:
        raise SystemExit("PyInstaller failed")


def add_release_files() -> None:
    for name in ("LICENSE", "THIRD_PARTY_LICENSES.md"):
        shutil.copy2(REPO / name, APP / name)
    shutil.copytree(REPO / "licenses", APP / "licenses", dirs_exist_ok=True)
    (APP / "README.txt").write_text(
        README.format(version=__version__), encoding="utf-8", newline="\r\n"
    )
    shutil.copytree(REPO / "models" / "va", APP / "models" / "va", dirs_exist_ok=True)
    shutil.copytree(REPO / "examples", APP / "examples", dirs_exist_ok=True)
    manifest = REPO / "models" / "osdi" / "manifest.json"
    if manifest.exists():
        (APP / "models" / "osdi").mkdir(parents=True, exist_ok=True)
        shutil.copy2(manifest, APP / "models" / "osdi" / "manifest.json")
    report = REPO / "docs" / "validation" / __version__
    if not (report / "report.html").exists():
        raise SystemExit(f"no validation report for {__version__}: run tools.validation_report")
    shutil.copytree(report, APP / "docs" / "validation" / __version__, dirs_exist_ok=True)
    shutil.copy2(REPO / "docs" / "validation" / "discrepancies.md", APP / "docs" / "validation")


def selftest() -> None:
    """Run the self-test of the built program with a minimal environment (no Python on PATH)."""
    env = {k: v for k, v in os.environ.items() if k.upper() in ("SYSTEMROOT", "TEMP", "TMP")}
    env["PATH"] = os.environ.get("SYSTEMROOT", r"C:\Windows") + r"\System32"
    res = subprocess.run(
        [str(APP / "pdkinspector.exe"), "--selftest"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=600,
    )
    print(res.stdout)
    if res.returncode != 0:
        print(res.stderr, file=sys.stderr)
        raise SystemExit("self-test of the built program FAILED")


def make_zip() -> Path:
    out = BUILD / f"pdkinspector-{__version__}-win64.zip"
    if out.exists():
        out.unlink()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for f in sorted(APP.rglob("*")):
            if f.is_file():
                z.write(f, Path(f"pdkinspector-{__version__}") / f.relative_to(APP))
    digest = hashlib.sha256(out.read_bytes()).hexdigest()
    (out.parent / (out.name + ".sha256")).write_text(f"{digest}  {out.name}\n", encoding="utf-8")
    print(f"{out} {out.stat().st_size / 1e6:.0f} MB sha256 {digest}")
    return out


def main(argv: list[str]) -> int:
    if "--no-build" not in argv:
        build()
    add_release_files()
    selftest()
    make_zip()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
