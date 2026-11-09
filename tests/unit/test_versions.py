# SPDX-License-Identifier: GPL-3.0-or-later
"""PDK version comparison (FR-PDKV-01…05, VERIFICATION §3.13: VER-PDKV-01…04)."""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pytest

from pdkinspector.cli import main
from pdkinspector.core.compare import (
    Comparison,
    Selection,
    Subject,
    merge_results,
    run_comparison,
)
from pdkinspector.core.export.report import check_self_contained
from pdkinspector.core.export.version_report import version_report
from pdkinspector.core.results import BenchResult, Curve
from pdkinspector.core.testbench import get_bench
from pdkinspector.core.versions import (
    ADDED,
    CHANGED,
    FAILED,
    IDENTICAL,
    REMOVED,
    VersionDiff,
    compare_versions,
    curve_deviation,
    netlist_changes,
    summary_benches,
)
from pdkinspector.core.workspace import PdkFolder, Workspace, load_folder, pair_libraries

from ..conftest import OSDI_DIR
from ..versions_fixture import VTH0_SHIFT, write_versions

NFET = "sky130_fd_pr__special_nfet_01v8"  # the catalogue's name of the fixture's nfet
HIC, MOS = "hicum/hicum_demo.lib", "mos/pdk.lib"


@pytest.fixture(scope="module")
def versions(tmp_path_factory: pytest.TempPathFactory) -> tuple[PdkFolder, PdkFolder]:
    pa, pb = write_versions(tmp_path_factory.mktemp("versions"))
    return load_folder(pa, OSDI_DIR, label="A"), load_folder(pb, OSDI_DIR, label="B")


@pytest.fixture(scope="module")
def model_diff(versions: tuple[PdkFolder, PdkFolder]) -> VersionDiff:
    return compare_versions(*versions, level="model")


def _status(diff: VersionDiff) -> dict[str, str]:
    return {d.name: d.status for d in diff.devices}


# --- VER-PDKV-01: matching and static diff -------------------------------------------------------
def test_libraries_and_corners_are_paired(model_diff: VersionDiff) -> None:
    libs = {lib.key_a: lib for lib in model_diff.libraries}
    assert set(libs) == {HIC, MOS} and all(lib.key_b == lib.key_a for lib in libs.values())
    assert libs[HIC].corners_removed == ["hbt_wcs"] and libs[HIC].corners_added == ["hbt_slow"]
    assert libs[HIC].corner_a == libs[HIC].corner_b == "hbt_typ"
    assert not libs[MOS].corners_added and not libs[MOS].corners_removed


def test_planned_changes_are_found_and_nothing_else(model_diff: VersionDiff) -> None:
    assert {f.path: f.status for f in model_diff.files} == {
        "hicum/hicum_demo.lib": CHANGED,
        "hicum/hicum_demo_mod.lib": CHANGED,
        "mos/caps.spice": CHANGED,
        "mos/models/sky130_fd_pr__nfet_01v8__tt.pm3.spice": CHANGED,
        "mos/passives.spice": CHANGED,
    }
    assert _status(model_diff) == {
        "npn_hicum": CHANGED,
        "npn_hicum_5t": IDENTICAL,
        "npn_hicum_l0": IDENTICAL,
        NFET: CHANGED,
        "res_poly": CHANGED,
        "res_gone": REMOVED,
        "res_new": ADDED,
        "cap_mim": IDENTICAL,  # its file changed (a comment), the device did not
    }
    hic = model_diff.device("npn_hicum")
    assert [(p.kind, p.parameter, p.a, p.b) for p in hic.params] == [
        ("model", "ibeis", "1.328e-19", "1.4608e-19")
    ]
    assert hic.params[0].rel == pytest.approx(0.1)
    assert not hic.interface
    nfet = model_diff.device(NFET)
    assert [(p.kind, p.parameter) for p in nfet.params] == [("model", "vth0")]
    assert float(nfet.params[0].b) - float(nfet.params[0].a) == pytest.approx(VTH0_SHIFT, abs=1e-12)
    res = model_diff.device("res_poly")
    assert [(c.item, c.a, c.b) for c in res.interface] == [("default w", "1", "2")]
    assert not res.params  # the typical geometry sets w: same netlist, nothing to simulate
    assert all(d.preset == "typical" for d in model_diff.devices if d.status == CHANGED)
    assert model_diff.level == "model" and all(not d.benches for d in model_diff.devices)


