# SPDX-License-Identifier: GPL-3.0-or-later
"""PDK version comparison panel (FR-PDKV-03…05): the device table of the version diff, the
summary build and its HTML export. The A/B plots are a comparison with the counterpart in the
new version (Compare panel, FR-CMP)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.versions import ADDED, CHANGED, FAILED, IDENTICAL, REMOVED, VersionDiff

if TYPE_CHECKING:
    from .window import MainWindow

STATUS_COLOURS = {
    CHANGED: "#ffe0b2",
    ADDED: "#bbdefb",
    REMOVED: "#ffcdd2",
    FAILED: "#ffcdd2",
}
COLUMNS = ["Device", "Library", "Class", "Status", "What changed", "Largest change"]


class VersionsPanel(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.owner = window
        self.diff: VersionDiff | None = None
        self.label = QLabel(
            "No version pair: open two folders of one PDK (File > Open folder as a new version...)."
        )
        self.label.setWordWrap(True)
        self.open_btn = QPushButton("Open new version...")
        self.open_btn.clicked.connect(window.choose_version_b)
        self.build_btn = QPushButton("Build summary")
        self.build_btn.setToolTip(
            "nominal corner, typical geometry, 27 °C: files, model parameters, effects and the "
            "standard benches of every changed device"
        )
        self.build_btn.clicked.connect(lambda: self.build())
        self.export_btn = QPushButton("Export HTML...")
        self.export_btn.clicked.connect(lambda: self.export_html())
        self.only_changed = QCheckBox("only differences")
        self.only_changed.setChecked(True)
        self.only_changed.toggled.connect(lambda _: self._fill())
        row = QHBoxLayout()
        for w in (self.open_btn, self.build_btn, self.export_btn, self.only_changed):
            row.addWidget(w)
        row.addStretch(1)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.cellDoubleClicked.connect(self._row_activated)
        self.table.setToolTip("double-click a device to compare it with the new version")
        lay = QVBoxLayout(self)
        lay.addLayout(row)
        lay.addWidget(self.label)
        lay.addWidget(self.table, 1)
        self.update_state()

    # --- state ------------------------------------------------------------------------------
    def update_state(self) -> None:
        has_b = self.owner.version_pair() is not None
        self.build_btn.setEnabled(has_b)
        self.export_btn.setEnabled(has_b)

    def show_diff(self, diff: VersionDiff | None, text: str = "") -> None:
        self.diff = diff
        if diff is not None and not text:
            counts = ", ".join(f"{v} {k}" for k, v in diff.counts().items() if v)
            what = "summary" if diff.level == "electrical" else "quick comparison (no simulation)"
            text = (
                f"A = {diff.root_a}\nB = {diff.root_b}\n{what}: {counts or 'no devices'}; "
                f"{len(diff.files)} model files differ"
            )
        self.label.setText(text or "No version pair.")
        self._fill()
        self.update_state()

    def _fill(self) -> None:
        diff = self.diff
        rows = []
        if diff is not None:
            rows = [
                d
                for d in sorted(
                    diff.devices, key=lambda d: (d.status == IDENTICAL, -d.worst, d.name)
                )
                if not self.only_changed.isChecked() or d.status != IDENTICAL
            ]
        self.table.setRowCount(len(rows))
        for r, d in enumerate(rows):
            worst = f"{d.worst:.3g} %" if d.benches else ""
            values = [d.name, d.library, d.device_class, d.status,
                      "" if d.status == IDENTICAL else d.summary(), worst]  # fmt: skip
            for c, v in enumerate(values):
                it = QTableWidgetItem(v)
                it.setData(Qt.ItemDataRole.UserRole, (d.library, d.name))
                colour = STATUS_COLOURS.get(d.status)
                if colour:
                    it.setBackground(QBrush(QColor(colour)))
                self.table.setItem(r, c, it)
        self.table.resizeColumnsToContents()

    def _row_activated(self, row: int, _col: int) -> None:
        it = self.table.item(row, 0)
        if it is None:
            return
        library, name = it.data(Qt.ItemDataRole.UserRole)
        self.owner.show_device_with_b(library, name)

    # --- summary ------------------------------------------------------------------------------
    def build(self, path: str | None = None) -> None:
        """Build the full summary in a worker; with ``path`` also write the HTML page there (an
        existing full summary is reused)."""
        w = self.owner
        pair = w.version_pair()
        a, b = pair if pair is not None else (None, None)
        if a is None or b is None:
            self.label.setText("Open a PDK folder and a new version of it first.")
            return
        known = self.diff if self.diff is not None and self.diff.level == "electrical" else None

        def task(progress, token):  # type: ignore[no-untyped-def]
            from ..core.export.version_report import version_report
            from ..core.versions import compare_versions

            diff = known if path and known is not None else None
            if diff is None:
                diff = compare_versions(a, b, level="electrical", progress=progress, cancel=token)
            if path:
                progress(1.0, "writing the HTML page ...")
            return diff, version_report(diff) if path else None

        def done(payload: Any) -> None:
            diff, text = payload
            w.set_version_diff(diff)
            if path and text is not None:
                Path(path).write_text(text, encoding="utf-8", newline="\n")
                w.statusBar().showMessage(f"version summary written to {path}", 8000)

        w.start(task, done, busy="building the version summary ...")

    def export_html(self, path: str | None = None) -> None:
        """Write the HTML summary (FR-PDKV-05); builds the summary first if needed."""
        if self.owner.version_pair() is None:
            return
        path = (
            path
            or QFileDialog.getSaveFileName(
                self, "Export version summary", "pdk_versions.html", "HTML (*.html)"
            )[0]
        )
        if path:
            self.build(path)


__all__ = ["VersionsPanel"]
