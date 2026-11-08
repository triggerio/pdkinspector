# SPDX-License-Identifier: GPL-3.0-or-later
# ruff: noqa: E501
"""Validation report (VERIFICATION §7): runs the whole test suite and writes

* ``docs/validation/<version>/summary.md``  (committed: the documented accuracy reference),
* ``docs/validation/<version>/report.html`` (self-contained: tables and overlay/error plots).

``uv run python -m tools.validation_report [--no-run]`` (``--no-run`` reuses the last JUnit file).
The measured deviations are the "worst ..." lines the reference comparisons print; the
tolerances are in the tests and in VERIFICATION §4.
"""

from __future__ import annotations

import html
import json
import platform
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BUILD = REPO / "build" / "validation"

#: test module -> (verification area, requirement ids)
AREAS = {
    "test_osdi_loader": ("OSDI loader", "VER-OSDI-01…04"),
    "test_osdi_vacask": ("Single OSDI instances vs. VACASK", "VER-OSDI-01…04"),
    "test_circuit_linear": ("Linear circuits, analytic", "VER-UNIT-LIN"),
    "test_circuit_nonlinear": ("Nonlinear DC/AC, analytic", "VER-UNIT-LIN"),
    "test_twoport": ("Two-port conversions", "VER-UNIT-2P"),
    "test_circuits_vacask": ("Hand-written circuits vs. VACASK", "VER-REF-DC/AC"),
    "test_ngspice_diode": ("Diode vs. ngspice", "VER-REF-DC"),
    "test_netlist_frontend": ("Netlist front-end", "VER-PARSE"),
    "test_netlist_expr": ("Expression language", "VER-PARSE"),
    "test_netlist_modelmap": ("Model mapping", "VER-PARSE"),
    "test_behavioral": ("Behavioural R/C (expressions of node voltages)", "VER-PARSE, DISC-016"),
    "test_netlist_vs_ngspice": ("Netlist front-end vs. ngspice", "VER-PARSE"),
    "test_parse_pdks": ("Parse / elaborate the full PDKs", "VER-PARSE-05"),
    "test_scan": ("Folder scanner", "VER-CAT"),
    "test_catalog": ("Device catalogue", "VER-CAT"),
    "test_catalog_pdks": ("Catalogue of the PDKs (frozen)", "VER-CAT-01/02"),
    "test_testbench": ("Test benches and self-checks", "VER-SELF"),
    "test_export_selfcheck": ("Export and self-checks", "VER-EXP-01, VER-SELF"),
    "test_bench_vs_ngspice": ("DC / AC benches vs. ngspice", "VER-REF-DC/AC"),
    "test_noise": ("Noise, analytic", "VER-UNIT-NOISE"),
    "test_noise_vs_ngspice": ("Noise vs. ngspice", "VER-REF-NOISE"),
    "test_hb": ("Harmonic balance, closed forms", "VER-UNIT-NL"),
    "test_metrics": ("Linearity metrics", "VER-UNIT-NL-06"),
    "test_hb_vs_vacask": ("Harmonic balance vs. VACASK", "VER-REF-HB"),
    "test_effects": ("Effects rules", "VER-EFF-01…03"),
    "test_effects_pdks": ("Effects on the PDK devices", "VER-EFF-01"),
    "test_compare_export": ("Comparison, reports, reference netlists", "VER-EXP-02/03"),
    "test_compare_pdks": ("Model comparison on PDK devices", "FR-CMP"),
    "test_selftest": ("Installation self-test", "VER-PKG-01"),
    "test_budgets": ("Performance budgets", "VER-PKG-02"),
    "test_window": ("GUI smoke tests (offscreen)", "FR-GUI"),
}


@dataclass
class Case:
    module: str
    name: str
    status: str  # passed, failed, skipped, error
    seconds: float
    out: str = ""


@dataclass
class Area:
    title: str
    ids: str
    cases: list[Case] = field(default_factory=list)

    def count(self, status: str) -> int:
        return sum(c.status == status for c in self.cases)