def test_self_comparison_is_empty(versions: tuple[PdkFolder, PdkFolder]) -> None:
    a = versions[0]
    diff = compare_versions(a, a, level="electrical")
    assert diff.is_empty and not diff.files
    assert all(d.status == IDENTICAL and not d.benches for d in diff.devices)


def test_mirror_image(versions: tuple[PdkFolder, PdkFolder], model_diff: VersionDiff) -> None:
    back = compare_versions(versions[1], versions[0], level="model")
    swap = {ADDED: REMOVED, REMOVED: ADDED}
    assert _status(back) == {n: swap.get(s, s) for n, s in _status(model_diff).items()}
    assert {(f.path, f.sha_a, f.sha_b) for f in back.files} == {
        (f.path, f.sha_b, f.sha_a) for f in model_diff.files
    }
    for d in model_diff.devices:
        if d.status == CHANGED:
            e = back.device(d.name)
            assert [(p.name, p.a, p.b) for p in e.params] == [(p.name, p.b, p.a) for p in d.params]
            assert [(c.item, c.a, c.b) for c in e.interface] == [
                (c.item, c.b, c.a) for c in d.interface
            ]
    lib = next(x for x in back.libraries if x.key_a == HIC)
    assert lib.corners_added == ["hbt_wcs"] and lib.corners_removed == ["hbt_slow"]


def test_library_pairing_by_name_and_leftover(tmp_path: Path) -> None:
    def version(root: str, keys: list[str]) -> PdkFolder:
        return PdkFolder(Path(root), dict.fromkeys(keys))  # type: ignore[arg-type]

    a = version("a", ["x/models.lib", "corner.lib", "old.lib", "gone/one.lib", "gone2/two.lib"])
    b = version("b", ["y/models.lib", "corner.lib", "new.lib"])
    pairs = pair_libraries(a, b)
    assert ("corner.lib", "corner.lib") in pairs and ("x/models.lib", "y/models.lib") in pairs
    # more than one leftover on A's side: nothing is guessed
    assert ("old.lib", None) in pairs and (None, "new.lib") in pairs
    a2 = version("a", ["old.lib"])
    assert pair_libraries(a2, version("b", ["new.lib"])) == [("old.lib", "new.lib")]


def test_netlist_changes_ignore_round_off_and_rank_by_size() -> None:
    ca = {"m1": {"m:vth0": "0.5", "m:u0": "0.03", "m:tox": "4e-09", "nodes": "d g s b"}}
    cb = {"m1": {"m:vth0": repr(0.5 * (1 + 1e-14)), "m:u0": "0.036", "m:tox": "4.4e-09",
                 "nodes": "d g s b", "m:new": "1"}}  # fmt: skip
    ch = netlist_changes(ca, cb)
    assert [c.parameter for c in ch] == ["u0", "tox", "new"]  # vth0: round-off only
    assert ch[0].rel == pytest.approx(0.2) and ch[2].rel is None


# --- VER-PDKV-02: the identical shortcut is sound -------------------------------------------------
def test_identical_devices_simulate_identically(
    versions: tuple[PdkFolder, PdkFolder], model_diff: VersionDiff
) -> None:
    a, b = versions
    same = [d for d in model_diff.devices if d.status == IDENTICAL]
    assert {d.name for d in same} == {"npn_hicum_5t", "npn_hicum_l0", "cap_mim"}
    for d in same:
        sa, sb = a.session(d.library), b.session(d.library)
        assert sa is not None and sb is not None
        dut_a = sa.instantiate(d.name, d.instance_params)
        dut_b = sb.instantiate(d.name, d.instance_params)
        for bid in summary_benches(d.device_class)[:3]:
            ra, rb = get_bench(bid).run(dut_a, None), get_bench(bid).run(dut_b, None)
            assert [c.label for c in ra.curves] == [c.label for c in rb.curves]
            for ca, cb in zip(ra.curves, rb.curves, strict=True):
                assert np.array_equal(ca.y, cb.y, equal_nan=True), (d.name, bid, ca.label)
            assert {k: s.value for k, s in ra.scalars.items()} == {
                k: s.value for k, s in rb.scalars.items()
            }


