# SPDX-License-Identifier: GPL-3.0-or-later
"""Comparison panel (FR-CMP-01…03): overlay of corners, temperatures, geometries, an instance
parameter, alternative compact models or another device; difference plot; pinned curves."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.compare import (
    Pinboard,
    Variant,
    alternative_models,
    corner_variants,
    device_variants,
    difference,
    geometry_variants,
    overlay,
    parameter_variants,
    run_variants,
    temperature_variants,
)
from ..core.results import BenchResult

if TYPE_CHECKING:
    from .window import MainWindow

MODES = (
    "Corners",
    "Temperatures",
    "Geometry presets",
    "Instance parameter",
    "Compact model",
    "Other device",
)
HINTS = {
    "Temperatures": "values in °C, e.g. -40, 27, 125",
    "Instance parameter": "name and values, e.g. w: 1u, 2u, 4u (instance units)",
    "Corners": "empty = all corners of the device",
    "Geometry presets": "minimum, typical and large of the device",
    "Compact model": "alternative compiled model of the same device (PSP103 QS/NQS, VBIC 4T/5T)",
    "Other device": "a device of the same class from any loaded library (e.g. VBIC vs. HICUM)",
}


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
        self.last: BenchResult | None = None
        self.mode = QComboBox()
        self.mode.addItems(MODES)
        self.mode.currentTextChanged.connect(self._mode_changed)
        self.values = QLineEdit()
        self.device_pick = QComboBox()  # "Other device": devices of the same class
        self.device_pick.setMinimumWidth(220)
        self.device_pick.setVisible(False)
        self._device_choices: list[Variant] = []
        self.run_btn = QPushButton("Compare")
        self.run_btn.clicked.connect(self.run)
        self.diff_box = QCheckBox("show difference to the first")
        self.rel_box = QCheckBox("relative (%)")
        self.pin_btn = QPushButton("Pin current curves")
        self.pin_btn.clicked.connect(self.pin_current)
        self.clear_btn = QPushButton("Clear pins")
        self.clear_btn.clicked.connect(self.clear_pins)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        row1 = QHBoxLayout()
        row1.addWidget(QLabel("Compare:"))
        for w1 in (self.mode, self.values, self.device_pick, self.run_btn):
            row1.addWidget(w1)
        row2 = QHBoxLayout()
        for w2 in (self.diff_box, self.rel_box, self.pin_btn, self.clear_btn):
            row2.addWidget(w2)
        row2.addStretch(1)
        lay = QVBoxLayout(self)
        lay.addLayout(row1)
        lay.addLayout(row2)
        lay.addWidget(self.status)
        lay.addStretch(1)
        self._mode_changed(self.mode.currentText())

    def _mode_changed(self, mode: str) -> None:
        self.values.setPlaceholderText(HINTS.get(mode, ""))
        self.values.setEnabled(mode in ("Temperatures", "Instance parameter", "Corners"))
        other = mode == "Other device"
        self.values.setVisible(not other)
        self.device_pick.setVisible(other)
        self.device_pick.setToolTip(HINTS["Other device"])
        if other:
            self.refresh_devices()

    def refresh_devices(self) -> None:
        """Fill the device list with the devices of the selected device's class."""
        w = self.owner
        self.device_pick.clear()
        self._device_choices = []
        if w.session is None or w.device is None:
            return
        base = {str(s.entry.path): s for s in w.sessions.values()}
        base.setdefault(str(w.session.entry.path), w.session)
        self._device_choices = device_variants(
            list(base.values()),
            w.device.device_class,
            exclude=(base[str(w.session.entry.path)], w.device.name),
        )
        self.device_pick.addItems([v.label for v in self._device_choices])

    # --- variants ----------------------------------------------------------------------------
    def variants(self) -> list[Variant]:
        w = self.owner
        if w.session is None or w.device is None:
            raise ValueError("select a device first")
        mode, text = self.mode.currentText(), self.values.text().strip()
        if mode == "Temperatures":
            return temperature_variants(parse_numbers(text or "-40, 27, 125"))
        if mode == "Corners":
            all_corners = corner_variants(w.session, w.device.name)
            wanted = {t.strip() for t in text.split(",") if t.strip()}
            return [v for v in all_corners if not wanted or v.label in wanted]
        if mode == "Geometry presets":
            return geometry_variants(w.session, w.device.name)
        if mode == "Instance parameter":
            name, _, rest = text.partition(":")
            if not rest:
                raise ValueError("write the parameter as 'name: v1, v2, ...'")
            return parameter_variants(name.strip().lower(), parse_numbers(rest))
        if mode == "Other device":
            k = self.device_pick.currentIndex()
            if not 0 <= k < len(self._device_choices):
                raise ValueError("no other device of this class is loaded")
            return [Variant(w.device.name), self._device_choices[k]]
        dut = w.session.instantiate(
            w.device.name, w.instance_params(), temperature=float(w.temp_box.value())
        )
        alts = alternative_models(dut)
        if not alts:
            raise ValueError("this device has no alternative compact model")
        return [Variant("as simulated"), *alts]

    def run(self) -> None:
        w = self.owner
        tab = w.current_tab()
        if tab is None:
            return
        try:
            variants = self.variants()
            settings = w.bench_settings(tab.bench_id)
            params = w.instance_params()
        except Exception as exc:
            self.status.setText(f"cannot compare: {exc}")
            return
        if len(variants) < 2:
            self.status.setText("need at least two variants to compare")
            return
        w.debounce.stop()  # a pending single-device run must not replace the comparison
        if w.run_token is not None:
            w.run_token.cancel()
        session, device, bench_id = w.session, w.device.name, tab.bench_id  # type: ignore[union-attr]
        temperature = float(w.temp_box.value())
        show_diff, rel = self.diff_box.isChecked(), self.rel_box.isChecked()

        def task(progress, token):  # type: ignore[no-untyped-def]
            res = run_variants(
                session,  # type: ignore[arg-type]
                device,
                bench_id,
                variants,
                base_params=params,
                base_temperature=temperature,
                settings=settings,
                progress=progress,
            )
            labels = [v.label for v in variants]
            out = overlay(res, labels)
            if show_diff:
                out = difference(res[1], res[0], relative=rel, labels=(labels[1], labels[0]))
            return out, labels

        def done(payload: Any) -> None:
            result, labels = payload
            self.last = result
            tab.show_result(
                result,
                self.pins.for_bench(bench_id),
                history_label=("difference " if show_diff else "compare ") + " / ".join(labels),
            )
            self.status.setText(
                ("difference " if show_diff else "overlay ")
                + " / ".join(labels)
                + " (change a setting to return to the single device)"
            )

        w.start(task, done, busy="comparing ...")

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
