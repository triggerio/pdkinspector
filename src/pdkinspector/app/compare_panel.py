# SPDX-License-Identifier: GPL-3.0-or-later
"""Comparison panel (FR-CMP-01…06, decision D-8): the devices of the comparison (the selection,
its counterparts in other open folders, fixed devices, alternative compact models), one sweep,
the link rules, the Δ mode and the pinned curves. The comparison is live: every change of the
panel, of the selected device or of a setting re-runs the plots."""

from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.compare import (
    BIAS_LINKS,
    DELTA_MODES,
    GEOMETRY_LINKS,
    Comparison,
    Condition,
    Link,
    Pinboard,
    Selection,
    Subject,
    alternative_models,
    corner_sweep,
    parameter_sweep,
    preset_sweep,
    subject_labels,
    subject_target,
    temperature_sweep,
)
from ..core.workspace import candidates

if TYPE_CHECKING:
    from .window import MainWindow

SWEEPS = ("none", "corners", "temperatures", "geometry presets", "parameter")
SWEEP_HINTS = {
    "none": "",
    "corners": "empty = all corners of the device, or e.g. tt, ff, ss",
    "temperatures": "values in °C, e.g. -40, 27, 125",
    "geometry presets": "each device at its minimum, typical and large geometry",
    "parameter": "name and values, e.g. w: 1u, 2u, 4u (instance units of the selection)",
}
GEOMETRY_LABELS = {
    "physical": "same physical W/L",
    "preset:minimum": "each device's minimum",
    "preset:typical": "each device's typical",
    "preset:large": "each device's large",
    "own": "each device's default",
}
BIAS_LABELS = {"scaled": "scaled to each supply (vdd)", "absolute": "same absolute voltages"}
DELTA_LABELS = {"none": "no Δ", "absolute": "Δ absolute", "relative": "Δ relative (%)"}
COLUMNS = ["Show", "Label in plots", "Device", "Folder", "Chosen as"]


def parse_numbers(text: str) -> list[float]:
    from ..core.netlist.expr import evaluate_text

    out: list[float] = []
    for tok in text.replace(";", ",").split(","):
        tok = tok.strip()
        if tok:
            v = evaluate_text(tok)
            if isinstance(v, str):
                raise ValueError(f"not a number: {tok!r}")
            out.append(float(v))
    return out