def run_tests() -> Path:
    BUILD.mkdir(parents=True, exist_ok=True)
    xml = BUILD / "junit.xml"
    cmd = [sys.executable, "-m", "pytest", "-q", f"--junitxml={xml}", "-o", "junit_logging=system-out",
           "-o", "junit_log_passing_tests=true", "-p", "no:cacheprovider"]  # fmt: skip
    subprocess.run(cmd, cwd=REPO, check=False)
    return xml


def parse(xml: Path) -> list[Case]:
    out: list[Case] = []
    for tc in ET.parse(xml).getroot().iter("testcase"):
        module = tc.get("classname", "").split(".")[-1] if tc.get("classname") else ""
        status = "passed"
        for child in tc:
            if child.tag in ("failure", "error"):
                status = "failed"
            elif child.tag == "skipped":
                status = "skipped"
        so = tc.find("system-out")
        out.append(Case(module, tc.get("name", ""), status, float(tc.get("time", 0)),
                        so.text or "" if so is not None else ""))  # fmt: skip
    return out


def group(cases: list[Case]) -> dict[str, Area]:
    areas: dict[str, Area] = {}
    for c in cases:
        title, ids = AREAS.get(c.module, (c.module, ""))
        areas.setdefault(title, Area(title, ids)).cases.append(c)
    return areas


NOTE = (
    "Each line is the largest relative deviation of any point, as printed by the comparison test. "
    "The pass criterion of the test is |difference| <= rel * |reference| + abs (VERIFICATION §4), "
    "so small currents can deviate more in relative terms than the gate suggests, and cases "
    "with a documented model difference (BSIM4 4.8.3 vs. 4.5, VBIC, excess phase: see the "
    "discrepancy log) are compared against wider tiers."
)
WORST = re.compile(r"^(?P<what>[^\n:]+): (?P<rest>(worst|.*worst).*)$", re.M)


def deviations(cases: list[Case]) -> list[tuple[str, str]]:
    """The ``name: worst ...`` lines printed by the reference comparisons."""
    rows: list[tuple[str, str]] = []
    for c in cases:
        for m in WORST.finditer(c.out):
            rows.append((f"{c.module}::{m.group('what').strip()}", m.group("rest").strip()))
    return rows


def discrepancies() -> list[tuple[str, str]]:
    path = REPO / "docs" / "validation" / "discrepancies.md"
    if not path.exists():
        return []
    return re.findall(r"^#+\s*(DISC-\d+)[:\s-]*(.*)$", path.read_text("utf-8"), re.M)


def tools() -> dict[str, str]:
    out: dict[str, str] = {}
    for rel, key in (("tests/golden/bench/meta.json", "ngspice (benches, noise)"),):
        p = REPO / rel
        if p.exists():
            out[key] = str(json.loads(p.read_text("utf-8")).get("simulator", "?"))
    hb = REPO / "tests/golden/hb/meta.json"
    if hb.exists():
        t = next(iter(json.loads(hb.read_text("utf-8")).values())).get("tools", {})
        out.update({f"{k} (HB, circuits)": v for k, v in t.items()})
    return out


