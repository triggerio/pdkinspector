# SPDX-License-Identifier: GPL-3.0-or-later
"""Plot tab of one bench (FR-GUI-02, FR-GUI-04): groups of curves, log axes, cursors, caption,
markers and delta markers, and a history of earlier results that can be shown or overlaid."""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.export.image import caption
from ..core.history import ResultHistory
from ..core.markers import (
    Marker,
    default_reference,
    keep_valid,
    nearest_curve,
    next_name,
    readouts,
    snap_x,
    value_at,
)
from ..core.plotstyle import colour, curve_styles
from ..core.results import BenchResult, Curve

pg.setConfigOptions(antialias=True, background="w", foreground="k")

PLOT_MIN_HEIGHT = 400  # px per plot group
FIT_MIN_HEIGHT = 160  # px per plot group in the "fit to window" grid
PLOT_ASPECT = 1.6  # preferred width / height of a plot when tiling
MARKER_COLOR = "#c2185b"
DELTA_COLOR = "#00796b"


def fit_columns(n: int, width: float, height: float, aspect: float = PLOT_ASPECT) -> int:
    """Number of grid columns that gives ``n`` plots in a ``width`` x ``height`` area the largest
    size at the preferred aspect ratio (fewer columns on a tie)."""
    if n <= 1 or width <= 0 or height <= 0:
        return 1
    best, best_size = 1, -1.0
    for cols in range(1, n + 1):
        rows = math.ceil(n / cols)
        size = min(width / cols / aspect, height / rows)  # plot height at the preferred aspect
        if size > best_size * (1 + 1e-9):
            best, best_size = cols, size
    return best


def _si(value: float, unit: str) -> str:
    return pg.siFormat(value, suffix=unit, precision=4) if np.isfinite(value) else "nan"


def _axis_label(name: str, unit: str) -> str:
    return f"{name} [{unit}]" if unit else name


