# SPDX-License-Identifier: GPL-3.0-or-later
"""Result objects of the test benches. Every result carries its provenance (design rule 4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


@dataclass
class Curve:
    """One plotted line: ``y`` against ``x`` with labels and units."""

    label: str
    x: FloatArray
    y: FloatArray
    x_label: str = ""
    y_label: str = ""
    x_unit: str = ""
    y_unit: str = ""
    log_x: bool = False
    log_y: bool = False
    group: str = ""  # curves with the same group belong to one plot
    family: str = ""  # value of the family parameter, e.g. "Vds = 0.5 V"
    #: member of a comparison (variant, pin, reference simulator); the label is then
    #: "<variant>: <label of the plain curve>" and plots tell variants apart by line style
    variant: str = ""
    #: the sweep value (corner, temperature, ...) when several devices are compared under a
    #: sweep: the variant is then "<device>, <series>"; plots give each series its own colour
    #: and each device its own line style
    series: str = ""

    def __post_init__(self) -> None:
        self.x = np.asarray(self.x, dtype=float)
        self.y = np.asarray(self.y, dtype=float)
        if self.x.shape != self.y.shape:
            raise ValueError(f"curve {self.label!r}: x and y differ in length")

    @property
    def base_label(self) -> str:
        """The label without the variant prefix: equal for corresponding curves of variants."""
        prefix = f"{self.variant}: "
        if self.variant and self.label.startswith(prefix):
            return self.label[len(prefix) :]
        return self.label


@dataclass
class Scalar:
    name: str
    value: float
    unit: str = ""
    description: str = ""
    valid: bool = True  # False: the definition's conditions are not met (flagged in the GUI)


@dataclass
class Check:
    """Outcome of a runtime sanity check (VER-SELF-nn)."""

    id: str
    passed: bool
    value: float
    limit: float
    message: str = ""

    def __str__(self) -> str:
        mark = "ok" if self.passed else "FAILED"
        return f"{self.id} {mark}: {self.message} ({self.value:.3g} vs. {self.limit:.3g})"


@dataclass
class BenchResult:
    bench_id: str
    title: str
    curves: list[Curve] = field(default_factory=list)
    scalars: dict[str, Scalar] = field(default_factory=dict)
    tables: dict[str, dict[str, Any]] = field(default_factory=dict)  # name -> {column: values}
    notes: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)
    settings: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)

    def curve(self, label: str) -> Curve:
        for c in self.curves:
            if c.label == label:
                return c
        raise KeyError(label)

    def groups(self) -> dict[str, list[Curve]]:
        out: dict[str, list[Curve]] = {}
        for c in self.curves:
            out.setdefault(c.group or c.y_label or c.label, []).append(c)
        return out

    def add_scalar(
        self, name: str, value: float, unit: str = "", description: str = "", valid: bool = True
    ) -> None:
        self.scalars[name] = Scalar(name, float(value), unit, description, valid)

    @property
    def failed_checks(self) -> list[Check]:
        return [c for c in self.checks if not c.passed]


def make_provenance(**extra: Any) -> dict[str, Any]:
    from .. import __version__

    return {
        "tool": f"pdkinspector {__version__}",
        "time": datetime.now(UTC).isoformat(timespec="seconds"),
        **extra,
    }
