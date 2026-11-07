# SPDX-License-Identifier: GPL-3.0-or-later
"""Background tasks (FR-GUI-03): scan, catalogue build and bench runs in a thread pool.

A task is a plain callable object taking a progress function and a cancel token; ``TaskRunner``
runs it in a ``QThreadPool`` thread and reports through Qt signals, so the GUI stays responsive and
every computation can be cancelled.
"""

from __future__ import annotations

import traceback
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, QRunnable, Signal

from ..core.scan.scanner import CancelToken
from ..core.testbench.framework import Cancelled

Task = Callable[[Callable[[float, str], None], CancelToken], Any]


class Signals(QObject):
    progress = Signal(float, str)
    finished = Signal(object)
    failed = Signal(str)
    cancelled = Signal()


class TaskRunner(QRunnable):
    """Runs ``task`` off the GUI thread; results arrive on ``signals``."""

    def __init__(self, task: Task, token: CancelToken | None = None) -> None:
        super().__init__()
        self.task = task
        self.token = token or CancelToken()
        self.signals = Signals()

    def run(self) -> None:
        try:
            result = self.task(self.signals.progress.emit, self.token)
        except Cancelled:
            self.signals.cancelled.emit()
        except Exception as exc:
            self.signals.failed.emit(f"{exc}\n{traceback.format_exc()}")
        else:
            if self.token.cancelled:
                self.signals.cancelled.emit()
            else:
                self.signals.finished.emit(result)
