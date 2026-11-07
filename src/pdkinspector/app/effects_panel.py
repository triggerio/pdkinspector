# SPDX-License-Identifier: GPL-3.0-or-later
"""Effects panel (FR-EFF-01/02, P8-2): the physical effects of the selected device's compact
model with status and evidence, and the "prove it" perturbation of each effect."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.effects import (
    MODELLED,
    NOT_IN_MODEL,
    SWITCHED_OFF,
    EffectStatus,
    ModelView,
    ProofResult,
    inspect_device,
    prove,
)
from ..core.session import DeviceUnderTest

COLUMNS = ["Category", "Effect", "Status", "Evidence", "Proof"]
STATUS_COLOR = {
    MODELLED: "#2e7d32",
    SWITCHED_OFF: "#ef6c00",
    NOT_IN_MODEL: "#757575",
}
# starts a background task: (task(progress, token) -> result, done(result), busy text)
Starter = Callable[[Any, Any, str], None]


class EffectsPanel(QWidget):
    def __init__(self, start: Starter | None = None) -> None:
        super().__init__()
        self._start = start
        self.dut: DeviceUnderTest | None = None
        self.view: ModelView | None = None
        self.table_data: list[EffectStatus] = []
        self.proofs: dict[str, ProofResult] = {}
        self.header = QLabel("select a device")
        self.header.setWordWrap(True)
        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setWordWrap(True)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.prove_all_btn = QPushButton("Prove all")
        self.prove_all_btn.clicked.connect(self.prove_all)
        self.prove_all_btn.setEnabled(False)
        top = QHBoxLayout()
        top.addWidget(self.header, 1)
        top.addWidget(self.prove_all_btn)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.table, 1)

    # --- content -------------------------------------------------------------------------
    def show_device(self, dut: DeviceUnderTest | None) -> None:
        self.dut, self.view, self.table_data, self.proofs = dut, None, [], {}
        self.table.setRowCount(0)
        self.prove_all_btn.setEnabled(False)
        if dut is None:
            self.header.setText("select a device")
            return
        try:
            view, table = inspect_device(dut)
        except Exception as exc:
            self.header.setText(f"effects of {dut.device.name}: {exc}")
            return
        if view is None:
            self.header.setText(f"{dut.device.name}: no effect rules for this model")
            return
        self.view, self.table_data = view, table
        n_on = sum(s.status == MODELLED for s in table)
        n_off = sum(s.status == SWITCHED_OFF for s in table)
        self.header.setText(
            f"{dut.device.name}: {view.osdi} - {n_on} effects modelled, {n_off} switched off, "
            f"{len(table) - n_on - n_off} not in the model or unknown"
            + (f" (also: {', '.join(view.extra_elements)})" if view.extra_elements else "")
        )
        self.table.setRowCount(len(table))
        for r, st in enumerate(table):
            self._fill_row(r, st)
        self.table.resizeColumnsToContents()
        self.prove_all_btn.setEnabled(any(s.can_prove for s in table))

    def _fill_row(self, r: int, st: EffectStatus) -> None:
        cells = [st.rule.category, st.rule.label, st.status, self._evidence(st)]
        for c, text in enumerate(cells):
            item = QTableWidgetItem(text)
            if c == 2:
                item.setForeground(QBrush(QColor(STATUS_COLOR.get(st.status, "#b00020"))))
            if c == 3 and st.rule.note:
                item.setToolTip(st.rule.note)
            self.table.setItem(r, c, item)
        btn = QPushButton("Prove it" if st.can_prove else "-")
        btn.setEnabled(st.can_prove)
        btn.clicked.connect(lambda _=False, row=r: self.prove_row(row))
        self.table.setCellWidget(r, 4, btn)

    @staticmethod
    def _evidence(st: EffectStatus) -> str:
        text = st.evidence_text() or st.detail
        return text

    # --- proofs --------------------------------------------------------------------------
    def prove_row(self, row: int) -> None:
        self._run_proofs([row])

    def prove_all(self) -> None:
        self._run_proofs([r for r, s in enumerate(self.table_data) if s.can_prove])

    def _run_proofs(self, rows: list[int]) -> None:
        dut, view = self.dut, self.view
        if dut is None or view is None or not rows:
            return
        statuses = [self.table_data[r] for r in rows]

        def task(progress, token):  # type: ignore[no-untyped-def]
            out: list[ProofResult] = []
            cache: dict[tuple[str, str], float] = {}
            for k, st in enumerate(statuses):
                if token.cancelled:
                    break
                progress(k / len(statuses), f"proving {st.rule.label}")
                out.append(prove(dut, view, st, cache=cache))
            return out

        def done(results: list[ProofResult]) -> None:
            self.apply_proofs(rows[: len(results)], results)

        if self._start is None:
            done(task(lambda *_: None, _NoToken()))
        else:
            self._start(task, done, "proving effects ...")

    def apply_proofs(self, rows: list[int], results: list[ProofResult]) -> None:
        for r, res in zip(rows, results, strict=True):
            self.proofs[res.effect] = res
            changed = ", ".join(f"{k} = {v:g}" for k, v in res.applied.items())
            item = QTableWidgetItem(("proven" if res.ok else "NOT proven") + f" ({changed})")
            item.setForeground(QBrush(QColor("#2e7d32" if res.ok else "#b00020")))
            item.setToolTip(res.summary())
            self.table.removeCellWidget(r, 4)
            self.table.setItem(r, 4, item)


class _NoToken:
    cancelled = False