class ComparePanel(QWidget):
    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self.owner = window
        self.pins = Pinboard()
        self.subjects: list[Subject] = [Subject()]
        self._filling = False
        self._device_choices: list[tuple[str, str, str]] = []  # (folder, key, device)

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        self.table.itemChanged.connect(self._item_changed)
        self.table.itemSelectionChanged.connect(self._fill_match_box)
        # the counterpart of the selected row (another PDK): the user may choose another one
        self.match_box = QComboBox()
        self.match_box.setMinimumWidth(220)
        self.match_box.setToolTip(
            "counterpart of the selected row in another PDK; the choice is remembered for this "
            "pair of folders"
        )
        self.match_box.setEnabled(False)
        self.match_box.activated.connect(lambda _: self._match_chosen())
        self.add_folder = QComboBox()
        self.add_folder.setToolTip("another open folder: a version of this PDK or another PDK")
        self.add_counterpart_btn = QPushButton("Add counterpart in")
        self.add_counterpart_btn.setToolTip(
            "the device that corresponds to the selection in that folder: the same name in a "
            "version, else the best match of the class (polarity, supply, name); it follows "
            "the selection"
        )
        self.add_counterpart_btn.clicked.connect(lambda: self.add_counterpart())
        self.add_device = QComboBox()
        self.add_device.setMinimumWidth(200)
        self.add_device.setToolTip("any device of the same class in any open folder (fixed)")
        self.add_device_btn = QPushButton("Add device")
        self.add_device_btn.clicked.connect(lambda: self.add_fixed_device())
        self.add_model_btn = QPushButton("Add model alternative")
        self.add_model_btn.setToolTip(
            "the selection with another compiled model (PSP QS/NQS, VBIC 4T/5T)"
        )
        self.add_model_btn.clicked.connect(lambda: self.add_model_alternative())
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(lambda: self.remove_selected())

        self.sweep_kind = QComboBox()
        self.sweep_kind.addItems(SWEEPS)
        self.sweep_kind.currentTextChanged.connect(self._sweep_changed)
        self.sweep_values = QLineEdit()
        self.sweep_values.editingFinished.connect(self._changed)
        self.geometry_box = QComboBox()
        self.geometry_box.addItems([GEOMETRY_LABELS[g] for g in GEOMETRY_LINKS])
        self.geometry_box.setToolTip(
            "how the selection's geometry carries over to the other devices (scale and limits "
            "of each library are respected)"
        )
        self.geometry_box.currentIndexChanged.connect(lambda _: self._changed())
        self.bias_box = QComboBox()
        self.bias_box.addItems([BIAS_LABELS[b] for b in BIAS_LINKS])
        self.bias_box.setToolTip(
            "bench settings written in vdd are evaluated with each device's supply, or the "
            "selection's voltages are used for all devices"
        )
        self.bias_box.currentIndexChanged.connect(lambda _: self._changed())
        self.normalise_box = QCheckBox("normalise to unit size")
        self.normalise_box.setToolTip(
            "MOS per µm of width, resistors per square, capacitors per µm²"
        )
        self.normalise_box.toggled.connect(lambda _: self._changed())
        self.delta_box = QComboBox()
        self.delta_box.addItems([DELTA_LABELS[d] for d in DELTA_MODES])
        self.delta_box.currentIndexChanged.connect(lambda _: self._changed())
        self.ref_box = QComboBox()
        self.ref_box.setToolTip("the device the Δ curves and Δ scalars refer to")
        self.ref_box.currentIndexChanged.connect(lambda _: self._changed())
        self.pin_btn = QPushButton("Pin current curves")
        self.pin_btn.clicked.connect(self.pin_current)
        self.clear_btn = QPushButton("Clear pins")
        self.clear_btn.clicked.connect(self.clear_pins)
        self.report_btn = QPushButton("Export report...")
        self.report_btn.setToolTip("HTML page: the devices, their effects and the standard benches")
        self.report_btn.clicked.connect(lambda: self.owner.export_comparison_report())
        self.status = QLabel("")
        self.status.setWordWrap(True)

        add_row = QHBoxLayout()
        for w in (self.add_counterpart_btn, self.add_folder, self.add_device_btn, self.add_device,
                  self.add_model_btn, self.remove_btn):  # fmt: skip
            add_row.addWidget(w)
        add_row.addStretch(1)
        match_row = QHBoxLayout()
        match_row.addWidget(QLabel("Counterpart of the selected row:"))
        match_row.addWidget(self.match_box, 1)
        left = QVBoxLayout()
        left.addWidget(self.table, 1)
        left.addLayout(add_row)
        left.addLayout(match_row)
        left.addWidget(self.status)
        form = QFormLayout()
        sweep_row = QHBoxLayout()
        sweep_row.addWidget(self.sweep_kind)
        sweep_row.addWidget(self.sweep_values, 1)
        form.addRow("Sweep", sweep_row)
        form.addRow("Geometry", self.geometry_box)
        form.addRow("Bias", self.bias_box)
        form.addRow("", self.normalise_box)
        delta_row = QHBoxLayout()
        delta_row.addWidget(self.delta_box)
        delta_row.addWidget(QLabel("against"))
        delta_row.addWidget(self.ref_box, 1)
        form.addRow("Difference", delta_row)
        pin_row = QHBoxLayout()
        for w in (self.pin_btn, self.clear_btn, self.report_btn):
            pin_row.addWidget(w)
        form.addRow("", pin_row)
        lay = QHBoxLayout(self)
        lay.addLayout(left, 3)
        lay.addLayout(form, 2)
        self._sweep_changed(self.sweep_kind.currentText())

    # --- state -------------------------------------------------------------------------------
    def selection(self) -> Selection | None:
        return self.owner.selection()

    def comparison(self) -> Comparison:
        """The comparison the panel describes; raises ``ValueError`` on bad sweep values."""
        link = Link(
            GEOMETRY_LINKS[self.geometry_box.currentIndex()],
            BIAS_LINKS[self.bias_box.currentIndex()],
            self.normalise_box.isChecked(),
        )
        ref = self.ref_box.currentData()
        return Comparison(
            list(self.subjects),
            self.sweep(),
            link,
            DELTA_MODES[self.delta_box.currentIndex()],
            ref if isinstance(ref, int) else 0,
        )

    def sweep(self) -> list[Condition]:
        kind, text = self.sweep_kind.currentText(), self.sweep_values.text().strip()
        if kind == "temperatures":
            return temperature_sweep(parse_numbers(text or "-40, 27, 125"))
        if kind == "geometry presets":
            return preset_sweep()
        if kind == "parameter":
            if not text:
                return []
            name, _, rest = text.partition(":")
            if not rest:
                raise ValueError("write the parameter as 'name: v1, v2, ...'")
            return parameter_sweep(name.strip().lower(), parse_numbers(rest))
        if kind == "corners":
            w = self.owner
            if w.session is None or w.device is None:
                return []
            wanted = [t.strip() for t in text.split(",") if t.strip()]
            return corner_sweep(wanted or w.session.corners_of(w.device.name))
        return []

    def _changed(self) -> None:
        if not self._filling:
            self.refresh()
            self.owner.schedule_run()

    def _sweep_changed(self, kind: str) -> None:
        self.sweep_values.setPlaceholderText(SWEEP_HINTS.get(kind, ""))
        self.sweep_values.setEnabled(kind in ("corners", "temperatures", "parameter"))
        self._changed()

    # --- subjects ----------------------------------------------------------------------------
    def add_counterpart(self, folder: str | None = None) -> None:
        folder = folder or self.add_folder.currentText()
        if not folder:
            self.status.setText("open another folder first (File > Open PDK folder...)")
            return
        if any(s.folder == folder and s.device is None and not s.osdi_map for s in self.subjects):
            self.status.setText(f"the counterpart in {folder} is already compared")
            return
        self.subjects.append(Subject(folder=folder))
        self._changed()

    def add_fixed_device(self) -> None:
        k = self.add_device.currentIndex()
        if not 0 <= k < len(self._device_choices):
            self.status.setText("no other device of this class is open")
            return
        folder, key, device = self._device_choices[k]
        self.subjects.append(Subject(folder=folder, device=device, library=key))
        self._changed()

    def add_model_alternative(self) -> None:
        w = self.owner
        if w.session is None or w.device is None:
            self.status.setText("select a device first")
            return
        try:
            dut = w.session.instantiate(
                w.device.name, w.instance_params(), temperature=float(w.temp_box.value())
            )
        except Exception as exc:
            self.status.setText(f"cannot build the device: {exc}")
            return
        alts = [
            a
            for a in alternative_models(dut)
            if all(s.osdi_map != a.osdi_map for s in self.subjects)
        ]
        if not alts:
            self.status.setText("this device has no (further) alternative compact model")
            return
        self.subjects += alts
        self._changed()

    def remove_selected(self) -> None:
        rows = sorted({i.row() for i in self.table.selectedIndexes()}, reverse=True)
        for r in rows:
            if 0 < r < len(self.subjects):
                del self.subjects[r]
        self._changed()

    def remove_folder(self, name: str) -> None:
        self.subjects = [s for k, s in enumerate(self.subjects) if k == 0 or s.folder != name]
        self.refresh()

    def set_shown(self, row: int, shown: bool) -> None:
        if 0 <= row < len(self.subjects):
            self.subjects[row] = dataclasses.replace(self.subjects[row], show=shown)
            self._changed()

    def _item_changed(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() != 0:
            return
        self.set_shown(item.row(), item.checkState() == Qt.CheckState.Checked)

    def _match_row(self) -> int | None:
        """The selected table row if it is a counterpart in another PDK (not a version)."""
        sel = self.selection()
        rows = {i.row() for i in self.table.selectedIndexes()}
        if sel is None or len(rows) != 1:
            return None
        r = rows.pop()
        s = self.subjects[r] if r < len(self.subjects) else None
        if s is None or s.kind() != "counterpart" or s.folder is None:
            return None
        if s.folder not in self.owner.workspace.folders:
            return None
        if self.owner.workspace.are_versions(sel.folder, s.folder):
            return None
        return r

    def _fill_match_box(self) -> None:
        self.match_box.clear()
        r = self._match_row()
        sel = self.selection()
        self.match_box.setEnabled(r is not None)
        if r is None or sel is None:
            return
        ws = self.owner.workspace
        folder = self.subjects[r].folder
        assert folder is not None
        target, _ = subject_target(ws, sel, self.subjects[r])
        for key, name, _score in candidates(ws, sel.folder, sel.library, sel.device, folder)[:40]:
            self.match_box.addItem(f"{name}  [{Path(key).name}]", (key, name))
        if target is not None:
            self.match_box.setCurrentIndex(max(self.match_box.findData(target[1:]), 0))

    def _match_chosen(self) -> None:
        r, sel, data = self._match_row(), self.selection(), self.match_box.currentData()
        if r is None or sel is None or not data:
            return
        folder = self.subjects[r].folder
        assert folder is not None
        self.owner.remember_match(sel.folder, sel.device, folder, tuple(data))
        self._changed()
        self.table.selectRow(r)

    # --- display -----------------------------------------------------------------------------
    def refresh(self) -> None:
        """Rebuild the table, the folder and device choices and the reference list."""
        w = self.owner
        ws = w.workspace
        sel = self.selection()
        self._filling = True
        try:
            self.add_folder.clear()
            self.add_folder.addItems([n for n in ws.folders if sel is None or n != sel.folder])
            self._fill_devices(sel)
            cmp = Comparison(list(self.subjects))
            labels = subject_labels(ws, sel, cmp) if sel is not None else []
            self.table.setRowCount(len(self.subjects))
            for r, s in enumerate(self.subjects):
                target, note = subject_target(ws, sel, s) if sel is not None else (None, "")
                show = QTableWidgetItem("")
                show.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled)
                show.setCheckState(Qt.CheckState.Checked if s.show else Qt.CheckState.Unchecked)
                self.table.setItem(r, 0, show)
                label = labels[r] if r < len(labels) else "-"
                self.table.setItem(r, 1, QTableWidgetItem(label))
                device = target[2] if target else (note or "-")
                folder = target[0] if target else (s.folder or "")
                if target:
                    folder += f" / {Path(target[1]).name}"
                how = {
                    "selection": "the selection",
                    "counterpart": "counterpart (follows the selection)",
                    "fixed": "fixed device",
                    "model alternative": f"model: {s.model_label}",
                }[s.kind()]
                self.table.setItem(r, 3, QTableWidgetItem(folder))
                self.table.setItem(r, 4, QTableWidgetItem(how))
                item = QTableWidgetItem(device)
                if note:
                    item.setToolTip(note)
                self.table.setItem(r, 2, item)
            self.table.resizeColumnsToContents()
            ref = self.ref_box.currentData()
            self.ref_box.clear()
            for r, lab in enumerate(labels):
                self.ref_box.addItem(lab, r)
            k = self.ref_box.findData(ref if isinstance(ref, int) else 0)
            self.ref_box.setCurrentIndex(max(k, 0))
        finally:
            self._filling = False
        self._fill_match_box()

    def _fill_devices(self, sel: Selection | None) -> None:
        self.add_device.clear()
        self._device_choices = []
        w = self.owner
        if sel is None or w.device is None:
            return
        cls = w.device.device_class
        for fname, folder in w.workspace.folders.items():
            for key, session in folder.sessions.items():
                for d in session.catalog.listed():
                    if d.device_class != cls or (fname, key, d.name) == (
                        sel.folder,
                        sel.library,
                        sel.device,
                    ):
                        continue
                    self._device_choices.append((fname, key, d.name))
        names = [n for _, _, n in self._device_choices]
        multi = len(w.workspace.folders) > 1
        for f, key, n in self._device_choices:
            where = f"{f}" if multi else ""
            if names.count(n) > 1:
                where = f"{where} {Path(key).name}".strip()
            self.add_device.addItem(f"{n} ({where})" if where else n)

    def show_status(self, text: str) -> None:
        self.status.setText(text)

    # --- pins --------------------------------------------------------------------------------
    def pin_current(self) -> None:
        tab = self.owner.current_tab()
        if tab is None or tab.result is None:
            self.status.setText("nothing to pin yet")
            return
        dev = self.owner.device.name if self.owner.device else "device"
        corner = self.owner.session.corner if self.owner.session else ""
        n = self.pins.pin(tab.result, f"{dev} {corner}".strip())
        self.status.setText(f"pinned {n} curves ({len(self.pins)} in total)")
        self.owner._redraw_current()

    def clear_pins(self) -> None:
        self.pins.clear()
        self.status.setText("pins cleared")
        self.owner._redraw_current()


__all__ = ["ComparePanel", "parse_numbers"]
