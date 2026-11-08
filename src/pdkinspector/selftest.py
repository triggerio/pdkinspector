# SPDX-License-Identifier: GPL-3.0-or-later
"""``pdkinspector --selftest``: checks that a build works on the machine it runs on (VER-PKG-01).

Everything runs in-process on the bundled files (compiled OSDI models, a small sky130 excerpt and
ngspice golden data): analytic circuits and noise, closed-form harmonic balance, a model against its
ngspice reference, the effects engine, report generation and (if Qt is installed) the main window.
No Python installation, simulator, Docker or PDK is needed.
"""

from __future__ import annotations

import hashlib
import math
import os
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parent / "selftest_data"
NFET = "sky130_fd_pr__nfet_01v8"


@dataclass
class Outcome:
    name: str
    ok: bool
    detail: str
    seconds: float


class Skip(Exception):
    """The check does not apply here (e.g. no Qt in a headless build)."""


def _osdi_dir() -> Path:
    from .core.paths import default_osdi_dir

    return default_osdi_dir()


def _lib(stem: str):  # type: ignore[no-untyped-def]
    from .core.osdi.library import OsdiLibrary

    return OsdiLibrary.load(_osdi_dir() / f"{stem}.osdi")


# --- the checks ------------------------------------------------------------------------------
def check_osdi_libraries() -> str:
    names = [
        "bsim4v8", "psp103", "psp103_nqs", "vbic_1p3_3t", "vbic_1p3_4t", "vbic_1p3_5t",
        "r3_cmc", "diode", "bjt", "mosvar", "cap_cmomi", "cap_cmomf", "hicum_l2", "hicum_l0",
    ]  # fmt: skip
    for n in names:
        dev = _lib(n).device()
        assert dev.num_terminals >= 2 and len(dev.params) > 3, n
    return f"{len(names)} compiled models load and describe themselves"


def check_divider_and_rc() -> str:
    from .core.analysis.ac import ac_analysis
    from .core.analysis.op import solve_op
    from .core.circuit.circuit import Circuit

    c = Circuit()
    c.vsource("v1", "a", "0", dc=3.0, ac=1.0)
    c.resistor("r1", "a", "b", 1e3, noisy=False)
    c.resistor("r2", "b", "0", 2e3, noisy=False)
    c.capacitor("c1", "b", "0", 1e-9)
    system = c.compile()
    op = solve_op(system)
    assert abs(op.v("b") - 2.0) < 1e-9, op.v("b")
    f = np.array([1e3, 1e5, 1e6])
    res = ac_analysis(system, op.x, f, {"v1": 1.0})
    r = 1e3 * 2e3 / 3e3
    h = (2 / 3) / (1 + 2j * np.pi * f * r * 1e-9)
    err = float(np.max(np.abs(res.v("b") - h)))
    assert err < 1e-9, err
    return f"divider 2.000000 V, RC response error {err:.1e}"


def check_two_port_conversions() -> str:
    from .core import twoport

    rng = np.random.default_rng(1)
    Y = (rng.normal(size=(5, 2, 2)) + 1j * rng.normal(size=(5, 2, 2))) * 1e-2
    back = twoport.s2y(twoport.y2s(Y, 50.0), 50.0)
    err = float(np.max(np.abs(back - Y)))
    assert err < 1e-12, err
    return f"Y -> S -> Y round trip {err:.1e}"


def check_diode_against_shockley() -> str:
    from .core.analysis.op import solve_op
    from .core.circuit.circuit import Circuit

    model = _lib("diode").device().new_model({"is": 1e-14, "n": 1.0})
    worst = 0.0
    for v in (0.3, 0.5, 0.65):
        c = Circuit(temperature=27.0)
        c.vsource("v1", "a", "0", dc=v)
        c.osdi("d1", model, ["a", "0"])
        i = -solve_op(c.compile()).i("v1")
        vt = 1.380649e-23 * 300.15 / 1.602176634e-19
        ref = 1e-14 * (math.exp(v / vt) - 1) + 1e-12 * v  # + gmin
        worst = max(worst, abs(i - ref) / ref)
    assert worst < 1e-3, worst
    return f"SPICE diode vs. Shockley, worst {worst:.1e} relative"


