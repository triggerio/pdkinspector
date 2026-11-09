"""Offscreen smoke test of the main window (FR-GUI-01..05)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")
pytest.importorskip("pyqtgraph")

from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QApplication

from pdkinspector.app.window import MainWindow

from ..conftest import OSDI_DIR

LIB = """\
.lib tt
.model dm d is=1e-14 cjo=1p vj=0.7 m=0.5
.subckt dio_a a k
d1 a k dm
.ends
.subckt cap_rs p n
r1 p x 10
c1 x n 1p
.ends
.endl tt
"""


@pytest.fixture(scope="module")
def app() -> QApplication:
    return QApplication.instance() or QApplication([])  # type: ignore[return-value]


@pytest.fixture
def window(app: QApplication, tmp_path: Path) -> MainWindow:
    folder = tmp_path / "pdk"
    folder.mkdir()
    (folder / "synthetic.lib").write_text(LIB, encoding="utf-8", newline="\n")
    w = MainWindow(
        osdi_dir=OSDI_DIR, settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    )
    w.open_folder(str(folder))
    w.wait()
    return w


def _devices(w: MainWindow) -> list:  # type: ignore[type-arg]
    """Every device item of the tree (folder > class > device or class > device)."""
    out = []
    stack = [w.tree.topLevelItem(i) for i in range(w.tree.topLevelItemCount())]
    while stack:
        it = stack.pop(0)
        if it is None:
            continue
        if it.data(0, Qt.ItemDataRole.UserRole):
            out.append(it)
        stack += [it.child(j) for j in range(it.childCount())]
    return out


def select(w: MainWindow, name: str, folder: str | None = None) -> None:
    for it in _devices(w):
        data = it.data(0, Qt.ItemDataRole.UserRole)
        if data[2] == name and (folder is None or data[0] == folder):
            w.tree.setCurrentItem(it)
            return
    raise AssertionError(name)


def test_scan_fills_tree(window: MainWindow) -> None:
    classes = {
        window.tree.topLevelItem(i).text(0)  # type: ignore[union-attr]
        for i in range(window.tree.topLevelItemCount())
    }
    assert {"Diode", "Capacitor"} <= classes


def test_run_diode_and_export(window: MainWindow, tmp_path: Path) -> None:
    select(window, "dio_a")
    window.run_current()
    window.wait()
    tab = window.current_tab()
    assert tab is not None and tab.result is not None
    assert tab.groups, tab.status.text()
    out = tmp_path / "iv.csv"
    window.export_csv(str(out))
    assert out.read_text(encoding="utf-8").startswith("#")
    window.export_plot("png", str(tmp_path / "iv.png"))
    assert (tmp_path / "iv.png").stat().st_size > 1000
    tab.log_y.setChecked(True)
    assert all(g.log_y for g in tab.groups)


def test_switch_tabs_and_cache(window: MainWindow) -> None:
    select(window, "cap_rs")
    for k in range(window.tab_widget.count()):
        window.tab_widget.setCurrentIndex(k)
        window.run_current()
        window.wait()
        tab = window.current_tab()
        assert tab is not None and tab.result is not None, tab.status.text() if tab else ""
    n = len(window.results)
    window.run_current()  # same settings: served from the cache
    assert len(window.results) == n
    assert Qt is not None


def test_bad_settings_are_reported(window: MainWindow) -> None:
    select(window, "dio_a")
    window.settings_edit.setPlainText("[unclosed")
    window.run_current()
    assert window.settings_error.text()


def test_effects_panel_lists_effects_and_proves_one(window: MainWindow) -> None:
    select(window, "dio_a")
    window.run_current()
    window.wait()
    panel = window.effects_panel
    assert panel.table.rowCount() >= 8
    assert "diode" in panel.header.text()
    ids = [s.id for s in panel.table_data]
    assert "series_resistance" in ids and "depletion_capacitance" in ids
    row = ids.index("depletion_capacitance")
    assert panel.table_data[row].status == "modelled"
    panel.prove_row(row)
    window.wait()
    assert "proven" in panel.table.item(row, 4).text()
    assert not panel.table.item(row, 4).text().startswith("NOT")


def test_compare_pin_and_exports(window: MainWindow, tmp_path: Path) -> None:
    select(window, "dio_a")
    window.run_current()
    window.wait()
    panel = window.compare_panel
    panel.sweep_kind.setCurrentText("temperatures")
    panel.sweep_values.setText("0, 27, 100")
    window.run_current()
    window.wait()
    tab = window.current_tab()
    assert tab is not None and tab.result is not None
    assert tab.result.provenance["overlay"] == ["0 °C", "27 °C", "100 °C"]
    assert "sweep 0 °C, 27 °C, 100 °C" in tab.history.entries[-1].label
    panel.delta_box.setCurrentIndex(2)  # relative: Δ against the first sweep value
    window.run_current()
    window.wait()
    assert any(g.group.startswith("Δ") for g in tab.groups)
    window.temp_box.setValue(40.0)  # the comparison is live: it stays on
    window.run_current()
    window.wait()
    assert tab.result.provenance["overlay"] == ["0 °C", "27 °C", "100 °C"]
    panel.add_model_alternative()
    assert "no (further) alternative" in panel.status.text()
    panel.sweep_kind.setCurrentText("none")
    panel.delta_box.setCurrentIndex(0)
    # pin: the curves of the current bench survive a change of the device
    window.run_current()
    window.wait()
    assert "overlay" not in tab.result.provenance
    panel.pin_current()
    assert len(panel.pins) > 0
    window.export_report(str(tmp_path / "r.html"))
    window.wait()
    html = (tmp_path / "r.html").read_text(encoding="utf-8")
    assert "<svg" in html and "http" not in html
    window.export_reference(str(tmp_path / "ref.cir"))  # diode.iv has no reference netlist
    assert "no reference netlist" in window.statusBar().currentMessage()
    assert not (tmp_path / "ref.cir").exists()
    panel.clear_pins()
    assert len(panel.pins) == 0


def test_about_links_the_validation_report(window: MainWindow) -> None:
    text = window.about_text()
    assert "pdkInspector" in text and "GPL" in text
    from pdkinspector.core.paths import validation_report

    report = validation_report()  # present in the repository (docs/validation/<version>)
    assert report is not None and report.exists()
    assert report.as_uri() in text
    assert window.report_act.isEnabled()
    window.show_about()  # opens a non-modal box


def test_fit_columns() -> None:
    from pdkinspector.app.plots import fit_columns

    assert fit_columns(1, 1600, 900) == 1
    assert fit_columns(2, 1600, 900) == 2  # wide area: side by side
    assert fit_columns(2, 800, 1200) == 1  # tall area: stacked
    assert fit_columns(4, 1600, 1000) == 2  # 2 x 2
    assert fit_columns(3, 0, 0) == 1  # not shown yet


def test_fit_to_window_tiles_the_plots(app: QApplication) -> None:
    import numpy as np

    from pdkinspector.app.plots import FIT_MIN_HEIGHT, PLOT_MIN_HEIGHT, BenchTab
    from pdkinspector.core.results import BenchResult, Curve

    x = np.linspace(0.0, 1.0, 11)
    curves = [Curve(f"c{k}", x, x**k, "x", "y", group=f"g{k}") for k in range(4)]
    tab = BenchTab("t", "t")
    tab.resize(1600, 1000)
    tab.show()
    app.processEvents()
    tab.show_result(BenchResult("t", "t", curves=curves))
    lay = tab.body_layout
    assert [lay.getItemPosition(lay.indexOf(g))[:2] for g in tab.groups] == [
        (i, 0) for i in range(4)
    ]
    assert all(g.minimumHeight() == PLOT_MIN_HEIGHT for g in tab.groups)
    tab.groups[0].getPlotItem().vb.setXRange(0.2, 0.3)  # zoomed in
    tab.fit_btn.click()
    app.processEvents()
    assert tab.fit_btn.isChecked()
    assert [lay.getItemPosition(lay.indexOf(g))[:2] for g in tab.groups] == [
        (0, 0),
        (0, 1),
        (1, 0),
        (1, 1),
    ]
    assert all(g.minimumHeight() == FIT_MIN_HEIGHT for g in tab.groups)
    assert all(tab.groups[0].getPlotItem().vb.autoRangeEnabled())
    tab.show_result(BenchResult("t", "t", curves=curves[:2]))  # new result keeps the mode
    assert [lay.getItemPosition(lay.indexOf(g))[:2] for g in tab.groups] == [(0, 0), (0, 1)]
    tab.fit_btn.click()
    assert [lay.getItemPosition(lay.indexOf(g))[:2] for g in tab.groups] == [(0, 0), (1, 0)]
    assert all(g.minimumHeight() == PLOT_MIN_HEIGHT for g in tab.groups)
    tab.close()


def test_plots_are_tall_and_markers_read_the_curve(window: MainWindow) -> None:
    from pdkinspector.app.plots import PLOT_MIN_HEIGHT

    select(window, "dio_a")
    window.run_current()
    window.wait()
    tab = window.current_tab()
    assert tab is not None and tab.groups
    g = tab.groups[0]
    assert g.minimumHeight() == PLOT_MIN_HEIGHT >= 400
    c = g.curves[0]
    x0 = float(c.x[len(c.x) // 3])
    x1 = float(c.x[2 * len(c.x) // 3])
    tab.marker_btn.setChecked(True)
    assert tab.placing == "marker"
    tab.place_marker(g, x0, float(c.y[len(c.x) // 3]))
    assert tab.placing is None and not tab.marker_btn.isChecked()
    tab.delta_btn.setChecked(True)
    tab.place_marker(g, x1, float(c.y[2 * len(c.x) // 3]), delta=True)
    assert [m.name for m in tab.markers] == ["M1", "D1"]
    assert tab.markers[1].ref == "M1"
    assert tab.marker_table.rowCount() == 2 and tab.marker_table.isVisible() is not None
    vals = tab.marker_values()
    assert vals["M1"][1] == pytest.approx(float(c.y[len(c.x) // 3]))
    assert set(g.marker_items) == {"M1", "D1"}
    # drag M1 beyond the end of the curve: it stays on the curve
    tab.move_marker("M1", 1e9)
    assert tab.markers[0].x == pytest.approx(float(max(c.x)))
    # a log toggle redraws the plot and keeps the markers
    tab.log_y.setChecked(True)
    assert set(tab.groups[0].marker_items) == {"M1", "D1"}
    tab.clear_markers()
    assert not tab.markers and tab.marker_table.rowCount() == 0


def test_history_records_runs_and_steps_back(window: MainWindow) -> None:
    select(window, "dio_a")
    window.run_current()
    window.wait()
    tab = window.current_tab()
    assert tab is not None
    first = tab.result
    window.temp_box.setValue(80.0)
    window.run_current()
    window.wait()
    second = tab.result
    assert second is not first and len(tab.history) == 2
    assert "80 °C" in tab.history.entries[-1].label
    assert tab.back_btn.isEnabled() and not tab.fwd_btn.isEnabled()
    tab.step_history(-1)
    assert tab.result is first and tab.fwd_btn.isEnabled()
    tab.overlay_history.setChecked(True)  # the other run is drawn behind
    assert any(g.history for g in tab.groups)
    tab.step_history(+1)
    assert tab.result is second
    # the same run again moves to the end instead of adding an entry
    window.temp_box.setValue(27.0)
    window.run_current()
    window.wait()
    assert len(tab.history) == 2 and tab.result is first


def test_compare_with_another_device(window: MainWindow) -> None:
    select(window, "dio_a")
    panel = window.compare_panel
    # the synthetic library has one diode and one folder: nothing to compare with
    assert panel.add_device.count() == 0 and panel.add_folder.count() == 0
    panel.add_fixed_device()
    assert "no other device" in panel.status.text()
    panel.add_counterpart()
    assert "open another folder" in panel.status.text()
    assert len(panel.subjects) == 1


def test_hicum_demo_against_its_l0_counterpart(app: QApplication, tmp_path: Path) -> None:
    from ..conftest import REPO

    w = MainWindow(
        osdi_dir=OSDI_DIR, settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    )
    w.open_folder(str(REPO / "examples" / "hicum_demo"))
    w.wait()
    select(w, "npn_hicum")
    w.tab_widget.setCurrentWidget(w.tabs_by_bench["bjt.beta"])
    w.run_current()
    w.wait()
    tab = w.current_tab()
    assert tab is not None and tab.result is not None and tab.groups, tab.status.text()
    panel = w.compare_panel
    labels = [panel.add_device.itemText(k) for k in range(panel.add_device.count())]
    assert labels == ["npn_hicum_5t", "npn_hicum_l0"]
    panel.add_device.setCurrentIndex(1)
    panel.add_fixed_device()
    w.run_current()
    w.wait()
    assert tab.result.provenance["overlay"] == ["npn_hicum", "npn_hicum_l0"]
    assert tab.history.entries[-1].label.startswith("compare npn_hicum / npn_hicum_l0")
    # the fixed device stays when the selection changes; hidden subjects are not run
    select(w, "npn_hicum_5t")
    w.tab_widget.setCurrentWidget(w.tabs_by_bench["bjt.beta"])
    w.run_current()
    w.wait()
    tab = w.current_tab()
    assert tab is not None and tab.result is not None
    assert tab.result.provenance["overlay"] == ["npn_hicum_5t", "npn_hicum_l0"]
    panel.set_shown(1, False)
    w.run_current()
    w.wait()
    assert "overlay" not in tab.result.provenance
    w.close()


def _tree_items(w: MainWindow) -> dict[tuple[str, str], str]:
    """``(folder, device) -> column "vs" text`` of every device in the tree."""
    return {(it.data(0, Qt.ItemDataRole.UserRole)[0], it.text(0)): it.text(1) for it in _devices(w)}


def test_pdk_version_b_in_plots_tree_and_summary(app: QApplication, tmp_path: Path) -> None:
    """VER-PDKV-05: open B as a new version, A/B plots that stay on, Δ plots, tree badges,
    summary export."""
    from pdkinspector.core.export.report import check_self_contained

    from ..versions_fixture import write_versions

    pa, pb = write_versions(tmp_path)
    w = MainWindow(
        osdi_dir=OSDI_DIR, settings=QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    )
    w.open_folder(str(pa))
    w.wait()
    assert w.version_pair() is None and w.tree.isColumnHidden(1)
    w.open_version_b(str(pb))
    w.wait()
    assert w.workspace.version_of == {"pdk_b": "pdk_a"} and not w.tree.isColumnHidden(1)
    panel = w.compare_panel
    assert [s.kind() for s in panel.subjects] == ["selection", "counterpart"]
    items = _tree_items(w)
    assert items[("pdk_a", "npn_hicum")] == "changed" and items[("pdk_a", "npn_hicum_5t")] == "="
    assert items[("pdk_a", "res_gone")] == "missing" and items[("pdk_b", "res_new")] == "new"
    assert items[("pdk_b", "npn_hicum")] == "changed"

    select(w, "npn_hicum", "pdk_a")
    w.tab_widget.setCurrentWidget(w.tabs_by_bench["bjt.gummel"])
    w.run_current()
    w.wait()
    tab = w.current_tab()
    assert tab is not None and tab.result is not None, tab.status.text()
    assert {c.variant for c in tab.result.curves} == {"pdk_a", "pdk_b"}, tab.status.text()
    assert any(k.startswith("Δ ") for k in tab.result.scalars)
    assert tab.history.entries[-1].label.startswith("compare pdk_a / pdk_b")

    panel.delta_box.setCurrentIndex(2)  # relative difference
    w.run_current()
    w.wait()
    assert any(g.group.startswith("Δ") for g in tab.groups)

    select(w, "npn_hicum_l0", "pdk_a")  # another device: the counterpart follows
    w.tab_widget.setCurrentWidget(w.tabs_by_bench["bjt.gummel"])
    w.run_current()
    w.wait()
    tab = w.current_tab()
    assert tab is not None and tab.result is not None
    assert {c.variant for c in tab.result.curves} == {"pdk_a", "pdk_b"}
    assert any(c.group.startswith("Δ") for c in tab.result.curves)
    w.corner_box.setCurrentText("hbt_wcs")  # renamed in B
    w.run_current()
    w.wait()
    assert "pdk_b: no corner hbt_wcs" in tab.result.notes

    vpanel = w.versions_panel
    assert vpanel.table.rowCount() == 5  # 3 changed, 1 missing, 1 new
    vpanel.only_changed.setChecked(False)
    assert vpanel.table.rowCount() == 8
    out = tmp_path / "summary.html"
    vpanel.export_html(str(out))
    w.wait()
    assert vpanel.diff is not None and vpanel.diff.level == "electrical"
    text = out.read_text(encoding="utf-8")
    assert check_self_contained(text) == [] and "npn_hicum" in text

    row = next(
        r
        for r in range(vpanel.table.rowCount())
        if vpanel.table.item(r, 0).text() == "res_poly"  # type: ignore[union-attr]
    )
    vpanel._row_activated(row, 0)
    assert w.device is not None and w.device.name == "res_poly" and w.sel_folder == "pdk_a"

    w.close_folder("pdk_b")
    assert w.version_pair() is None and w.tree.isColumnHidden(1)
    assert ("pdk_b", "res_new") not in _tree_items(w)
    assert [s.kind() for s in panel.subjects] == ["selection"]
    w.close()


DIODES_B = """\
.lib typical
.model dx d is=2e-14 cjo=2p vj=0.7 m=0.5
.subckt diode_x anode cathode
d1 anode cathode dx
.ends
.endl typical
"""


def test_devices_of_two_pdks(window: MainWindow, tmp_path: Path) -> None:
    """VER-CMP-05: a second PDK folder, the counterpart by class, corner mapping, the
    comparison report."""
    from pdkinspector.core.export.report import check_self_contained

    other = tmp_path / "other_pdk"
    other.mkdir()
    (other / "diodes.lib").write_text(DIODES_B, encoding="utf-8", newline="\n")
    window.open_folder(str(other))
    window.wait()
    assert list(window.workspace.folders) == ["pdk", "other_pdk"]
    assert window.workspace.version_of == {}  # another PDK, not a version
    select(window, "dio_a", "pdk")
    panel = window.compare_panel
    folders = [panel.add_folder.itemText(k) for k in range(panel.add_folder.count())]
    assert folders == ["other_pdk"]
    panel.add_counterpart("other_pdk")
    window.run_current()
    window.wait()
    tab = window.current_tab()
    assert tab is not None and tab.result is not None, tab.status.text()
    assert tab.result.provenance["overlay"] == ["dio_a (pdk)", "diode_x (other_pdk)"]
    assert "diode_x: corner typical for tt" in tab.result.notes
    # the user's choice of counterpart is remembered for the pair of folders
    assert not panel.match_box.isEnabled()  # no row selected
    panel.table.selectRow(1)
    assert panel.match_box.isEnabled() and panel.match_box.currentData() == (
        "diodes.lib",
        "diode_x",
    )
    panel._match_chosen()
    assert window.workspace.matches[("pdk", "dio_a", "other_pdk")] == ("diodes.lib", "diode_x")
    assert "diode_x" in str(window.qsettings.value("matches"))
    panel.table.selectRow(0)
    assert not panel.match_box.isEnabled()  # the selection itself has no choice
    out = tmp_path / "cmp.html"
    window.export_comparison_report(str(out))
    window.wait()
    html = out.read_text(encoding="utf-8")
    assert check_self_contained(html) == [] and "diode_x" in html and "<svg" in html
    window.close_folder("other_pdk")
    assert [s.kind() for s in panel.subjects] == ["selection"]