# --- VER-PDKV-03: electrical level ----------------------------------------------------------------
@pytest.fixture(scope="module")
def electrical(versions: tuple[PdkFolder, PdkFolder]) -> VersionDiff:
    return compare_versions(*versions, level="electrical", devices=[NFET, "npn_hicum", "res_poly"])


def test_vth0_shift_appears_as_vth_shift(electrical: VersionDiff) -> None:
    nfet = electrical.device(NFET)
    id_vgs = next(b for b in nfet.benches if b.bench_id == "mos.id_vgs")
    vth = [s for s in id_vgs.scalars if s.name.startswith("Vth_cc")]
    assert len(vth) == 3
    for s in vth:
        assert s.delta == pytest.approx(VTH0_SHIFT, abs=0.5e-3), s
    op = next(b for b in nfet.benches if b.bench_id == "mos.op")
    assert op.scalars[0].name == "Id" and op.scalars[0].delta < 0  # higher Vth, less current
    assert nfet.worst > electrical.threshold_pct and nfet in electrical.significant()


def test_ibeis_change_lowers_beta(electrical: VersionDiff) -> None:
    hic = electrical.device("npn_hicum")
    op = next(b for b in hic.benches if b.bench_id == "bjt.op")
    s = {x.name: x for x in op.scalars}
    assert s["Ib"].rel_pct == pytest.approx(6.1, abs=1.0)  # ibei is most of the base current
    assert s["beta"].rel_pct < -electrical.threshold_pct
    assert abs(s["Ic"].rel_pct) < 0.1
    beta = next(b for b in hic.benches if b.bench_id == "bjt.beta")
    ranked = {x.name: x.ranked for x in beta.scalars}
    assert ranked == {"beta_max": True, "Ic_at_beta_max": False}  # positions are not ranked
    assert hic.worst < 10.0


def test_identical_netlist_is_not_simulated(electrical: VersionDiff) -> None:
    res = electrical.device("res_poly")
    assert res.status == CHANGED and not res.params and not res.benches


def test_curve_deviation_linear_and_log() -> None:
    x = np.linspace(0.0, 1.0, 11)
    a = Curve("I", x, 1.0 + x)
    b = Curve("I", x, 1.0 + x + 0.02)
    assert curve_deviation(a, b) == pytest.approx(1.0)  # 0.02 of the largest |A| = 2
    la = Curve("Id", x, 1e-9 * 10 ** (6 * x), log_y=True)
    lb = Curve("Id", x, 1.1e-9 * 10 ** (6 * x), log_y=True)
    assert curve_deviation(la, lb) == pytest.approx(10.0)  # pointwise, not of the maximum
    assert math.isnan(curve_deviation(a, Curve("I", x + 5.0, x)))  # no common x range


def test_ab_merge_overlay_delta_and_scalars() -> None:
    x = np.linspace(0.0, 1.0, 5)
    ra = BenchResult("b", "bench", curves=[Curve("Id", x, x, group="Id")])
    rb = BenchResult("b", "bench", curves=[Curve("Id", x, 1.1 * x, group="Id")])
    ra.add_scalar("gm", 2.0, "S")
    rb.add_scalar("gm", 2.2, "S")
    out = merge_results([ra, rb], ["A", "B"])
    assert {c.variant for c in out.curves} == {"A", "B"} and len(out.groups()) == 1
    assert (
        out.scalars["Δ gm"].value == pytest.approx(0.2)
        and "+10 %" in out.scalars["Δ gm"].description
    )
    rel = merge_results([ra, rb], ["A", "B"], delta="relative")
    assert len(rel.groups()) == 2
    dc = next(c for c in rel.curves if c.group.startswith("Δ"))
    assert dc.y_unit == "%" and np.allclose(dc.y[1:], 10.0)
    same = merge_results([ra, ra], ["A", "B"], delta="absolute")
    assert same.scalars["Δ gm"].value == 0.0
    assert np.all(next(c for c in same.curves if c.group.startswith("Δ")).y == 0.0)
    with pytest.raises(ValueError):
        merge_results([ra, rb], ["A", "B"], delta="log")


