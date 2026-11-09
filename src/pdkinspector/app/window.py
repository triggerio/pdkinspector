# SPDX-License-Identifier: GPL-3.0-or-later
"""Main window (FR-GUI-01): device tree, plot tabs, settings, operating point and diagnostics."""

from __future__ import annotations

import json
import logging
import traceback
from pathlib import Path
from typing import Any

import yaml
from PySide6.QtCore import QSettings, Qt, QThreadPool, QTimer, QUrl
from PySide6.QtGui import (
    QAction,
    QBrush,
    QCloseEvent,
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QKeySequence,
)
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDockWidget,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..core.catalog.catalog import Device
from ..core.compare import Selection, Subject, run_comparison, subject_labels
from ..core.export.data import write_csv, write_json
from ..core.export.image import save_plot
from ..core.export.reference import ReferenceExportError, reference_netlist
from ..core.export.report import device_report
from ..core.netlist.expr import evaluate_text
from ..core.paths import default_osdi_dir, default_reference_dir, validation_report
from ..core.reference import ReferenceStore
from ..core.results import BenchResult
from ..core.scan.layouts import EntryPoint
from ..core.scan.scanner import CancelToken, ScanCache, default_cache_path
from ..core.session import Session, SessionError
from ..core.testbench import benches_for, get_bench
from ..core.versions import ADDED, CHANGED, IDENTICAL, REMOVED, VersionDiff, compare_versions
from ..core.workspace import PdkFolder, Workspace, counterpart, load_folder, looks_like_version
from .compare_panel import ComparePanel
from .effects_panel import EffectsPanel
from .plots import BenchTab
from .versions_panel import VersionsPanel
from .workers import Task, TaskRunner

CLASS_LABELS = {
    "mos": "MOSFET",
    "bjt": "BJT / HBT",
    "resistor": "Resistor",
    "capacitor": "Capacitor",
    "diode": "Diode",
    "other": "Other",
}
GEOMETRY_PARAMS = ("l", "w", "nf", "m")
#: text and colour of a device's status in the other version (tree column "vs")
B_BADGES = {
    IDENTICAL: ("=", "#2e7d32"),
    CHANGED: ("changed", "#ef6c00"),
    REMOVED: ("missing", "#b00020"),
    ADDED: ("new", "#1565c0"),
    "failed": ("failed", "#b00020"),
}
DEBOUNCE_MS = 300
#: bench results kept for comparisons (a run that is part of several comparisons runs once)
RUN_CACHE_SIZE = 300


class _LogHandler(logging.Handler):
    def __init__(self, sink: QPlainTextEdit) -> None:
        super().__init__(logging.INFO)
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        self.sink.appendPlainText(f"{record.levelname}: {record.getMessage()}")