class PlotGroup(pg.PlotWidget):
    """One plot: the curves of a group, reference and history curves, a crosshair read-out and
    the markers of its group."""

    def __init__(
        self,
        group: str,
        curves: list[Curve],
        reference: list[Curve],
        history: list[Curve] | None = None,
        tab: BenchTab | None = None,
    ) -> None:
        super().__init__(title=group)
        self.group = group
        self.curves = curves
        self.reference = reference
        self.history = history or []
        self.tab = tab
        self.first = curves[0]
        self.showGrid(x=True, y=True, alpha=0.3)
        self.legend = self.addLegend(offset=(5, 5))
        self.setLabel("bottom", _axis_label(self.first.x_label, self.first.x_unit))
        self.setLabel("left", _axis_label(self.first.y_label, self.first.y_unit))
        self.plot_items: list[pg.PlotDataItem] = []
        self.marker_items: dict[str, tuple[pg.InfiniteLine, pg.ScatterPlotItem, pg.TextItem]] = {}
        self.readout = pg.TextItem("", anchor=(0, 1), color="k")
        self.vline = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen("#888", width=1))
        self.hline = pg.InfiniteLine(angle=0, movable=False, pen=pg.mkPen("#888", width=1))
        self.addItem(self.vline, ignoreBounds=True)
        self.addItem(self.hline, ignoreBounds=True)
        self.addItem(self.readout, ignoreBounds=True)
        self.scene().sigMouseMoved.connect(self._moved)
        self.scene().sigMouseClicked.connect(self._clicked)
        self.log_x = self.first.log_x
        self.log_y = self.first.log_y
        self.redraw()

    # --- coordinates ---------------------------------------------------------------------------
    def _to_view_x(self, x: float) -> float:
        return math.log10(x) if self.log_x and x > 0 else x

    def _to_view_y(self, y: float) -> float:
        if self.log_y:
            return math.log10(abs(y)) if y != 0 and math.isfinite(y) else math.nan
        return y

    def _from_view(self, px: float, py: float) -> tuple[float, float]:
        return (10**px if self.log_x else px, 10**py if self.log_y else py)

    def curve_by_label(self, label: str) -> Curve | None:
        for c in self.curves:
            if c.label == label:
                return c
        return None

    # --- drawing -------------------------------------------------------------------------------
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
        self._remove_markers()
        self.legend.clear()
        self.setLogMode(x=self.log_x, y=self.log_y)
        for i, c in enumerate(self.history):
            x, y = self._data(c)
            pen = pg.mkPen(QColor(150, 150, 150), width=1, style=Qt.PenStyle.DotLine)
            item = self.plot(x, y, pen=pen)
            item.setZValue(-10)
            self.plot_items.append(item)
            if i == 0 or c.label.split(":")[0] != self.history[i - 1].label.split(":")[0]:
                self.legend.addItem(item, c.label.split(":")[0])  # one entry per history run
        # corresponding curves share a colour; variants, pins and references differ in line style
        shown = [*self.curves, *self.reference]
        for k, (c, (ci, dash)) in enumerate(zip(shown, curve_styles(shown), strict=True)):
            x, y = self._data(c)
            width = 2 if k < len(self.curves) else 1  # pinned / reference curves are thinner
            pen = pg.mkPen(colour(ci), width=width)
            if dash:
                pen.setDashPattern(list(dash))
            self.plot_items.append(self.plot(x, y, pen=pen, name=c.family or c.label))
        self.sync_markers()

    # --- markers -------------------------------------------------------------------------------
    def _remove_markers(self) -> None:
        for line, dot, text in self.marker_items.values():
            for it in (line, dot, text):
                self.removeItem(it)
        self.marker_items.clear()

    def _markers(self) -> list[Marker]:
        return [m for m in self.tab.markers if m.group == self.group] if self.tab else []

    def sync_markers(self) -> None:
        """Create, move or delete the marker items so that they match the tab's markers."""
        mine = {m.name: m for m in self._markers()}
        for name in [n for n in self.marker_items if n not in mine]:
            for it in self.marker_items.pop(name):
                self.removeItem(it)
        values = self.tab.marker_values() if self.tab else {}
        for name, m in mine.items():
            color = DELTA_COLOR if m.is_delta else MARKER_COLOR
            items = self.marker_items.get(name)
            if items is None:
                line = pg.InfiniteLine(
                    angle=90, movable=True, pen=pg.mkPen(color, width=1, style=Qt.PenStyle.DashLine)
                )
                line.setHoverPen(pg.mkPen(color, width=2))
                line.sigPositionChanged.connect(lambda ln, nm=name: self._dragged(nm, ln))
                dot = pg.ScatterPlotItem(size=10, brush=pg.mkBrush(color), pen=pg.mkPen("w"))
                text = pg.TextItem("", anchor=(0, 1.1), color=color)
                for it in (line, dot, text):
                    self.addItem(it, ignoreBounds=True)
                items = (line, dot, text)
                self.marker_items[name] = items
            line, dot, text = items
            vx = self._to_view_x(m.x)
            line.blockSignals(True)
            line.setValue(vx)
            line.blockSignals(False)
            _, y = values.get(name, (m.x, math.nan))
            vy = self._to_view_y(y)
            if math.isfinite(vx) and math.isfinite(vy):
                dot.setData([vx], [vy])
                text.setPos(vx, vy)
                # labels in the right half of the curve open to the left (stay inside the plot)
                c = self.curve_by_label(m.curve)
                xs = [self._to_view_x(float(v)) for v in (c.x.min(), c.x.max())] if c else [vx, vx]
                right = vx > 0.5 * (xs[0] + xs[1]) if all(map(math.isfinite, xs)) else False
                text.setAnchor((1, 1.1) if right else (0, 1.1))
            else:
                dot.setData([], [])
            text.setText(self.tab.marker_label(name) if self.tab else name)

    def _dragged(self, name: str, line: pg.InfiniteLine) -> None:
        if self.tab is None:
            return
        px = float(line.value())
        x = 10**px if self.log_x else px
        self.tab.move_marker(name, x)

    def _clicked(self, ev) -> None:  # type: ignore[no-untyped-def]
        if self.tab is None or ev.button() != Qt.MouseButton.LeftButton:
            return
        mode = self.tab.placing
        if mode is None and not ev.double():
            return
        pos = ev.scenePos()
        if not self.sceneBoundingRect().contains(pos):
            return
        vb = self.getPlotItem().vb
        if not vb.sceneBoundingRect().contains(pos):
            return
        p = vb.mapSceneToView(pos)
        x, y = self._from_view(p.x(), p.y())
        self.tab.place_marker(self, x, y, delta=mode == "delta")
        ev.accept()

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
    """Plots, scalar table, markers, history, caption and warning line of one bench."""

    def __init__(self, bench_id: str, title: str) -> None:
        super().__init__()
        self.bench_id = bench_id
        self.title = title
        self.result: BenchResult | None = None
        self.reference: list[Curve] = []
        self.groups: list[PlotGroup] = []
        self.history = ResultHistory()
        self.markers: list[Marker] = []
        self.placing: str | None = None  # "marker" / "delta": the next click places one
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

        tools = QHBoxLayout()
        tools.addWidget(QLabel("History:"))
        self.back_btn = QPushButton("◀")
        self.back_btn.setToolTip("previous result")
        self.back_btn.setMaximumWidth(32)
        self.back_btn.clicked.connect(lambda: self.step_history(-1))
        self.history_box = QComboBox()
        self.history_box.setMinimumWidth(260)
        self.history_box.setToolTip("earlier results of this bench; pick one to show it again")
        self.history_box.activated.connect(self.show_history)
        self.fwd_btn = QPushButton("▶")
        self.fwd_btn.setToolTip("next result")
        self.fwd_btn.setMaximumWidth(32)
        self.fwd_btn.clicked.connect(lambda: self.step_history(+1))
        self.overlay_history = QCheckBox("overlay history")
        self.overlay_history.setToolTip("draw the last five other results as dotted grey curves")
        self.overlay_history.toggled.connect(lambda _: self._render())
        for w in (self.back_btn, self.history_box, self.fwd_btn, self.overlay_history):
            tools.addWidget(w)
        tools.addSpacing(16)
        self.marker_btn = QPushButton("+ Marker")
        self.marker_btn.setCheckable(True)
        self.marker_btn.setToolTip("click on a curve to place a marker (or double-click a plot)")
        self.marker_btn.toggled.connect(lambda on: self._placing("marker", on))
        self.delta_btn = QPushButton("+ Δ Marker")
        self.delta_btn.setCheckable(True)
        self.delta_btn.setToolTip("click on a curve to place a delta marker relative to a marker")
        self.delta_btn.toggled.connect(lambda on: self._placing("delta", on))
        self.clear_markers_btn = QPushButton("Clear markers")
        self.clear_markers_btn.clicked.connect(self.clear_markers)
        for w in (self.marker_btn, self.delta_btn, self.clear_markers_btn):
            tools.addWidget(w)
        tools.addSpacing(16)
        self.fit_btn = QPushButton("Fit to window")
        self.fit_btn.setCheckable(True)
        self.fit_btn.setToolTip(
            "tile the plots so that they all fit into the visible area and zoom each plot to its"
            " curves; click again for the stacked layout"
        )
        self.fit_btn.toggled.connect(self.set_fit)
        tools.addWidget(self.fit_btn)
        tools.addStretch(1)
        outer.addLayout(tools)

        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.viewport().installEventFilter(self)
        self.body = QWidget()
        self.body_layout = QGridLayout(self.body)
        self._columns = 1
        self.area.setWidget(self.body)
        outer.addWidget(self.area, 1)
        self.marker_table = QTableWidget(0, 8)
        self.marker_table.setHorizontalHeaderLabels(
            ["Marker", "Plot", "Curve", "X", "Y", "ΔX", "ΔY", "ratio [dB]"]
        )
        self.marker_table.setMaximumHeight(120)
        self.marker_table.setVisible(False)
        outer.addWidget(self.marker_table)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Quantity", "Value", "Description"])
        self.table.setMaximumHeight(140)
        outer.addWidget(self.table)
        self.caption = QLabel("")
        self.caption.setWordWrap(True)
        self.caption.setStyleSheet("color: #555; font-size: 10px;")
        outer.addWidget(self.caption)
        self._update_history_buttons()

    def _set_log(self, x: bool | None = None, y: bool | None = None) -> None:
        for g in self.groups:
            g.set_log(x=x, y=y)

    # --- layout --------------------------------------------------------------------------------
    def set_fit(self, on: bool) -> None:
        """Tile the plots into the visible area (``on``) or stack them at full height."""
        if self.fit_btn.isChecked() != on:
            self.fit_btn.setChecked(on)  # emits toggled -> set_fit again
            return
        self._arrange(force=True)
        if on:
            for g in self.groups:
                g.getPlotItem().enableAutoRange()

    def _arrange(self, force: bool = False) -> None:
        """Place the plot groups in the grid: one column at full height, or as many columns as
        fill the visible area best in "fit to window" mode."""
        fit = self.fit_btn.isChecked()
        vp = self.area.viewport().size()
        cols = fit_columns(len(self.groups), vp.width(), vp.height()) if fit else 1
        if not force and cols == self._columns:
            return
        self._columns = cols
        lay = self.body_layout
        for g in self.groups:
            lay.removeWidget(g)
        for r in range(lay.rowCount()):
            lay.setRowStretch(r, 0)
        for c in range(lay.columnCount()):
            lay.setColumnStretch(c, 0)
        for i, g in enumerate(self.groups):
            g.setMinimumHeight(FIT_MIN_HEIGHT if fit else PLOT_MIN_HEIGHT)
            lay.addWidget(g, i // cols, i % cols)
            lay.setRowStretch(i // cols, 1)
            lay.setColumnStretch(i % cols, 1)

    def eventFilter(self, obj: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Resize and self.fit_btn.isChecked():
            self._arrange()
        return super().eventFilter(obj, event)

    def _clear(self) -> None:
        for g in self.groups:
            g.setParent(None)
            g.deleteLater()
        self.groups.clear()

    def show_message(self, text: str, error: bool = False) -> None:
        self.status.setText(text)
        self.status.setStyleSheet("color: #b00020;" if error else "")

    # --- results and history ---------------------------------------------------------------------
    def show_result(
        self,
        result: BenchResult,
        reference: list[Curve] | None = None,
        *,
        history_label: str | None = None,
        history_key: str = "",
    ) -> None:
        """Show ``result``; with ``history_label`` it is also recorded in the history."""
        if history_label is not None:
            self.history.add(result, history_label, history_key)
            self._fill_history_box()
        self.reference = list(reference or [])
        self._render(result)

    def _fill_history_box(self) -> None:
        self.history_box.blockSignals(True)
        self.history_box.clear()
        for e in self.history.entries:
            self.history_box.addItem(e.title)
        self.history_box.blockSignals(False)

    def _current_index(self) -> int:
        return self.history.index_of(self.result) if self.result is not None else -1

    def _update_history_buttons(self) -> None:
        k, n = self._current_index(), len(self.history)
        self.back_btn.setEnabled(k > 0)
        self.fwd_btn.setEnabled(0 <= k < n - 1)
        self.history_box.setEnabled(n > 0)
        if k >= 0:
            self.history_box.blockSignals(True)
            self.history_box.setCurrentIndex(k)
            self.history_box.blockSignals(False)

    def show_history(self, index: int) -> None:
        if 0 <= index < len(self.history):
            self._render(self.history.entries[index].result)

    def step_history(self, step: int) -> None:
        k = self._current_index()
        if k < 0:
            k = len(self.history)
        self.show_history(min(max(k + step, 0), len(self.history) - 1))

    # --- markers -------------------------------------------------------------------------------
    def _placing(self, mode: str, on: bool) -> None:
        other = self.delta_btn if mode == "marker" else self.marker_btn
        if on:
            other.blockSignals(True)
            other.setChecked(False)
            other.blockSignals(False)
            self.placing = mode
        elif self.placing == mode:
            self.placing = None

    def _curves_by_key(self) -> dict[str, Curve]:
        out: dict[str, Curve] = {}
        if self.result is not None:
            for name, curves in self.result.groups().items():
                for c in curves:
                    out[f"{name}|{c.label}"] = c
        return out

    def place_marker(self, group: PlotGroup, x: float, y: float, *, delta: bool = False) -> None:
        """A marker on the curve of ``group`` nearest to the clicked point (x, y)."""
        k = nearest_curve(group.curves, x, y, log_y=group.log_y)
        if k < 0:
            return
        curve = group.curves[k]
        ref = default_reference(self.markers, group.group) if delta else None
        if delta and ref is None:
            delta = False  # no reference yet: the first marker is a plain one
        m = Marker(next_name(self.markers, delta), group.group, curve.label, snap_x(curve, x), ref)
        self.markers.append(m)
        for btn in (self.marker_btn, self.delta_btn):
            btn.blockSignals(True)
            btn.setChecked(False)
            btn.blockSignals(False)
        self.placing = None
        self.refresh_markers()

    def move_marker(self, name: str, x: float) -> None:
        for m in self.markers:
            if m.name == name:
                g = next((g for g in self.groups if g.group == m.group), None)
                c = g.curve_by_label(m.curve) if g else None
                m.x = snap_x(c, x) if c is not None else x
        self.refresh_markers()

    def clear_markers(self) -> None:
        self.markers.clear()
        self.refresh_markers()

    def marker_values(self) -> dict[str, tuple[float, float]]:
        curves = self._curves_by_key()
        out: dict[str, tuple[float, float]] = {}
        for m in self.markers:
            c = curves.get(f"{m.group}|{m.curve}")
            out[m.name] = (m.x, value_at(c, m.x) if c is not None else math.nan)
        return out

    def marker_label(self, name: str) -> str:
        r = next((r for r in readouts(self.markers, self._curves_by_key()) if r.name == name), None)
        if r is None:
            return name
        c = self._curves_by_key().get(f"{r.group}|{r.curve}")
        xu, yu = (c.x_unit, c.y_unit) if c is not None else ("", "")
        if r.ref is not None:
            return f"{name}−{r.ref}: Δx={_si(r.dx, xu)}, Δy={_si(r.dy, yu)}"
        return f"{name}: {_si(r.x, xu)}, {_si(r.y, yu)}"

    def refresh_markers(self) -> None:
        for g in self.groups:
            g.sync_markers()
        rows = readouts(self.markers, self._curves_by_key())
        curves = self._curves_by_key()
        self.marker_table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            c = curves.get(f"{r.group}|{r.curve}")
            xu, yu = (c.x_unit, c.y_unit) if c is not None else ("", "")
            delta = r.ref is not None
            cells = [
                f"{r.name}" + (f" (ref {r.ref})" if delta else ""),
                r.group,
                r.curve,
                _si(r.x, xu),
                _si(r.y, yu),
                _si(r.dx, xu) if delta else "",
                _si(r.dy, yu) if delta else "",
                f"{r.ratio_db:.3f}" if delta and math.isfinite(r.ratio_db) else "",
            ]
            for col, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.marker_table.setItem(i, col, it)
        self.marker_table.resizeColumnsToContents()
        self.marker_table.setVisible(bool(rows))
        if rows:  # as high as its rows (up to 4), so the plots keep the space
            vh = self.marker_table.verticalHeader()
            shown = min(len(rows), 4)
            self.marker_table.setFixedHeight(
                self.marker_table.horizontalHeader().height()
                + sum(vh.sectionSize(i) for i in range(shown))
                + 2 * self.marker_table.frameWidth()
            )

    # --- rendering -----------------------------------------------------------------------------
    def _render(self, result: BenchResult | None = None) -> None:
        result = result or self.result
        if result is None:
            return
        self.result = result
        self._clear()
        ref_by_group: dict[str, list[Curve]] = {}
        for c in self.reference:
            ref_by_group.setdefault(c.group or c.y_label or c.label, []).append(c)
        hist_by_group: dict[str, list[Curve]] = {}
        if self.overlay_history.isChecked():
            for c in self.history.overlay_curves(result):
                hist_by_group.setdefault(c.group or c.y_label or c.label, []).append(c)
        groups = result.groups()
        all_curves = {f"{n}|{c.label}": c for n, cs in groups.items() for c in cs}
        self.markers = keep_valid(self.markers, all_curves)
        for name, curves in groups.items():
            g = PlotGroup(
                name, curves, ref_by_group.get(name, []), hist_by_group.get(name, []), tab=self
            )
            if self.log_x.isChecked():
                g.set_log(x=True)
            if self.log_y.isChecked():
                g.set_log(y=True)
            self.groups.append(g)
        self._arrange(force=True)
        self.refresh_markers()
        self._fill_scalars(result)
        self._update_history_buttons()

    def _fill_scalars(self, result: BenchResult) -> None:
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


__all__ = ["FIT_MIN_HEIGHT", "PLOT_MIN_HEIGHT", "BenchTab", "PlotGroup", "fit_columns"]