def version_workspace(versions: tuple[PdkFolder, PdkFolder]) -> Workspace:
    ws = Workspace()
    for f in versions:
        ws.add(f)
    ws.set_version("B", "A")
    return ws


def test_ab_plots_are_a_comparison_with_the_counterpart(
    versions: tuple[PdkFolder, PdkFolder],
) -> None:
    """FR-PDKV-02 as a comparison: the counterpart in B by name, B's gaps are reported."""
    ws = version_workspace(versions)
    cmp = Comparison([Subject(), Subject(folder="B")])

    def run(key: str, device: str, bench: str, corner: str | None = None, **p: float):  # type: ignore[no-untyped-def]
        s = ws.folders["A"].session(key, corner)
        assert s is not None
        return run_comparison(ws, Selection("A", key, device, s.corner, dict(p)), cmp, bench)

    res = run(MOS, NFET, "mos.op", w=1.0, l=0.15)
    assert {c.variant for c in res.curves} <= {"A", "B"} and "Δ Id" in res.scalars
    assert res.notes[0] == "compared: A / B"
    gone = run(MOS, "res_gone", "res.r_vs_v")
    assert gone.notes[0] == "B: res_gone is not in this version"
    assert not any(c.variant for c in gone.curves)
    wcs = run(HIC, "npn_hicum", "bjt.op", "hbt_wcs")
    assert wcs.notes[0] == "B: no corner hbt_wcs"


# --- VER-PDKV-04: HTML summary and CLI -------------------------------------------------------
def test_html_summary_is_self_contained_and_complete(electrical: VersionDiff) -> None:
    import re

    html = version_report(electrical)
    assert check_self_contained(html) == []
    for name in (NFET, "npn_hicum", "res_poly", "hbt_slow", "mos/passives.spice", "vth0"):
        assert name in html, name
    assert html.count("<svg") >= 2
    texts = re.findall(r"<text\b[^>]*>([^<]*)</text>", html)
    assert any("Vgs" in t for t in texts)  # plots carry their text (open defect D-1)
    assert "Largest electrical changes" in html


def test_failed_devices_in_both_versions_do_not_count_as_change(tmp_path: Path) -> None:
    lib = ".lib tt\n.subckt res_bad p n\nr1 p n 'undefined_param'\n.ends\n.endl tt\n"
    for side in ("a", "b"):
        (tmp_path / side).mkdir()
        (tmp_path / side / "x.lib").write_text(lib, encoding="utf-8", newline="\n")
    a = load_folder(tmp_path / "a", OSDI_DIR)
    b = load_folder(tmp_path / "b", OSDI_DIR)
    diff = compare_versions(a, b, level="model")
    (d,) = diff.devices
    assert d.status == FAILED and d.failed_side == "both" and diff.is_empty
    assert d.summary().startswith("fails in A and B")


def test_cli_diff(versions: tuple[PdkFolder, PdkFolder], tmp_path: Path, capsys) -> None:  # type: ignore[no-untyped-def]
    a, b = versions
    out = tmp_path / "diff.html"
    code = main(["diff", str(a.root), str(b.root), "-o", str(out), "-q", "--level", "model"])
    assert code == 0 and out.is_file()
    assert "3 identical, 3 changed, 1 new in B, 1 missing in B" in capsys.readouterr().out
    assert check_self_contained(out.read_text(encoding="utf-8")) == []
    assert main(["diff", str(tmp_path / "nope"), str(b.root), "-o", str(out)]) == 2
    assert main(["diff", str(a.root), str(b.root), "-o", str(out), "--threshold", "0"]) == 2