# --- plots ------------------------------------------------------------------------------------
def plots() -> list[tuple[str, str]]:
    """Overlay / error plots (inline SVG) of two reference comparisons that run without .pdk."""
    import matplotlib

    matplotlib.use("Agg", force=False)
    import matplotlib.pyplot as plt
    import numpy as np

    from pdkinspector.core.export.report import strip_svg
    from pdkinspector.core.testbench import get_bench
    from tools.refsim.bench_cases import CASE_BY_NAME, build_session

    out: list[tuple[str, str]] = []

    def svg(fig) -> str:  # type: ignore[no-untyped-def]
        import io

        buf = io.StringIO()
        fig.savefig(buf, format="svg", metadata={"Date": None})
        plt.close(fig)
        return strip_svg(buf.getvalue())

    case = CASE_BY_NAME["sky_nfet_id_vgs"]
    dut = build_session(case).instantiate(case.device, case.params)
    res = get_bench(case.bench).run(dut, case.settings)
    ref = np.load(REPO / "tests/golden/bench/sky_nfet_id_vgs.npz")
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(6.4, 5.4), sharex=True)
    for key in sorted({k.split("|")[0] for k in ref.files}):
        label = f"Id, {key[:3].capitalize()} = {key[4:]} V"
        c = res.curve(label)
        r = ref[f"{key}|i_d"]
        ax1.semilogy(c.x, np.abs(c.y), label=f"pdkInspector {label}")
        ax1.semilogy(c.x, np.abs(r), "k.", ms=3)
        ax2.semilogy(c.x, np.abs(c.y - r) / np.maximum(np.abs(r), 1e-30) + 1e-12)
    ax1.set_ylabel("|Id| [A] (dots: ngspice)")
    ax2.set_ylabel("relative deviation")
    ax2.set_xlabel("Vgs [V]")
    ax1.legend(fontsize=7)
    ax1.set_title("sky130 nfet 1 um/0.15 um, BSIM4 4.8.3 (OSDI) vs. ngspice built-in 4.5")
    out.append(("Id-Vgs, engine vs. ngspice", svg(fig)))

    from tools.refsim.hb_cases import CASE_BY_NAME as HB_CASES
    from tools.refsim.hb_cases import GOLDEN, build_case, engine_solutions

    hc = HB_CASES["nfet_2tone"]
    _, rig = build_case(hc)
    sols = engine_solutions(hc, rig)
    gold = np.load(GOLDEN / "nfet_2tone.npz")
    k = len(sols) - 1
    freq = gold[f"{k}|freq"]
    name = "i(v_d)"
    ours = []
    for f in freq[1:]:
        idx = next(i for i in sols[k].indices if abs(abs(np.dot(i, hc.tones)) - f) < 1e-3)
        ours.append(abs(sols[k].phasor(name, idx)))
    ref_mag = np.abs(gold[f"{k}|{name}"][1:])
    fig, ax = plt.subplots(figsize=(6.4, 3.8))
    ax.semilogy(freq[1:] / 1e9, np.maximum(ours, 1e-30), "o", label="pdkInspector")
    ax.semilogy(freq[1:] / 1e9, np.maximum(ref_mag, 1e-30), "x", label="VACASK hb")
    ax.set_xlabel("f [GHz]")
    ax.set_ylabel("|I(vd)| [A]")
    ax.legend()
    ax.set_title(f"sky130 nfet two-tone HB at {hc.levels_dbm[k]:g} dBm per tone")
    out.append(("Two-tone HB spectrum, engine vs. VACASK", svg(fig)))
    return out


