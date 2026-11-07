# SPDX-License-Identifier: GPL-3.0-or-later
"""Small-signal AC analysis and two-port extraction (P2-4).

At the operating point x0 the system is linearized (resistive and reactive Jacobians from one
AC-mode evaluation, i.e. integrators enabled) and (G + jωC) X + B = 0 is solved per frequency.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..circuit.system import System
from ..linalg import Factorization

FloatArray = npt.NDArray[np.float64]
ComplexArray = npt.NDArray[np.complex128]


@dataclass
class Linearization:
    system: System
    x0: FloatArray
    G: FloatArray
    C: FloatArray

    def matrix(self, freq: float) -> ComplexArray:
        return self.G + 2j * np.pi * freq * self.C


def linearize(system: System, x0: FloatArray) -> Linearization:
    ev = system.eval(x0, "ac")
    return Linearization(system, np.asarray(x0, dtype=float), ev.G.copy(), ev.C.copy())


@dataclass
class AcResult:
    system: System
    freqs: FloatArray
    X: ComplexArray  # [frequency, unknown]

    def v(self, node: str) -> ComplexArray:
        return np.asarray(self.X[:, self.system.index(node)])

    def i(self, element: str) -> ComplexArray:
        return np.asarray(self.X[:, self.system.branch(element)])


def ac_analysis(
    system: System,
    x0: FloatArray,
    freqs: Sequence[float] | FloatArray,
    sources: Mapping[str, complex] | None = None,
) -> AcResult:
    """AC response to the sources' ``ac`` phasors (or to ``sources``)."""
    lin = linearize(system, x0)
    B = system.ac_excitation(sources)
    fr = np.asarray(freqs, dtype=float)
    X = np.zeros((len(fr), system.n), dtype=complex)
    for k, f in enumerate(fr):
        X[k] = -Factorization(lin.matrix(f)).solve(B)
    return AcResult(system, fr, X)


def port_admittance(
    system: System,
    x0: FloatArray,
    freqs: Sequence[float] | FloatArray,
    ports: Sequence[str],
) -> ComplexArray:
    """N-port admittance matrix Y[f, i, j] seen through the voltage sources ``ports``.

    Each port is a voltage source from the port node to the reference; Y_ij is the current
    delivered by source i into the circuit for 1 V at port j and 0 V at the other ports (all
    other sources AC-shorted / AC-open as usual).
    """
    lin = linearize(system, x0)
    fr = np.asarray(freqs, dtype=float)
    np_ = len(ports)
    B = np.stack([system.ac_excitation({p: 1.0}) for p in ports], axis=1)
    rows = [system.branch(p) for p in ports]
    Y = np.zeros((len(fr), np_, np_), dtype=complex)
    for k, f in enumerate(fr):
        X = -Factorization(lin.matrix(f)).solve(B)
        # branch current flows from + through the source: current into the circuit is -X
        Y[k] = -X[rows, :]
    return Y
