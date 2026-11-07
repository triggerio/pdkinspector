# SPDX-License-Identifier: GPL-3.0-or-later
"""Reader for SPICE raw files (ngspice, VACASK, Xyce): ASCII and binary, real and complex.

A file may contain several plots one after another; :func:`read_raw` returns all of them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
import numpy.typing as npt


@dataclass
class RawPlot:
    title: str = ""
    plotname: str = ""
    flags: str = ""
    names: list[str] = field(default_factory=list)
    types: list[str] = field(default_factory=list)
    data: npt.NDArray[np.float64] | npt.NDArray[np.complex128] = field(
        default_factory=lambda: np.zeros((0, 0))
    )

    @property
    def is_complex(self) -> bool:
        return "complex" in self.flags.lower()

    def __getitem__(self, name: str) -> npt.NDArray[np.float64] | npt.NDArray[np.complex128]:
        try:
            i = self.names.index(name)
        except ValueError:
            lower = [n.lower() for n in self.names]
            try:
                i = lower.index(name.lower())
            except ValueError:
                raise KeyError(f"{name!r} not in {self.names}") from None
        return self.data[:, i]

    def as_dict(self) -> dict[str, npt.NDArray[np.float64] | npt.NDArray[np.complex128]]:
        return {n: self.data[:, i] for i, n in enumerate(self.names)}


def read_raw(path: str | Path) -> list[RawPlot]:
    buf = Path(path).read_bytes()
    pos = 0
    plots: list[RawPlot] = []
    while pos < len(buf):
        plot = RawPlot()
        nvars = npoints = 0
        # header
        while True:
            end = buf.index(b"\n", pos)
            line = buf[pos:end].decode("latin-1").rstrip("\r")
            pos = end + 1
            key, _, val = line.partition(":")
            k = key.strip().lower()
            if k == "title":
                plot.title = val.strip()
            elif k == "plotname":
                plot.plotname = val.strip()
            elif k == "flags":
                plot.flags = val.strip()
            elif k == "no. variables":
                nvars = int(val)
            elif k == "no. points":
                npoints = int(val)
            elif k == "variables":
                for _ in range(nvars):
                    end = buf.index(b"\n", pos)
                    line_v = buf[pos:end].decode("latin-1").rstrip("\r")
                    pos = end + 1
                    # tab separated: <index> <name> <type> [...]; names may contain spaces
                    parts = [x for x in line_v.split("	") if x != ""]
                    if len(parts) < 2:
                        parts = line_v.split()
                    plot.names.append(parts[1].strip())
                    plot.types.append(parts[2].strip() if len(parts) > 2 else "")
            elif k == "binary":
                ncomp = 2 if plot.is_complex else 1
                count = npoints * nvars * ncomp
                arr = np.frombuffer(buf, dtype="<f8", count=count, offset=pos)
                pos += 8 * count
                if ncomp == 2:
                    plot.data = (arr[0::2] + 1j * arr[1::2]).reshape(npoints, nvars)
                else:
                    plot.data = arr.reshape(npoints, nvars).copy()
                break
            elif k == "values":
                rows = []
                for _ in range(npoints):
                    row: list[complex] = []
                    while len(row) < nvars:
                        end = buf.index(b"\n", pos)
                        toks = buf[pos:end].decode("latin-1").split()
                        pos = end + 1
                        if not toks:
                            continue
                        if not row:
                            toks = toks[1:]  # point index
                        for t in toks:
                            if "," in t:
                                re_, im_ = t.split(",")
                                row.append(complex(float(re_), float(im_)))
                            else:
                                row.append(complex(float(t), 0.0))
                    rows.append(row)
                arr2 = np.array(rows, dtype=complex).reshape(npoints, nvars)
                plot.data = arr2 if plot.is_complex else arr2.real.copy()
                break
        plots.append(plot)
        # skip blank lines between plots
        while pos < len(buf) and buf[pos : pos + 1] in (b"\n", b"\r"):
            pos += 1
    return plots
