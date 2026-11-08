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


def select(w: MainWindow, name: str) -> None:
    for i in range(w.tree.topLevelItemCount()):
        top = w.tree.topLevelItem(i)
        assert top is not None
        for j in range(top.childCount()):
            child = top.child(j)
            if child is not None and child.text(0) == name:
                w.tree.setCurrentItem(child)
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
    panel.mode.setCurrentText("Temperatures")
    panel.values.setText("0, 27, 100")
    panel.run()
    window.wait()
    tab = window.current_tab()
    assert tab is not None and tab.result is not None
    assert tab.result.provenance["overlay"] == ["0 °C", "27 °C", "100 °C"]
    panel.diff_box.setChecked(True)
    panel.run()
    window.wait()
    assert tab.result.provenance["difference"]
    panel.mode.setCurrentText("Compact model")
    panel.run()
    assert "no alternative" in panel.status.text()
    # pin: the curves of the current bench survive a change of the device
    window.run_current()
    window.wait()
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