def check_thermal_noise() -> str:
    from .core.analysis.noise import output_noise
    from .core.analysis.op import solve_op
    from .core.circuit.circuit import Circuit

    c = Circuit(temperature=27.0)
    c.resistor("r1", "a", "0", 1e3)
    system = c.compile()
    res = output_noise(system, solve_op(system).x, [1e3, 1e6], "a")
    ref = 4 * 1.380649e-23 * 300.15 * 1e3
    err = float(np.max(np.abs(res.total / ref - 1)))
    assert err < 1e-9, err
    return f"4kTR of 1 kOhm to {err:.1e}"


def check_harmonic_balance_closed_form() -> str:
    from .core.analysis.hb import Drive, HarmonicBalance, HbSpec
    from .core.analysis.op import solve_op
    from .core.circuit.circuit import Circuit

    a1, a2, a3, amp = 2e-3, 5e-4, 3e-4, 0.8
    c = Circuit()
    c.vsource("vs", "p", "0", dc=0.0, ac=1.0)
    c.osdi("d1", _lib("test_poly_g").device().new_model({"a1": a1, "a2": a2, "a3": a3}), ["p", "0"])
    system = c.compile()
    (sol,) = HarmonicBalance(system, HbSpec((1e6,), (3,)), solve_op(system).x).solve(
        [Drive("vs", 0, amp)]
    )
    fund = -sol.phasor("i(vs)", (1,))
    exact = a1 * amp + 0.75 * a3 * amp**3
    third = -sol.phasor("i(vs)", (3,))
    err = max(abs(fund - exact) / exact, abs(third - a3 * amp**3 / 4) / (a3 * amp**3 / 4))
    assert err < 1e-7, err
    return f"fundamental and 3rd harmonic of a cubic conductance to {err:.1e}"


def _fixture_session(tmp: Path):  # type: ignore[no-untyped-def]
    from .core.scan.layouts import detect_entries
    from .core.scan.scanner import scan_folder
    from .core.session import Session

    d = DATA / "sky130"
    inc = (
        ".option scale=1.0u\n.param mc_mm_switch=0 mc_pr_switch=0\n"
        f'.include "{(d / "lod.spice").as_posix()}"\n'
        f'.include "{(d / "sky130_fd_pr__nfet_01v8__mismatch.corner.spice").as_posix()}"\n'
        f'.include "{(d / "sky130_fd_pr__nfet_01v8__tt.pm3.spice").as_posix()}"\n'
    )
    (tmp / "selftest.lib").write_text(f".lib tt\n{inc}.endl tt\n", encoding="utf-8", newline="\n")
    (entry,) = [e for e in detect_entries(scan_folder(tmp)) if e.kind == "corner-library"]
    return Session(entry, "tt", osdi_dir=_osdi_dir())


def check_bsim4_against_ngspice(tmp: Path) -> str:
    from .core.export.reference import plan_bench
    from .core.testbench import get_bench

    dut = _fixture_session(tmp).instantiate(NFET, {"l": 0.15, "w": 1.0})
    settings = {"vgs": {"start": 0.0, "stop": "vdd", "points": 37}, "vds": [0.1, "0.5*vdd", "vdd"]}
    res = get_bench("mos.id_vgs").run(dut, settings)
    pl = plan_bench("mos.id_vgs", dut, settings)
    ref = np.load(DATA / "golden" / "sky_nfet_id_vgs.npz")
    worst = 0.0
    for sw in pl.sweeps:
        label = f"Id, {sw.key[:3].capitalize()} = {sw.key[4:]} V"
        got, want = res.curve(label).y, pl.pol * ref[f"{sw.key}|i_d"]
        gate = 2e-2 * np.abs(want) + 1e-11  # BSIM4 4.8.3 (OSDI) vs. 4.5 (ngspice built-in)
        assert np.all(np.abs(got - want) <= gate), label
        worst = max(worst, float(np.max(np.abs(got - want) / gate)))
    ac = {"vgs": 1.0, "vds": 0.9, "freq": {"start": 1e6, "stop": 1e12, "points": 61, "log": True}}
    mag = get_bench("mos.mag").run(dut, ac)
    y = np.stack(
        [
            np.stack(
                [mag.curve(f"Re Y{i}{j}").y + 1j * mag.curve(f"Im Y{i}{j}").y for j in (1, 2)], -1
            )
            for i in (1, 2)
        ],
        -2,
    )
    yref = np.load(DATA / "golden" / "sky_nfet_mag.npz")["y|y"]
    big = np.abs(yref).max(axis=(1, 2), keepdims=True)
    yerr = float(np.max(np.abs(y - yref) / big))
    assert yerr < 2e-2, yerr
    return f"sky130 nfet vs. ngspice: Id {worst:.1e} of the gate, Y {yerr:.1e} of the largest entry"


