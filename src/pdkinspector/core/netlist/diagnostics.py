# SPDX-License-Identifier: GPL-3.0-or-later
"""Diagnostics of the netlist front-end (FR-PARSE-09).

Parsing and elaboration are lenient: problems are collected, not raised. Every diagnostic carries
a stable ``code`` (used by the known-limitations log), a severity and the source position.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from enum import Enum


class Severity(Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


@dataclass(frozen=True)
class SourceLoc:
    """Position of a statement: file path and 1-based first physical line."""

    file: str = "<memory>"
    line: int = 0

    def __str__(self) -> str:
        return f"{self.file}:{self.line}"


@dataclass(frozen=True)
class Diagnostic:
    severity: Severity
    code: str
    message: str
    loc: SourceLoc = SourceLoc()

    def __str__(self) -> str:
        return f"{self.loc}: {self.severity.value}: [{self.code}] {self.message}"


class Diagnostics:
    """Collector shared by all front-end stages."""

    def __init__(self) -> None:
        self.items: list[Diagnostic] = []

    def add(
        self, severity: Severity, code: str, message: str, loc: SourceLoc | None = None
    ) -> None:
        self.items.append(Diagnostic(severity, code, message, loc or SourceLoc()))

    def info(self, code: str, message: str, loc: SourceLoc | None = None) -> None:
        self.add(Severity.INFO, code, message, loc)

    def warning(self, code: str, message: str, loc: SourceLoc | None = None) -> None:
        self.add(Severity.WARNING, code, message, loc)

    def error(self, code: str, message: str, loc: SourceLoc | None = None) -> None:
        self.add(Severity.ERROR, code, message, loc)

    def __iter__(self) -> Iterator[Diagnostic]:
        return iter(self.items)

    def __len__(self) -> int:
        return len(self.items)

    def extend(self, other: Diagnostics) -> None:
        self.items.extend(other.items)

    def errors(self) -> list[Diagnostic]:
        return [d for d in self.items if d.severity is Severity.ERROR]

    def by_code(self) -> Counter[str]:
        return Counter(d.code for d in self.items)

    def with_code(self, code: str) -> list[Diagnostic]:
        return [d for d in self.items if d.code == code]
