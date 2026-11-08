# SPDX-License-Identifier: GPL-3.0-or-later
"""Result history of a bench (FR-GUI-04): the last results with a short label, so that earlier
runs can be shown again or overlaid on the current one."""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from .results import BenchResult, Curve

MAX_ENTRIES = 30


@dataclass
class HistoryEntry:
    label: str
    result: BenchResult
    key: str = ""  # identity of the run (device, corner, settings ...); equal keys are one entry
    stamp: float = field(default_factory=time.time)

    @property
    def title(self) -> str:
        return f"{time.strftime('%H:%M:%S', time.localtime(self.stamp))}  {self.label}"


class ResultHistory:
    """Results of one bench, oldest first; at most ``limit`` entries."""

    def __init__(self, limit: int = MAX_ENTRIES) -> None:
        self.limit = limit
        self.entries: list[HistoryEntry] = []

    def __len__(self) -> int:
        return len(self.entries)

    def add(self, result: BenchResult, label: str, key: str = "") -> int:
        """Record ``result``; a run with the same key moves to the end. Returns its index."""
        if key:
            self.entries = [e for e in self.entries if e.key != key]
        self.entries.append(HistoryEntry(label, result, key))
        if len(self.entries) > self.limit:
            del self.entries[: len(self.entries) - self.limit]
        return len(self.entries) - 1

    def index_of(self, result: BenchResult) -> int:
        for i, e in enumerate(self.entries):
            if e.result is result:
                return i
        return -1

    def clear(self) -> None:
        self.entries.clear()

    def overlay_curves(self, current: BenchResult | None, count: int = 5) -> list[Curve]:
        """Curves of the ``count`` latest entries other than ``current``, labelled with their
        entry, for drawing behind the current result."""
        import dataclasses

        out: list[Curve] = []
        older = [e for e in self.entries if e.result is not current][-count:]
        for k, e in enumerate(reversed(older), 1):
            tag = f"#{k} {e.label}"
            for c in e.result.curves:
                fam = f"{tag}, {c.family}" if c.family else tag
                out.append(dataclasses.replace(c, label=f"{tag}: {c.label}", family=fam))
        return out


__all__ = ["MAX_ENTRIES", "HistoryEntry", "ResultHistory"]