def check_effects_and_report(tmp: Path) -> str:
    from .core.effects import inspect_device, prove
    from .core.export.report import check_self_contained, device_report

    dut = _fixture_session(tmp).instantiate(NFET, {"l": 0.15, "w": 1.0})
    view, table = inspect_device(dut)
    assert view is not None and view.osdi == "bsim4v8" and len(table) > 15
    st = next(s for s in table if s.id == "dibl")
    assert st.status == "modelled" and prove(dut, view, st).ok
    html = device_report(dut, ["mos.op", "mos.id_vgs"])
    problems = check_self_contained(html)
    assert not problems, problems[:3]
    assert html.count("<svg") >= 2, f"{html.count('<svg')} plots, report: {html[-400:]}"
    return f"{len(table)} effects, DIBL proven by perturbation, {len(html) // 1024} kB report"


def check_main_window(tmp: Path) -> str:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    try:
        from PySide6.QtWidgets import QApplication

        from .app.window import MainWindow
    except ImportError as exc:  # a build without the GUI
        raise Skip(str(exc)) from exc
    app = QApplication.instance() or QApplication([])
    w = MainWindow(osdi_dir=_osdi_dir())
    w.show()
    app.processEvents()
    w.close()
    return "main window constructs"


CHECKS: list[tuple[str, Callable[..., str], bool]] = [
    ("compiled OSDI models", check_osdi_libraries, False),
    ("voltage divider and RC low-pass", check_divider_and_rc, False),
    ("two-port conversions", check_two_port_conversions, False),
    ("diode against the Shockley equation", check_diode_against_shockley, False),
    ("thermal noise 4kTR", check_thermal_noise, False),
    ("harmonic balance, cubic conductance", check_harmonic_balance_closed_form, False),
    ("BSIM4 sky130 nfet against ngspice", check_bsim4_against_ngspice, True),
    ("effects engine and HTML report", check_effects_and_report, True),
    ("main window", check_main_window, True),
]


def run(echo: Callable[[str], None] = print) -> list[Outcome]:
    from . import __version__

    echo(f"pdkInspector {__version__} self-test, OSDI models in {_osdi_dir()}")
    outcomes: list[Outcome] = []
    with tempfile.TemporaryDirectory(prefix="pdkinspector-selftest-") as td:
        tmp = Path(td)
        for name, fn, needs_tmp in CHECKS:
            t0 = time.perf_counter()
            try:
                detail = fn(tmp) if needs_tmp else fn()
                ok = True
            except Skip as exc:
                detail, ok = f"skipped: {exc}", True
            except Exception as exc:
                ok = False
                detail = f"{type(exc).__name__}: {exc}\n{traceback.format_exc(limit=3)}"
            dt = time.perf_counter() - t0
            outcomes.append(Outcome(name, ok, detail, dt))
            echo(f"  {'PASS' if ok else 'FAIL'}  {name:42s} {dt:5.1f} s  {detail}")
    failed = [o for o in outcomes if not o.ok]
    digest = hashlib.sha256()
    for f in sorted(_osdi_dir().glob("*.osdi")):
        digest.update(f.read_bytes())
    echo(f"OSDI library set sha256 {digest.hexdigest()[:16]}")
    echo("self-test " + ("PASSED" if not failed else f"FAILED ({len(failed)} of {len(outcomes)})"))
    return outcomes


def main() -> int:
    return 0 if all(o.ok for o in run()) else 1


if __name__ == "__main__":
    sys.exit(main())