# --- output -------------------------------------------------------------------------------------
def render(cases: list[Case], version: str) -> tuple[str, str]:
    areas = group(cases)
    total = len(cases)
    ok = sum(c.status == "passed" for c in cases)
    skipped = sum(c.status == "skipped" for c in cases)
    failed = total - ok - skipped
    bench = REPO / "docs" / "validation" / "benchmarks.json"
    bm = json.loads(bench.read_text("utf-8")) if bench.exists() else {}
    devs = deviations(cases)
    discs = discrepancies()
    env = {
        "pdkInspector": version,
        "date": datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC"),
        "Python": platform.python_version(),
        "platform": f"{platform.system()} {platform.release()}",
        **tools(),
    }
    md = [f"# pdkInspector {version}: validation summary", ""]
    md += [f"{k}: {v}  " for k, v in env.items()] + [""]
    md += [f"**{ok} of {total} tests passed, {failed} failed, {skipped} skipped.**", ""]
    md += ["| Area | Requirements | Passed | Failed | Skipped |", "|---|---|---|---|---|"]
    for a in areas.values():
        md.append(f"| {a.title} | {a.ids} | {a.count('passed')} | {a.count('failed')} | "
                  f"{a.count('skipped')} |")  # fmt: skip
    if devs:
        md += ["", "## Measured deviations from the reference simulators", "", NOTE, "",
               "| Case | Result |", "|---|---|"]  # fmt: skip
        md += [f"| {w} | {r} |" for w, r in devs]
    if bm:
        md += [
            "",
            "## Performance (VER-PKG-02)",
            "",
            "| Budget | Budget [s] | Measured [s] |",
            "|---|---|---|",
        ]
        md += [f"| {k} | {bm['budgets'][k]} | {v} |" for k, v in bm["seconds"].items()]
        md += ["", f"Reference machine: {bm['machine']}, Python {bm['python']}."]
    if discs:
        md += ["", "## Known discrepancies", ""] + [f"* **{i}** {t}" for i, t in discs]
    md += [
        "",
        "Skipped tests need the PDK copy in `.pdk/` or system features not present here.",
        "",
    ]
    summary = "\n".join(md)

    def esc(s: object) -> str:
        return html.escape(str(s))

    page = [f"<!doctype html><html lang='en'><head><meta charset='utf-8'><title>pdkInspector {esc(version)} validation</title>",
            "<style>body{font-family:system-ui,Arial,sans-serif;max-width:1000px;margin:2em auto;line-height:1.4}"
            "table{border-collapse:collapse;font-size:.9em}td,th{border:1px solid #ccc;padding:.2em .6em;text-align:left}"
            "th{background:#f2f2f2}.bad{color:#b00020}.ok{color:#2e7d32}svg{max-width:100%;height:auto}</style></head><body>",
            f"<h1>pdkInspector {esc(version)}: validation report</h1>",
            "<table>" + "".join(f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in env.items()) + "</table>",
            f"<p><b class='{'ok' if not failed else 'bad'}'>{ok} of {total} tests passed, {failed} failed, "
            f"{skipped} skipped.</b></p><h2>Areas</h2><table><tr><th>Area</th><th>Requirements</th><th>Passed</th>"
            "<th>Failed</th><th>Skipped</th></tr>"]  # fmt: skip
    for a in areas.values():
        page.append(f"<tr><td>{esc(a.title)}</td><td>{esc(a.ids)}</td><td>{a.count('passed')}</td>"
                    f"<td class='{'bad' if a.count('failed') else ''}'>{a.count('failed')}</td>"
                    f"<td>{a.count('skipped')}</td></tr>")  # fmt: skip
    page.append("</table>")
    if devs:
        page.append(
            "<h2>Measured deviations from the reference simulators</h2>"
            f"<p>{esc(NOTE)}</p><table><tr><th>Case</th><th>Result</th></tr>"
        )
        page += [f"<tr><td>{esc(w)}</td><td>{esc(r)}</td></tr>" for w, r in devs]
        page.append("</table>")
    try:
        for title, svg_text in plots():
            page.append(f"<h2>{esc(title)}</h2>{svg_text}")
    except Exception as exc:
        page.append(f"<p class='bad'>plots failed: {esc(exc)}</p>")
    if bm:
        page.append(
            "<h2>Performance</h2><table><tr><th>Budget</th><th>Budget [s]</th><th>Measured [s]</th></tr>"
        )
        page += [
            f"<tr><td>{esc(k)}</td><td>{bm['budgets'][k]}</td><td>{v}</td></tr>"
            for k, v in bm["seconds"].items()
        ]
        page.append("</table>")
    if discs:
        page.append(
            "<h2>Known discrepancies</h2><ul>"
            + "".join(f"<li><b>{esc(i)}</b> {esc(t)}</li>" for i, t in discs)
            + "</ul>"
        )
    page.append("</body></html>")
    return summary, "\n".join(page)


def main(argv: list[str]) -> int:
    from pdkinspector import __version__

    xml = BUILD / "junit.xml" if "--no-run" in argv else run_tests()
    cases = parse(xml)
    summary, report = render(cases, __version__)
    out = REPO / "docs" / "validation" / __version__
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text(summary + "\n", encoding="utf-8", newline="\n")
    (out / "report.html").write_text(report, encoding="utf-8", newline="\n")
    failed = sum(c.status == "failed" for c in cases)
    print(f"{len(cases)} tests, {failed} failed -> {out}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
