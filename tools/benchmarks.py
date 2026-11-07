# SPDX-License-Identifier: GPL-3.0-or-later
"""VER-PKG-02: timing of the performance budgets of NFR-02 / NFR-03.

``uv run python -m tools.benchmarks`` prints the timings and writes
``docs/validation/benchmarks.json``; ``tests/perf/test_budgets.py`` fails when a budget is
exceeded by more than a factor of three (CI machines are slower than the reference PC).
"""

from __future__ import annotations

import json
import platform
import subprocess
import sys
import time
from pathlib import Path

from pdkinspector.core.scan.scanner import ScanLimits, scan_folder
from pdkinspector.core.testbench import get_bench
from tools.effects_matrix import TARGET_BY_NAME, build
from tools.refsim.bench_cases import PDK_DIR

REPO = Path(__file__).resolve().parents[1]
BUDGETS = {  # seconds (SPEC NFR-02, NFR-03)
    "startup": 3.0,
    "scan_ihp_sg13g2": 5.0,
    "scan_all_pdks": 5.0,
    "dc_sweep_200_points": 0.5,
    "ft_vs_id_30x50": 2.0,
    "two_tone_hb_25_points": 10.0,
}


def timed(fn):  # type: ignore[no-untyped-def]
    t = time.perf_counter()
    out = fn()
    return time.perf_counter() - t, out


def startup() -> float:
    """Process start to ready: the GUI window constructed (offscreen)."""
    code = (
        "import os, time; os.environ['QT_QPA_PLATFORM']='offscreen'; t=time.perf_counter();"
        "from PySide6.QtWidgets import QApplication; app=QApplication([]);"
        "from pdkinspector.app.window import MainWindow; w=MainWindow(); w.show();"
        "print(time.perf_counter()-t)"
    )
    t0 = time.perf_counter()
    res = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    return max(time.perf_counter() - t0, float(res.stdout.strip().splitlines()[-1]))


def measure() -> dict[str, float]:
    out: dict[str, float] = {"startup": startup()}
    if (PDK_DIR / "ihp-sg13g2").exists():
        out["scan_ihp_sg13g2"], _ = timed(
            lambda: scan_folder(PDK_DIR / "ihp-sg13g2", ScanLimits(max_depth=4))
        )
        # the whole .pdk copy (sky130A, gf180mcuD, ihp-sg13g2, ihp-sg13cmos5l): ~900 files
        out["scan_all_pdks"], _ = timed(lambda: scan_folder(PDK_DIR, ScanLimits(max_depth=6)))
    mos = build(TARGET_BY_NAME["sky130_nfet_fixture"])
    sweep = {"vgs": {"start": 0.0, "stop": 1.8, "points": 200}, "vds": [1.8]}
    get_bench("mos.id_vgs").run(mos, sweep)  # warm-up: library load, JIT-free but caches
    out["dc_sweep_200_points"], _ = timed(lambda: get_bench("mos.id_vgs").run(mos, sweep))
    ft = {"freq": {"start": 1e8, "stop": 1e11, "points": 50, "log": True}}
    out["ft_vs_id_30x50"], _ = timed(
        lambda: get_bench("mos.ft").run(
            mos, {**ft, "vgs": {"start": 0.3, "stop": 1.8, "points": 30}}
        )
    )
    hb = {"drive_db": {"start": -60.0, "stop": -30.0, "points": 25}}
    npn = build(TARGET_BY_NAME["sky130_npn_05v5"])
    out["two_tone_hb_25_points"], _ = timed(lambda: get_bench("bjt.im3").run(npn, hb))
    return out


def main() -> None:
    res = measure()
    report = {
        "machine": f"{platform.processor()} / {platform.system()} {platform.release()}",
        "python": platform.python_version(),
        "seconds": {k: round(v, 3) for k, v in res.items()},
        "budgets": BUDGETS,
    }
    (REPO / "docs" / "validation" / "benchmarks.json").write_text(
        json.dumps(report, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    for k, v in res.items():
        print(
            f"{k:26s} {v:7.2f} s   budget {BUDGETS[k]:g} s   {'ok' if v <= BUDGETS[k] else 'OVER'}"
        )


if __name__ == "__main__":
    main()