class MainWindow(QMainWindow):
    def __init__(
        self,
        osdi_dir: str | Path | None = None,
        reference_dir: str | Path | None = None,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__()
        self.setWindowTitle(f"pdkInspector {__version__}")
        self.resize(1680, 1020)
        self.setAcceptDrops(True)
        self.osdi_dir = Path(osdi_dir) if osdi_dir else default_osdi_dir()
        self.reference = ReferenceStore(reference_dir or default_reference_dir())
        self.qsettings = settings or QSettings("pdkInspector", "pdkInspector")
        self.pool = QThreadPool.globalInstance()
        self.workspace = Workspace()  # the open PDK folders
        self.session: Session | None = None  # the selected device's library at its corner
        self.device: Device | None = None
        self.sel_folder: str | None = None  # folder name and library key of the selection
        self.sel_key: str | None = None
        self.version_diff: VersionDiff | None = None  # of the version pair of the workspace
        self.run_cache: dict[str, BenchResult] = {}
        self.tabs_by_bench: dict[str, BenchTab] = {}
        self.bench_texts: dict[str, str] = {}
        self.active: list[TaskRunner] = []
        self.run_token: CancelToken | None = None
        self.results: dict[tuple[str, str], BenchResult] = {}
        self.duts: dict[tuple[str, str], Any] = {}  # device under test of each result (effects)
        self.debounce = QTimer(self)
        self.debounce.setSingleShot(True)
        self.debounce.setInterval(DEBOUNCE_MS)
        self.debounce.timeout.connect(self.run_current)
        self._build_ui()
        self.log_handler = _LogHandler(self.log)
        logging.getLogger("pdkinspector").addHandler(self.log_handler)

    # --- construction -------------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Device", "vs"])
        self.tree.setColumnHidden(1, True)
        self.tree.headerItem().setToolTip(1, "status of the device in the other version")
        self.tree.itemSelectionChanged.connect(self._device_selected)
        left = QWidget()
        lv = QVBoxLayout(left)
        row = QHBoxLayout()
        open_btn = QPushButton("Open PDK folder...")
        open_btn.setToolTip("adds a folder; several folders (PDKs or versions) can be open")
        open_btn.clicked.connect(self.choose_folder)
        row.addWidget(open_btn)
        lv.addLayout(row)
        self.folder_label = QLabel("no folder")
        self.folder_label.setWordWrap(True)
        lv.addWidget(self.folder_label)
        lv.addWidget(self.tree, 1)

        self.tab_widget = QTabWidget()
        self.tab_widget.currentChanged.connect(lambda _: self._bench_tab_changed())

        right = QWidget()
        rv = QVBoxLayout(right)
        box = QGroupBox("Device")
        form = QFormLayout(box)
        self.device_label = QLabel("-")
        self.corner_box = QComboBox()
        self.corner_box.currentTextChanged.connect(self._corner_changed)
        self.temp_box = QDoubleSpinBox()
        self.temp_box.setRange(-100.0, 300.0)
        self.temp_box.setValue(27.0)
        self.temp_box.setSuffix(" °C")
        self.temp_box.valueChanged.connect(self.schedule_run)
        self.preset_box = QComboBox()
        self.preset_box.addItems(["default", "minimum", "typical", "large"])
        self.preset_box.currentTextChanged.connect(self._preset_changed)
        form.addRow("Device", self.device_label)
        form.addRow("Corner", self.corner_box)
        form.addRow("Temperature", self.temp_box)
        form.addRow("Geometry", self.preset_box)
        self.param_form = QFormLayout()
        self.param_edits: dict[str, QLineEdit] = {}
        form.addRow(self.param_form)
        rv.addWidget(box)
        bench_box = QGroupBox("Test bench settings (YAML, expressions in vdd allowed)")
        bv = QVBoxLayout(bench_box)
        self.settings_edit = QPlainTextEdit()
        self.settings_edit.textChanged.connect(self._settings_edited)
        self.settings_error = QLabel("")
        self.settings_error.setStyleSheet("color: #b00020;")
        reset = QPushButton("Reset to defaults")
        reset.clicked.connect(self._reset_bench_settings)
        bv.addWidget(self.settings_edit, 1)
        bv.addWidget(self.settings_error)
        bv.addWidget(reset)
        rv.addWidget(bench_box, 1)
        run_row = QHBoxLayout()
        self.run_btn = QPushButton("Run")
        self.run_btn.clicked.connect(self.run_current)
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.cancel)
        self.cancel_btn.setEnabled(False)
        run_row.addWidget(self.run_btn)
        run_row.addWidget(self.cancel_btn)
        rv.addLayout(run_row)
        self.overlay_btn = QPushButton("Reference overlay")
        self.overlay_btn.setCheckable(True)
        self.overlay_btn.setEnabled(len(self.reference) > 0)
        self.overlay_btn.toggled.connect(lambda _: self._redraw_current())
        rv.addWidget(self.overlay_btn)

        split = QSplitter()
        split.addWidget(left)
        split.addWidget(self.tab_widget)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([260, 1100, 320])
        self.setCentralWidget(split)

        self.op_table = QTableWidget(0, 2)
        self.op_table.setHorizontalHeaderLabels(["Quantity", "Value"])
        self.checks_view = QPlainTextEdit()
        self.checks_view.setReadOnly(True)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        bottom = QTabWidget()
        bottom.addTab(self.op_table, "Operating point")
        bottom.addTab(self.checks_view, "Checks and diagnostics")
        self.effects_panel = EffectsPanel(
            lambda task, done, busy: self.start(task, done, busy=busy)
        )
        bottom.addTab(self.effects_panel, "Effects")
        self.compare_panel = ComparePanel(self)
        bottom.addTab(self.compare_panel, "Compare")
        self.versions_panel = VersionsPanel(self)
        bottom.addTab(self.versions_panel, "PDK versions")
        bottom.addTab(self.log, "Log")
        dock = QDockWidget("Details", self)
        dock.setWidget(bottom)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)
        self.resizeDocks([dock], [200], Qt.Orientation.Vertical)  # leave the height to the plots

        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setRange(0, 100)
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)
        self._build_menu()

    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("&File")
        act = QAction("&Open PDK folder...", self)
        act.setShortcut(QKeySequence.StandardKey.Open)
        act.triggered.connect(self.choose_folder)
        file_menu.addAction(act)
        self.recent_menu = file_menu.addMenu("Open &recent")
        self._refresh_recent()
        act_b = QAction("Open folder as a new &version of the selected one...", self)
        act_b.setToolTip("pairs libraries and devices by name and compares the two versions")
        act_b.triggered.connect(self.choose_version_b)
        file_menu.addAction(act_b)
        self.close_act = QAction("&Close the selected folder", self)
        self.close_act.triggered.connect(lambda: self.close_folder())
        file_menu.addAction(self.close_act)
        file_menu.addSeparator()
        act_cmp = QAction("Export &comparison report (HTML)...", self)
        act_cmp.triggered.connect(lambda: self.export_comparison_report())
        file_menu.addAction(act_cmp)
        act_sum = QAction("Export PDK &version summary (HTML)...", self)
        act_sum.triggered.connect(lambda: self.versions_panel.export_html())
        file_menu.addAction(act_sum)
        file_menu.addSeparator()
        for text, fn in (
            ("Export data as &CSV...", self.export_csv),
            ("Export plot as &PNG...", lambda: self.export_plot("png")),
            ("Export plot as &SVG...", lambda: self.export_plot("svg")),
            ("Export result as &JSON...", self.export_json),
            ("Export HTML &device report...", self.export_report),
            ("Export &reference netlist (ngspice)...", self.export_reference),
            ("Copy plot to clipboard", self.copy_plot),
        ):
            a = QAction(text, self)
            a.triggered.connect(fn)
            file_menu.addAction(a)
        file_menu.addSeparator()
        quit_act = QAction("&Quit", self)
        quit_act.setShortcut(QKeySequence.StandardKey.Quit)
        quit_act.triggered.connect(self.close)
        file_menu.addAction(quit_act)
        view = self.menuBar().addMenu("&View")
        self.helpers_act = QAction("Show internal helper subcircuits", self, checkable=True)
        self.helpers_act.toggled.connect(lambda _: self._fill_tree())
        view.addAction(self.helpers_act)
        help_menu = self.menuBar().addMenu("&Help")
        about = QAction("&About pdkInspector...", self)
        about.triggered.connect(self.show_about)
        help_menu.addAction(about)
        self.report_act = QAction("Open the &validation report", self)
        self.report_act.setEnabled(validation_report() is not None)
        self.report_act.triggered.connect(self.open_validation_report)
        help_menu.addAction(self.report_act)

    def about_text(self) -> str:
        report = validation_report()
        return (
            f"<b>pdkInspector {__version__}</b><br>Inspector for the compact models of a PDK "
            "(DC, AC, noise, linearity, effects).<br><br>"
            "Free software, GPL-3.0-or-later. Compact models are compiled from the Verilog-A "
            "sources shipped in <i>models/va</i> (licences in THIRD_PARTY_LICENSES.md).<br><br>"
            + (
                f"Accuracy against the reference simulators: <a href='{report.as_uri()}'>"
                "validation report</a>."
                if report is not None
                else "The validation report is not part of this installation."
            )
        )

    def show_about(self) -> None:
        box = QMessageBox(self)
        box.setWindowTitle("About pdkInspector")
        box.setTextFormat(Qt.TextFormat.RichText)
        box.setText(self.about_text())
        box.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        box.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        box.open()  # not exec(): must not block unattended runs

    def open_validation_report(self) -> None:
        report = validation_report()
        if report is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(report)))

    # --- recent folders -----------------------------------------------------------------------
    def _recent(self) -> list[str]:
        v = self.qsettings.value("recent", [])
        return [str(x) for x in (v if isinstance(v, list) else [v] if v else [])]

    def _refresh_recent(self) -> None:
        self.recent_menu.clear()
        for path in self._recent():
            a = QAction(path, self)
            a.triggered.connect(lambda _=False, p=path: self.open_folder(p))
            self.recent_menu.addAction(a)

    def _remember(self, path: str) -> None:
        recent = [p for p in self._recent() if p != path]
        self.qsettings.setValue("recent", [path, *recent][:8])
        self._refresh_recent()

    # --- tasks ---------------------------------------------------------------------------------
    def start(
        self, task: Task, done: Any, *, token: CancelToken | None = None, busy: str = ""
    ) -> None:
        runner = TaskRunner(task, token)
        self.active.append(runner)
        self.cancel_btn.setEnabled(True)
        self.progress.setVisible(True)
        self.progress.setValue(0)
        if busy:
            self.statusBar().showMessage(busy)
        runner.signals.progress.connect(self._progress)

        def finish() -> None:
            if runner in self.active:
                self.active.remove(runner)
            if not self.active:
                self.cancel_btn.setEnabled(False)
                self.progress.setVisible(False)

        def ok(result: Any) -> None:
            finish()
            try:
                done(result)
            except Exception as exc:
                failed(f"{exc}\n{traceback.format_exc()}")

        def failed(msg: str) -> None:
            finish()
            self.log.appendPlainText(msg)
            self.statusBar().showMessage(msg.splitlines()[0], 8000)
            if self.current_tab() is not None:
                self.current_tab().show_message(msg.splitlines()[0], error=True)  # type: ignore[union-attr]

        runner.signals.finished.connect(ok)
        runner.signals.failed.connect(failed)

        def cancelled() -> None:
            finish()
            self.statusBar().showMessage("cancelled", 3000)

        runner.signals.cancelled.connect(cancelled)
        self.pool.start(runner)

    def _progress(self, fraction: float, text: str) -> None:
        self.progress.setValue(int(100 * fraction))
        if text:
            self.statusBar().showMessage(text)

    def cancel(self) -> None:
        for r in list(self.active):
            r.token.cancel()

    def wait(self, timeout_ms: int = 120_000) -> None:
        """Block until all tasks have finished and their results are processed (tests),
        including tasks that a finished task's result handler starts (opening a version
        starts the quick version diff)."""
        import time

        deadline = time.monotonic() + timeout_ms / 1000.0
        while True:
            self.pool.waitForDone(max(int(1000 * (deadline - time.monotonic())), 0))
            for _ in range(5):
                QApplication.processEvents()
            if not self.active or time.monotonic() > deadline:
                return

    # --- folders / catalogue ------------------------------------------------------------------
    def choose_folder(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select a PDK folder")
        if path:
            self.open_folder(path)

    def open_folder(self, path: str, *, version_of: str | None = None) -> None:
        """Add the folder ``path`` to the workspace (an open folder with the same root is
        reloaded). With ``version_of`` (a folder name) it is a new version of that folder;
        otherwise a folder that looks like a version of an open one becomes one."""
        osdi = self.osdi_dir

        def task(progress, token):  # type: ignore[no-untyped-def]
            return load_folder(
                path,
                osdi,
                progress=progress,
                cancel=token,
                scan_cache=ScanCache(default_cache_path()),
            )

        self.folder_label.setText(f"scanning {path} ...")
        self.start(task, lambda f: self._folder_loaded(f, version_of), busy="scanning...")

    def _folder_loaded(self, folder: PdkFolder, version_of: str | None = None) -> None:
        ws = self.workspace
        name = ws.add(folder)
        self._remember(str(folder.root))
        self.run_cache.clear()
        self._restore_matches()
        baseline = version_of
        if baseline is None and name not in ws.version_of:
            baseline = next(
                (
                    n
                    for n, f in ws.folders.items()
                    if n != name and n not in ws.version_of and looks_like_version(f, folder)
                ),
                None,
            )
        if baseline is not None and baseline in ws.folders:
            ws.set_version(name, baseline)
            if not any(s.folder == name and s.device is None for s in self.compare_panel.subjects):
                self.compare_panel.subjects.append(Subject(folder=name))
        self._show_folders()
        self._fill_tree()
        self.compare_panel.refresh()
        self.statusBar().showMessage(f"{name}: {folder.device_count()} devices", 5000)
        if ws.version_pair() is not None:
            self._quick_version_diff()
        elif self.version_diff is not None:
            self.set_version_diff(None)
        self.schedule_run()

    def _show_folders(self) -> None:
        ws = self.workspace
        lines = []
        for name, f in ws.folders.items():
            files = len(f.scan.files) if f.scan is not None else 0
            extra = f", version of {ws.version_of[name]}" if name in ws.version_of else ""
            lines.append(
                f"{name}: {len(f.sessions)} libraries, {f.device_count()} devices"
                + (f", {files} files" if files else "")
                + extra
            )
        self.folder_label.setText("\n".join(lines) or "no folder")

    def close_folder(self, name: str | None = None) -> None:
        """Close folder ``name`` (default: the selected device's folder)."""
        ws = self.workspace
        name = name or self.sel_folder or (list(ws.folders)[-1] if ws.folders else None)
        if name is None or name not in ws.folders:
            return
        ws.remove(name)
        self.run_cache.clear()
        self.compare_panel.remove_folder(name)
        if self.sel_folder == name:
            self.session = self.device = None
            self.sel_folder = self.sel_key = None
            self.tab_widget.clear()
            self.tabs_by_bench.clear()
            self.device_label.setText("-")
        if ws.version_pair() is None:
            self.version_diff = None
            self.versions_panel.show_diff(None)
        self._show_folders()
        self._fill_tree()
        self.compare_panel.refresh()
        self.versions_panel.update_state()
        self.schedule_run()

    def _fill_tree(self) -> None:
        current = self.tree.currentItem()
        selected = current.data(0, Qt.ItemDataRole.UserRole) if current is not None else None
        self.tree.blockSignals(True)
        self.tree.clear()
        ws = self.workspace
        badges = self._version_badges()
        reselect: QTreeWidgetItem | None = None
        multi = len(ws.folders) > 1
        for fname, folder in ws.folders.items():
            top: QTreeWidgetItem | None = None
            if multi:
                extra = f"  (version of {ws.version_of[fname]})" if fname in ws.version_of else ""
                top = QTreeWidgetItem([fname + extra])
                top.setToolTip(0, str(folder.root))
                self.tree.addTopLevelItem(top)
            groups: dict[str, QTreeWidgetItem] = {}
            for key, session in folder.sessions.items():
                for dev in session.catalog.listed(show_helpers=self.helpers_act.isChecked()):
                    parent = groups.get(dev.device_class)
                    if parent is None:
                        label = CLASS_LABELS.get(dev.device_class, dev.device_class)
                        parent = QTreeWidgetItem([label])
                        groups[dev.device_class] = parent
                        if top is not None:
                            top.addChild(parent)
                        else:
                            self.tree.addTopLevelItem(parent)
                    item = QTreeWidgetItem([dev.name])
                    data = (fname, key, dev.name)
                    item.setData(0, Qt.ItemDataRole.UserRole, data)
                    roles = " ".join(f"{p}={r}" for p, r in dev.roles.items())
                    item.setToolTip(0, f"{dev.name}\nports: {roles}\n{fname}: {Path(key).name}")
                    status = badges.get(data)
                    if status is not None:
                        text, colour = B_BADGES.get(status[0], (status[0], "#000000"))
                        item.setText(1, text)
                        item.setForeground(1, QBrush(QColor(colour)))
                        item.setToolTip(1, status[1])
                    parent.addChild(item)
                    if selected == data:
                        reselect = item
            for g in groups.values():
                g.sortChildren(0, Qt.SortOrder.AscendingOrder)
            if top is not None:
                top.sortChildren(0, Qt.SortOrder.AscendingOrder)
        if not multi:
            self.tree.sortItems(0, Qt.SortOrder.AscendingOrder)
        self.tree.setColumnHidden(1, self.version_diff is None)
        self.tree.expandAll()
        if reselect is not None:
            self.tree.setCurrentItem(reselect)
        self.tree.blockSignals(False)
        self.tree.resizeColumnToContents(0)

    def _version_badges(self) -> dict[tuple[str, str, str], tuple[str, str]]:
        """``(folder, library key, device) -> (status, one-line summary)`` for both folders of
        the version pair (devices of the candidate that are new are marked "new")."""
        pair = self.workspace.version_pair()
        if self.version_diff is None or pair is None:
            return {}
        a, b = pair
        fa, fb = self.workspace.folders[a], self.workspace.folders[b]
        out: dict[tuple[str, str, str], tuple[str, str]] = {}
        for d in self.version_diff.devices:
            if d.status == ADDED:
                out[(b, d.library, d.name)] = (d.status, f"{d.name} is new in {b}")
                continue
            out[(a, d.library, d.name)] = (d.status, d.summary())
            kb = counterpart(fa, fb, d.library)
            if kb is not None and d.status != REMOVED:
                out[(b, kb, d.name)] = (d.status, d.summary())
        return out

    def _restore_matches(self) -> None:
        """The user's earlier counterpart choices for the open folders (QSettings)."""
        try:
            stored = json.loads(str(self.qsettings.value("matches", "{}")))
        except ValueError:
            stored = {}
        roots = {str(Path(f.root).resolve()): n for n, f in self.workspace.folders.items()}
        for k, v in stored.items():
            ra, dev, rb = k.split("|")
            if ra in roots and rb in roots:
                key, name = v.split("|")
                self.workspace.matches[(roots[ra], dev, roots[rb])] = (key, name)

    def remember_match(self, folder: str, device: str, other: str, choice: tuple[str, str]) -> None:
        """The user's counterpart of ``device`` in folder ``other`` (kept across sessions)."""
        ws = self.workspace
        ws.matches[(folder, device, other)] = tuple(choice)  # type: ignore[assignment]
        try:
            stored = json.loads(str(self.qsettings.value("matches", "{}")))
        except ValueError:
            stored = {}
        ra = str(Path(ws.folders[folder].root).resolve())
        rb = str(Path(ws.folders[other].root).resolve())
        stored[f"{ra}|{device}|{rb}"] = f"{choice[0]}|{choice[1]}"
        self.qsettings.setValue("matches", json.dumps(stored))

    # --- versions of a PDK (FR-PDKV) ------------------------------------------------------------
    def version_pair(self) -> tuple[PdkFolder, PdkFolder] | None:
        """(baseline, candidate) folders of the version pair of the workspace."""
        pair = self.workspace.version_pair()
        if pair is None:
            return None
        return self.workspace.folders[pair[0]], self.workspace.folders[pair[1]]

    def choose_version_b(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Select the folder of the new version")
        if path:
            self.open_version_b(path)

    def open_version_b(self, path: str) -> None:
        """Open ``path`` as a new version of the selected device's folder (or the first one)."""
        baseline = self.sel_folder or next(iter(self.workspace.folders), None)
        if baseline is None:
            self.statusBar().showMessage("open the baseline folder first", 5000)
            return
        self.open_folder(path, version_of=baseline)

    def _quick_version_diff(self) -> None:
        pair = self.version_pair()
        if pair is None:
            return
        a, b = pair

        def task(progress, token):  # type: ignore[no-untyped-def]
            return compare_versions(
                a, b, level="model", effects=False, progress=progress, cancel=token
            )

        self.start(task, self.set_version_diff, busy="comparing the two versions ...")

    def set_version_diff(self, diff: VersionDiff | None) -> None:
        self.version_diff = diff
        self.versions_panel.show_diff(diff)
        self._fill_tree()

    def show_device_with_b(self, library: str, name: str) -> None:
        """Select device ``name`` of library ``library`` of the baseline and compare it with
        its counterpart in the new version."""
        pair = self.workspace.version_pair()
        if pair is None:
            return
        a, b = pair
        item = self._find_item((a, library, name))
        if item is None:
            self.statusBar().showMessage(f"{name} is not in {a}", 5000)
            return
        panel = self.compare_panel
        k = next(
            (k for k, s in enumerate(panel.subjects) if s.folder == b and s.device is None), None
        )
        if k is None:
            panel.subjects.append(Subject(folder=b))
        else:
            panel.subjects[k] = Subject(folder=b)
        self.tree.setCurrentItem(item)
        panel.refresh()

    def _find_item(self, data: tuple[str, str, str]) -> QTreeWidgetItem | None:
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            it = stack.pop()
            if it is None:
                continue
            if it.data(0, Qt.ItemDataRole.UserRole) == data:
                return it
            stack += [it.child(j) for j in range(it.childCount())]
        return None

    # --- device selection ------------------------------------------------------------------
    def selection(self) -> Selection | None:
        """The selected device with the entered geometry, corner and temperature."""
        if self.session is None or self.device is None or self.sel_folder is None:
            return None
        try:
            params = self.instance_params()
        except Exception:
            params = {}
        assert self.sel_key is not None
        return Selection(
            self.sel_folder,
            self.sel_key,
            self.device.name,
            self.session.corner,
            params,
            float(self.temp_box.value()),
        )

    def _device_selected(self) -> None:
        items = self.tree.selectedItems()
        data = items[0].data(0, Qt.ItemDataRole.UserRole) if items else None
        if not data:
            return
        fname, key, name = data
        base = self.workspace.folders[fname].sessions[key]
        self.sel_folder, self.sel_key = fname, key
        self.session = base
        self.device = base.catalog.devices[name]
        self.device_label.setText(
            f"{name}\n[{CLASS_LABELS.get(self.device.device_class, '')}, {fname}]"
        )
        self.corner_box.blockSignals(True)
        self.corner_box.clear()
        corners = base.entry.corners or base.entry.sections
        self.corner_box.addItems(corners)
        self.corner_box.setCurrentText(base.corner)
        self.corner_box.blockSignals(False)
        self._build_param_edits()
        self._build_tabs()
        self.compare_panel.refresh()
        self.schedule_run()

    def _corner_changed(self, corner: str) -> None:
        if self.session is None or not corner or corner == self.session.corner:
            return
        if self.sel_folder is not None and self.sel_key is not None:
            s = self.workspace.folders[self.sel_folder].session(self.sel_key, corner)
            self.session = s or self.session.with_corner(corner)
        else:
            self.session = self.session.with_corner(corner)
        self.schedule_run()

    def _build_param_edits(self) -> None:
        while self.param_form.rowCount():
            self.param_form.removeRow(0)
        self.param_edits.clear()
        dev = self.device
        assert dev is not None
        names = (
            [p for p in GEOMETRY_PARAMS if p in dev.params]
            if dev.kind == "subckt"
            else list(dev.params)
        )
        for p in names:
            edit = QLineEdit()
            default = dev.params[p].value if p in dev.params else None
            edit.setPlaceholderText(f"{default:g}" if isinstance(default, float) else "default")
            edit.textChanged.connect(self.schedule_run)
            self.param_form.addRow(p, edit)
            self.param_edits[p] = edit
        self.preset_box.blockSignals(True)
        self.preset_box.setCurrentText("default")
        self.preset_box.blockSignals(False)

    def _preset_changed(self, label: str) -> None:
        if self.session is None or self.device is None:
            return
        vals = {} if label == "default" else self.session.geometry_presets(self.device.name)[label]
        for p, edit in self.param_edits.items():
            edit.blockSignals(True)
            edit.setText(f"{vals[p]:.6g}" if p in vals else "")
            edit.blockSignals(False)
        self.schedule_run()

    def instance_params(self) -> dict[str, float]:
        out: dict[str, float] = {}
        for p, edit in self.param_edits.items():
            text = edit.text().strip()
            if text:
                v = evaluate_text(text)
                if isinstance(v, float):
                    out[p] = v
        return out

    # --- tabs and settings ------------------------------------------------------------------
    def _build_tabs(self) -> None:
        self.tab_widget.blockSignals(True)
        while self.tab_widget.count():
            w = self.tab_widget.widget(0)
            self.tab_widget.removeTab(0)
            if w is not None:
                w.deleteLater()
        self.tabs_by_bench.clear()
        assert self.device is not None
        for bench in benches_for(self.device.device_class):
            tab = BenchTab(bench.id, bench.title)
            self.tab_widget.addTab(tab, bench.title)
            self.tabs_by_bench[bench.id] = tab
            self.bench_texts[bench.id] = _settings_text(bench.default_settings())
        self.tab_widget.blockSignals(False)
        self._show_bench_settings()

    def current_tab(self) -> BenchTab | None:
        w = self.tab_widget.currentWidget()
        return w if isinstance(w, BenchTab) else None

    def _bench_tab_changed(self) -> None:
        self._show_bench_settings()
        self._redraw_current()
        self.schedule_run()

    def _show_bench_settings(self) -> None:
        tab = self.current_tab()
        self.settings_edit.blockSignals(True)
        self.settings_edit.setPlainText(self.bench_texts.get(tab.bench_id, "") if tab else "")
        self.settings_edit.blockSignals(False)
        self.settings_error.setText("")

    def _settings_edited(self) -> None:
        tab = self.current_tab()
        if tab is None:
            return
        self.bench_texts[tab.bench_id] = self.settings_edit.toPlainText()
        self.schedule_run()

    def _reset_bench_settings(self) -> None:
        tab = self.current_tab()
        if tab is not None:
            self.bench_texts[tab.bench_id] = _settings_text(
                get_bench(tab.bench_id).default_settings()
            )
            self._show_bench_settings()
            self.schedule_run()

    def bench_settings(self, bench_id: str) -> dict[str, Any]:
        raw = yaml.safe_load(self.bench_texts[bench_id]) or {}
        if not isinstance(raw, dict):
            raise ValueError("settings must be 'key: value' lines")
        return raw

    # --- running -----------------------------------------------------------------------------
    def schedule_run(self) -> None:
        self.debounce.start()

    def run_current(self) -> None:
        tab, session, dev = self.current_tab(), self.session, self.device
        if tab is None or session is None or dev is None:
            return
        try:
            settings = self.bench_settings(tab.bench_id)
            params = self.instance_params()
            cmp = self.compare_panel.comparison()
        except Exception as exc:
            self.settings_error.setText(str(exc))
            return
        self.settings_error.setText("")
        temperature = float(self.temp_box.value())
        sel = self.selection()
        assert sel is not None
        ws = self.workspace
        compared = cmp.active or cmp.link.normalise
        where: dict[str, Any] = {"folder": sel.folder, "library": sel.library}
        if compared:
            labels = [lab for k, lab in enumerate(subject_labels(ws, sel, cmp)) if k in cmp.shown]
            where.update(
                compare=cmp.key(),
                labels=labels,
                sweep=[c.label for c in cmp.sweep],
                roots=[str(f.root) for f in ws.folders.values()],
                matches=sorted(map(str, ws.matches.items())),
            )
        run_key: list[Any] = [dev.name, session.corner, temperature, params, settings, where]
        key = (tab.bench_id, json.dumps(run_key, sort_keys=True, default=str))
        if key in self.results:
            self._apply(tab.bench_id, key, self.results[key], label=self._run_label(key))
            return
        if self.run_token is not None:
            self.run_token.cancel()
        token = CancelToken()
        self.run_token = token
        tab.show_message("computing ...")
        bench_id = tab.bench_id
        op_id = {"mos": "mos.op", "bjt": "bjt.op"}.get(dev.device_class)

        if len(self.run_cache) > RUN_CACHE_SIZE:
            self.run_cache.clear()
        cache = self.run_cache

        def task(progress, tok):  # type: ignore[no-untyped-def]
            dut = session.instantiate(dev.name, params, temperature=temperature)
            if compared:  # FR-CMP: every device and sweep value of the comparison, overlaid
                result = run_comparison(
                    ws, sel, cmp, bench_id, settings, cache=cache, cancel=tok, progress=progress
                )
            else:
                result = get_bench(bench_id).run(dut, settings, cancel=tok, progress=progress)
            op = None
            if op_id and (op_id != bench_id or compared):  # the selection's own OP
                try:
                    op = get_bench(op_id).run(dut, None)
                except Exception:
                    op = None
            return result, op, dut

        def done(payload: Any) -> None:
            result, op, dut = payload
            result.provenance["pdk_entry"] = str(session.entry.path)
            self.results[key] = result
            self._apply(bench_id, key, result, op=op, dut=dut, label=self._run_label(key))

        self.start(task, done, token=token, busy=f"computing {tab.title} ...")

    def _run_label(self, key: tuple[str, str]) -> str:
        """Short history label of a run: device, corner, temperature, changed parameters and
        whether the bench settings differ from the defaults."""
        try:
            dev, corner, temperature, params, settings, *extra = json.loads(key[1])
        except (ValueError, TypeError):
            return key[0]
        parts = [str(dev), str(corner), f"{float(temperature):g} °C"]
        parts += [f"{k}={v:.4g}" for k, v in sorted(params.items())]
        if settings != _plain(get_bench(key[0]).default_settings()):
            parts.append("custom settings")
        where = extra[0] if extra and isinstance(extra[0], dict) else {}
        labels = where.get("labels") or []
        if len(labels) > 1:
            parts[0] = "compare " + " / ".join(labels)
        if where.get("sweep"):
            parts.append("sweep " + ", ".join(where["sweep"]))
        return ", ".join(parts)

    def _apply(
        self,
        bench_id: str,
        key: tuple[str, str],
        result: BenchResult,
        op: Any = None,
        dut: Any = None,
        label: str | None = None,
    ) -> None:
        tab = self.tabs_by_bench.get(bench_id)
        if tab is None:
            return
        ref = self.reference.find(result) if self.overlay_btn.isChecked() else []
        tab.show_result(
            result,
            [*ref, *self.compare_panel.pins.for_bench(bench_id)],
            history_label=label,
            history_key=key[1],
        )
        self._show_details(result, op, dut)
        if dut is not None:
            self.duts[key] = dut
        dut = dut or self.duts.get(key)
        if dut is not None and dut is not self.effects_panel.dut:
            self.effects_panel.show_device(dut)

    def _redraw_current(self) -> None:
        tab = self.current_tab()
        if tab is not None and tab.result is not None:
            ref = self.reference.find(tab.result) if self.overlay_btn.isChecked() else []
            pins = self.compare_panel.pins.for_bench(tab.bench_id)
            tab.show_result(tab.result, [*ref, *pins])

    def _show_details(self, result: BenchResult, op: BenchResult | None, dut: Any) -> None:
        source = op or (result if "operating-point variables" in result.tables else None)
        self.op_table.setRowCount(0)
        if source is not None:
            rows: list[tuple[str, str]] = []
            for name, cur in zip(
                *source.tables.get(
                    "terminal currents", {"terminal": [], "current [A]": []}
                ).values(),
                strict=False,
            ):
                rows.append((f"I({name})", f"{cur:.6g} A"))
            vars_ = source.tables.get("operating-point variables", {"name": [], "value": []})
            rows += [(n, f"{v:.6g}") for n, v in zip(vars_["name"], vars_["value"], strict=True)]
            self.op_table.setRowCount(len(rows))
            for r, (a, b) in enumerate(rows):
                self.op_table.setItem(r, 0, QTableWidgetItem(a))
                self.op_table.setItem(r, 1, QTableWidgetItem(b))
        lines = [
            f"[{c.id}] {'ok' if c.passed else 'FAILED'}: {c.message} ({c.value:.3g}/{c.limit:.3g})"
            for c in [*(op.checks if op else []), *result.checks]
        ]
        if dut is not None:
            lines += [str(d) for d in dut.diagnostics]
        lines += result.notes
        self.checks_view.setPlainText("\n".join(lines))

    # --- export ------------------------------------------------------------------------------
    def _need_result(self) -> tuple[BenchTab, BenchResult] | None:
        tab = self.current_tab()
        if tab is None or tab.result is None:
            QMessageBox.information(self, "Export", "There is no result to export yet.")
            return None
        return tab, tab.result

    def export_csv(self, path: str | None = None) -> None:
        got = self._need_result()
        if got is None:
            return
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export CSV", f"{got[1].bench_id}.csv", "CSV (*.csv)"
            )[0]
        )
        if path:
            write_csv(got[1], path)

    def export_json(self, path: str | None = None) -> None:
        got = self._need_result()
        if got is None:
            return
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export JSON", f"{got[1].bench_id}.json", "JSON (*.json)"
            )[0]
        )
        if path:
            write_json(got[1], path)

    def export_plot(self, fmt: str, path: str | None = None) -> None:
        got = self._need_result()
        if got is None:
            return
        _tab, result = got
        groups = list(result.groups())
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export plot", f"{result.bench_id}.{fmt}", f"{fmt.upper()} (*.{fmt})"
            )[0]
        )
        if path and groups:
            save_plot(result, groups[0], path)

    def _current_dut(self) -> Any:
        """The selected device with the entered parameters; ``None`` (and a status message) if
        it cannot be built, e.g. a placeholder geometry or an unknown parameter."""
        dut = self.effects_panel.dut
        if dut is None and self.session is not None and self.device is not None:
            try:
                dut = self.session.instantiate(
                    self.device.name,
                    self.instance_params(),
                    temperature=float(self.temp_box.value()),
                )
            except (SessionError, ValueError) as exc:
                self.statusBar().showMessage(str(exc), 10000)
                self.log.appendPlainText(str(exc))
                return None
        return dut

    def export_report(self, path: str | None = None) -> None:
        """Self-contained HTML report of the selected device (FR-EXP-03), built in a worker."""
        dut = self._current_dut()
        if dut is None:
            QMessageBox.information(self, "Report", "Select a device first.")
            return
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export report", f"{dut.device.name}.html", "HTML (*.html)"
            )[0]
        )
        if not path:
            return

        def task(progress, token):  # type: ignore[no-untyped-def]
            return device_report(dut, progress=progress)

        def done(text: str) -> None:
            Path(path).write_text(text, encoding="utf-8", newline="\n")
            self.statusBar().showMessage(f"report written to {path}", 8000)

        self.start(task, done, busy="building the device report ...")

    def export_comparison_report(self, path: str | None = None) -> None:
        """HTML report of the comparison in the Compare panel (FR-CMP-06), built in a worker:
        the devices and their effects side by side, the standard benches overlaid."""
        sel = self.selection()
        if sel is None:
            QMessageBox.information(self, "Comparison report", "Select a device first.")
            return
        try:
            cmp = self.compare_panel.comparison()
        except ValueError as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        if not cmp.active:
            self.compare_panel.show_status(
                "add a device or a sweep to compare first (Add counterpart / Add device)"
            )
            return
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export comparison report", "comparison.html", "HTML (*.html)"
            )[0]
        )
        if not path:
            return
        ws = self.workspace

        def task(progress, token):  # type: ignore[no-untyped-def]
            from ..core.export.compare_report import compare_report

            return compare_report(ws, sel, cmp, progress=progress, cancel=token)

        def done(text: str) -> None:
            Path(path).write_text(text, encoding="utf-8", newline="\n")
            self.statusBar().showMessage(f"comparison report written to {path}", 8000)

        self.start(task, done, busy="building the comparison report ...")

    def export_reference(self, path: str | None = None) -> None:
        """Ready-to-run ngspice deck that reproduces the current plot (FR-EXP-05)."""
        got = self._need_result()
        if got is None:
            return
        tab, result = got
        dut = self._current_dut()
        if dut is None:
            return
        try:
            text = reference_netlist(result.bench_id, dut, self.bench_settings(tab.bench_id))
        except ReferenceExportError as exc:  # not a modal box: also fine in unattended runs
            self.statusBar().showMessage(str(exc), 10000)
            self.log.appendPlainText(str(exc))
            return
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export reference netlist", f"{result.bench_id}.cir", "SPICE (*.cir)"
            )[0]
        )
        if path:
            Path(path).write_text(text, encoding="utf-8", newline="\n")

    def copy_plot(self) -> None:
        tab = self.current_tab()
        if tab is not None and tab.groups:
            QApplication.clipboard().setPixmap(tab.groups[0].grab())

    # --- drag and drop / close ----------------------------------------------------------------
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        for url in event.mimeData().urls():
            p = Path(url.toLocalFile())
            if p.is_dir():
                self.open_folder(str(p))
                break

    def closeEvent(self, event: QCloseEvent) -> None:
        self.cancel()
        self.pool.waitForDone(5000)
        logging.getLogger("pdkinspector").removeHandler(self.log_handler)
        super().closeEvent(event)


def token_check(token: CancelToken) -> None:
    from ..core.testbench.framework import Cancelled

    if token.cancelled:
        raise Cancelled


def _plain(settings: dict[str, Any]) -> Any:
    """Settings as they come back from the YAML editor (for comparing with the defaults)."""
    return yaml.safe_load(_settings_text(settings)) or {}


def _settings_text(settings: dict[str, Any]) -> str:
    return yaml.safe_dump(settings, sort_keys=False, default_flow_style=None, width=100)


__all__ = ["EntryPoint", "MainWindow", "SessionError"]
