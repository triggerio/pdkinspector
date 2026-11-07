# SPDX-License-Identifier: GPL-3.0-or-later
"""Plot tab of one bench (FR-GUI-02, FR-GUI-04): groups of curves, log axes, cursors, caption."""

from __future__ import annotations

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.export.image import caption
from ..core.results import BenchResult, Curve

pg.setConfigOptions(antialias=True, background="w", foreground="k")


def _si(value: float, unit: str) -> str:
    return pg.siFormat(value, suffix=unit, precision=4) if np.isfinite(value) else "nan"


def _axis_label(name: str, unit: str) -> str:
    return f"{name} [{unit}]" if unit else name


class PlotGroup(pg.PlotWidget):
    """One plot: the curves of a group, optional reference curves, a crosshair read-out."""

    def __init__(self, group: str, curves: list[Curve], reference: list[Curve]) -> None:
        super().__init__(title=group)
        self.curves = curves
        self.reference = reference
        self.first = curves[0]
        self.showGrid(x=True, y=True, alpha=0.3)
        self.legend = self.addLegend(offset=(5, 5))
        self.setLabel("bottom", _axis_label(self.first.x_label, self.first.x_unit))
        self.setLabel("left", _axis_label(self.first.y_label, self.first.y_unit))
        self.plot_items: list[pg.PlotDataItem] = []
        self.readout = pg.TextItem("", anchor=(0, 1), color="k")
        self.vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#888", width=1))
        self.hline = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen("#888", width=1))
        self.addItem(self.vline, ignoreBounds=True)
        self.addItem(self.hline, ignoreBounds=True)
        self.addItem(self.readout, ignoreBounds=True)
        self.scene().sigMouseMoved.connect(self._moved)
        self.log_x = self.first.log_x
        self.log_y = self.first.log_y
        self.redraw()

    def set_log(self, x: bool | None = None, y: bool | None = None) -> None:
        if x is not None:
            self.log_x = x
        if y is not None:
            self.log_y = y
        self.redraw()

    def _data(self, c: Curve) -> tuple[np.ndarray, np.ndarray]:
        x, y = c.x.copy(), c.y.copy()
        if self.log_x:
            x = np.where(x > 0, x, np.nan)
        if self.log_y:
            y = np.abs(y)
            y = np.where(y > 0, y, np.nan)
        return x, y

    def redraw(self) -> None:
        for item in self.plot_items:
            self.removeItem(item)
        self.plot_items.clear()
        self.legend.clear()
        self.setLogMode(x=self.log_x, y=self.log_y)
        for i, c in enumerate(self.curves):
            x, y = self._data(c)
            pen = pg.mkPen(pg.intColor(i, hues=max(len(self.curves), 6), values=1), width=2)
            self.plot_items.append(self.plot(x, y, pen=pen, name=c.family or c.label))
        for i, c in enumerate(self.reference):
            x, y = self._data(c)
            pen = pg.mkPen(
                pg.intColor(i, hues=max(len(self.reference), 6), values=1),
                width=1,
                style=Qt.PenStyle.DashLine,
            )
            self.plot_items.append(self.plot(x, y, pen=pen, name=c.family or c.label))

    def _moved(self, pos) -> None:  # type: ignore[no-untyped-def]
        vb = self.getPlotItem().vb
        if not self.sceneBoundingRect().contains(pos):
            return
        p = vb.mapSceneToView(pos)
        x = 10 ** p.x() if self.log_x else p.x()
        y = 10 ** p.y() if self.log_y else p.y()
        self.vline.setPos(p.x())
        self.hline.setPos(p.y())
        self.readout.setText(
            f"{self.first.x_label} = {_si(x, self.first.x_unit)}\n"
            f"{self.first.y_label} = {_si(y, self.first.y_unit)}"
        )
        self.readout.setPos(p.x(), p.y())


class BenchTab(QWidget):
    """Plots, scalar table, caption and warning line of one bench."""

    def __init__(self, bench_id: str, title: str) -> None:
        super().__init__()
        self.bench_id = bench_id
        self.title = title
        self.result: BenchResult | None = None
        self.groups: list[PlotGroup] = []
        outer = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.log_x = QCheckBox("log X")
        self.log_y = QCheckBox("log Y")
        self.log_x.toggled.connect(lambda v: self._set_log(x=v))
        self.log_y.toggled.connect(lambda v: self._set_log(y=v))
        self.status = QLabel("not computed")
        bar.addWidget(self.log_x)
        bar.addWidget(self.log_y)
        bar.addWidget(self.status, 1)
        outer.addLayout(bar)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.area.setWidget(self.body)
        outer.addWidget(self.area, 1)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Quantity", "Value", "Description"])
        self.table.setMaximumHeight(140)
        outer.addWidget(self.table)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.caption.setStyleSheet("color: #555; font-size: 10px;")
        outer.addWidget(self.caption)

    def _set_log(self, x: bool | None = None, y: bool | None = None) -> None:
        for g in self.groups:
            g.set_log(x=x, y=y)

    def _clear(self) -> None:
        for g in self.groups:
            g.setParent(None)
            g.deleteLater()
        self.groups.clear()

    def show_message(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet("color: #b00020;" if error else "")

    def show_result(self, result: BenchResult, reference: list[Curve] | None = None) -> None:
        self.result = result
        self._clear()
        ref_by_group: dict[str, list[Curve]] = {}
        for c in reference or []:
            ref_by_group.setdefault(c.group or c.y_label or c.label, []).append(c)
        for name, curves in result.groups().items():
            g = PlotGroup(name, curves, ref_by_group.get(name, []))
            g.setMinimumHeight(300)
            if self.log_x.isChecked():
                g.set_log(x=True)
            if self.log_y.isChecked():
                g.set_log(y=True)
            self.body_layout.addWidget(g)
            self.groups.append(g)
        self.table.setRowCount(len(result.scalars))
        for r, s in enumerate(result.scalars.values()):
            items = [
                QTableWidgetItem(s.name),
                QTableWidgetItem(_si(s.value, s.unit)),
                QTableWidgetItem(s.description),
            ]
            for it in items:
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if not s.valid:
                    it.setBackground(QBrush(QColor("#ffe0b2")))
                    it.setToolTip(
                        "the conditions of the definition are not met; value is an estimate"
                    )
            for col, it in enumerate(items):
                self.table.setItem(r, col, it)
        self.table.resizeColumnsToContents()
        self.caption.setText(caption(result))
        failed = result.failed_checks
        if failed:
            self.show_message("WARNING: " + "; ".join(str(c) for c in failed), error=True)
        elif result.notes:
            self.show_message("; ".join(result.notes[:2]))
        else:
            self.show_message(
                "ok" + (f" ({len(result.checks)} checks passed)" if result.checks else "")
            )
