# SPDX-License-Identifier: GPL-3.0-or-later
"""Small-signal noise analysis (P6-1, P6-2).

All spectral densities are one-sided (V²/Hz, A²/Hz). The noise sources are the OSDI noise
sources of the models (``load_noise`` at the frequency) and the thermal noise 4kT/R of the linear
resistors. A source is a current flowing from node 1 to node 2; its contribution to a quantity is
``S_k |H_k|²`` with ``H_k`` the transfer from that current to the quantity.

* ``output_noise``: voltage noise at an output (adjoint method: one solve per frequency, the
  contribution of every source follows from the adjoint vector).
* ``port_noise_currents``: short-circuit noise-current correlation matrix ``C_Y`` of an N-port
  whose ports are driven by voltage sources, with the admittance matrix.
* ``noise_parameters``: NFmin, Rn, Yopt and F(Ys) from ``Y`` and ``C_Y`` (Hillbrand-Russer).
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from ..circuit.circuit import GROUND, Resistor
from ..circuit.system import System
from ..linalg import Factorization
from ..osdi import abi

FloatArray = npt.NDArray[np.float64]
ComplexArray = npt.NDArray[np.complex128]

K_BOLTZMANN = 1.380649e-23
T0 = 290.0

KIND_THERMAL = "linear-thermal"
KIND_WHITE = "white"
KIND_FLICKER = "flicker"
KIND_TABLE = "table"
_OSDI_KINDS = {
    abi.NOISE_TYPE_WHITE: KIND_WHITE,
    abi.NOISE_TYPE_FLICKER: KIND_FLICKER,
    abi.NOISE_TYPE_TABLE: KIND_TABLE,
}


@dataclass(frozen=True)
class NoiseSource:
    """One noise current source between global unknowns ``n1`` -> ``n2`` (``system.n`` = ground)."""

    element: str
    name: str
    kind: str
    n1: int
    n2: int
    slot: int  # index into ``system.osdi`` (-1 linear resistor, -2 behavioural resistor)
    index: int  # noise source number inside the model (-1 resistor; -2: ``system.behavioral``)
    value: float = 0.0  # resistor: conductance

    @property
    def label(self) -> str:
        return f"{self.element}.{self.name}"


def noise_sources(system: System) -> list[NoiseSource]:
    """All noise sources of the circuit (independent of the operating point and frequency)."""
    out: list[NoiseSource] = []
    dT = system.circuit.temperature - system.circuit.tnom
    for el in system.circuit.elements.values():
        if isinstance(el, Resistor) and el.noisy:
            r = el.r * (1.0 + el.tc1 * dT + el.tc2 * dT * dT)
            a, b = (system._idx(nd) for nd in el.nodes)
            out.append(NoiseSource(el.name, "thermal", KIND_THERMAL, a, b, -1, -1, 1.0 / abs(r)))
    for bi, slot_b in enumerate(system.behavioral):
        # ngspice-47: a behavioural resistor is noiseless unless noisy=1 (measured, DISC-016)
        el_b = slot_b.element
        if el_b.quantity == "r" and el_b.noisy:
            out.append(NoiseSource(el_b.name, "thermal", KIND_THERMAL, slot_b.p, slot_b.m, -2, bi))
    for si, slot in enumerate(system.osdi):
        dev = slot.inst.device
        for k, src in enumerate(dev.noise_sources):
            a_loc, b_loc = (int(v) for v in slot.inst.noise_nodes[k])
            a = int(slot.gidx[a_loc])
            b = system.n if b_loc < 0 else int(slot.gidx[b_loc])
            kind = _OSDI_KINDS.get(src.type, KIND_WHITE)
            out.append(NoiseSource(slot.element.name, src.name, kind, a, b, si, k))
    return out


def source_psd(system: System, sources: Sequence[NoiseSource], freq: float) -> FloatArray:
    """One-sided PSD [A²/Hz] of each source at ``freq``.

    Valid after ``system.eval(x0, "noise")``, which loads the bias point into the instances.
    """
    cache: dict[int, FloatArray] = {}
    kt4 = 4.0 * K_BOLTZMANN * system.temperature
    psd = np.zeros(len(sources))
    for i, s in enumerate(sources):
        if s.slot == -2:  # 4kT/r at the operating point loaded by the last evaluation
            b = system.behavioral[s.index]
            psd[i] = kt4 * abs(b.element.scale / b.value)
        elif s.slot < 0:
            psd[i] = kt4 * s.value
        else:
            if s.slot not in cache:
                cache[s.slot] = system.osdi[s.slot].inst.noise_psd(freq)
            psd[i] = cache[s.slot][s.index]
    return psd


def _injection(system: System, sources: Sequence[NoiseSource]) -> FloatArray:
    """Matrix E [unknown, source]: +1 at the source's node 1, -1 at node 2 (KCL rows)."""
    E = np.zeros((system.n + 1, len(sources)))
    for k, s in enumerate(sources):
        E[s.n1, k] += 1.0
        E[s.n2, k] -= 1.0
    return E[: system.n]


@dataclass
class NoiseResult:
    freqs: FloatArray
    sources: list[NoiseSource]
    total: FloatArray  # [f] output PSD (V²/Hz)
    contributions: FloatArray  # [f, source] (V²/Hz)

    def by_element(self) -> dict[str, FloatArray]:
        """Contributions summed per element and noise-source name (``element.name``)."""
        out: dict[str, FloatArray] = {}
        for k, s in enumerate(self.sources):
            out[s.label] = out.get(s.label, 0.0) + self.contributions[:, k]
        return out

    def by_kind(self) -> dict[str, FloatArray]:
        out: dict[str, FloatArray] = {}
        for k, s in enumerate(self.sources):
            out[s.kind] = out.get(s.kind, 0.0) + self.contributions[:, k]
        return out

    def integrated(self, f_lo: float | None = None, f_hi: float | None = None) -> float:
        """∫ S df over [f_lo, f_hi] (trapezoid in log f, for log-spaced grids)."""
        f = self.freqs
        m = np.ones(len(f), dtype=bool)
        if f_lo is not None:
            m &= f >= f_lo
        if f_hi is not None:
            m &= f <= f_hi
        ff, ss = f[m], self.total[m]
        return float(np.sum(0.5 * (ss[1:] * ff[1:] + ss[:-1] * ff[:-1]) * np.diff(np.log(ff))))


def output_noise(
    system: System,
    x0: FloatArray,
    freqs: Sequence[float] | FloatArray,
    out_pos: str,
    out_neg: str = GROUND,
) -> NoiseResult:
    """Output voltage noise between two nodes, with the contribution of every noise source."""
    ev = system.eval(x0, "noise")
    srcs = noise_sources(system)
    E = _injection(system, srcs)
    eo = np.zeros(system.n)
    if out_pos != GROUND:
        eo[system.index(out_pos)] += 1.0
    if out_neg != GROUND:
        eo[system.index(out_neg)] -= 1.0
    fr = np.asarray(freqs, dtype=float)
    contrib = np.zeros((len(fr), len(srcs)))
    for k, f in enumerate(fr):
        A = ev.G + 2j * np.pi * f * ev.C
        z = Factorization(A.T).solve(eo.astype(complex))  # adjoint: A^T z = e_out
        h = z @ E  # transfer of each source to the output
        contrib[k] = source_psd(system, srcs, f) * np.abs(h) ** 2
    return NoiseResult(fr, srcs, contrib.sum(axis=1), contrib)


@dataclass
class PortNoise:
    freqs: FloatArray
    Y: ComplexArray  # [f, N, N]
    CY: ComplexArray  # [f, N, N] short-circuit noise-current correlation (A²/Hz)
    sources: list[NoiseSource]
    contributions: FloatArray  # [f, source, N] |port current|² share per source (A²/Hz)


def port_noise_currents(
    system: System,
    x0: FloatArray,
    freqs: Sequence[float] | FloatArray,
    ports: Sequence[str],
    exclude: Collection[str] = (),
) -> PortNoise:
    """Admittance matrix and noise-current correlation matrix of the voltage-source ports.

    ``C_Y[a, b] = Σ_k S_k I_k[a] conj(I_k[b])`` where ``I_k`` are the currents the sources
    ``ports`` deliver into the circuit when noise source ``k`` fires and all ports are shorted.
    Sources whose kind is in ``exclude`` (e.g. ``"flicker"``) are left out.
    """
    ev = system.eval(x0, "noise")
    srcs = [s for s in noise_sources(system) if s.kind not in exclude]
    E = _injection(system, srcs)
    fr = np.asarray(freqs, dtype=float)
    npo = len(ports)
    rows = [system.branch(p) for p in ports]
    B = np.stack([system.ac_excitation({p: 1.0}) for p in ports], axis=1)
    Y = np.zeros((len(fr), npo, npo), dtype=complex)
    CY = np.zeros((len(fr), npo, npo), dtype=complex)
    contrib = np.zeros((len(fr), len(srcs), npo))
    for k, f in enumerate(fr):
        fac = Factorization(ev.G + 2j * np.pi * f * ev.C)
        Y[k] = fac.solve(B)[rows, :]  # = -(-X): current delivered into the circuit
        Ik = -fac.solve(-E.astype(complex))[rows, :]  # [port, source], current into the circuit
        S = source_psd(system, srcs, f)
        CY[k] = (Ik * S[None, :]) @ Ik.conj().T
        contrib[k] = (S[:, None] * np.abs(Ik.T) ** 2).reshape(len(srcs), npo)
    return PortNoise(fr, Y, CY, srcs, contrib)


@dataclass
class NoiseParameters:
    freqs: FloatArray
    Rn: FloatArray  # [f] ohm
    Yopt: ComplexArray  # [f] S
    Fmin: FloatArray  # [f] linear
    Gu: FloatArray  # [f] S
    Ycor: ComplexArray  # [f] S
    CA: ComplexArray  # [f, 2, 2] correlation matrix of (vn, in) at the input, A/V units

    @property
    def nfmin_db(self) -> FloatArray:
        return np.asarray(10.0 * np.log10(self.Fmin))

    def gamma_opt(self, z0: float = 50.0) -> ComplexArray:
        y0 = 1.0 / z0
        return np.asarray((y0 - self.Yopt) / (y0 + self.Yopt))

    def noise_factor(self, Ys: complex | ComplexArray) -> FloatArray:
        """F for the source admittance ``Ys`` (scalar or [f]); source at T0 = 290 K."""
        Ys = np.asarray(Ys, dtype=complex)
        Gs = Ys.real
        return np.asarray(1.0 + (self.Gu + self.Rn * np.abs(Ys + self.Ycor) ** 2) / Gs, dtype=float)

    def nf_db(self, Ys: complex | ComplexArray) -> FloatArray:
        return np.asarray(10.0 * np.log10(self.noise_factor(Ys)))


def noise_parameters(
    Y: ComplexArray, CY: ComplexArray, freqs: FloatArray, t0: float = T0
) -> NoiseParameters:
    """Noise parameters of a two-port from ``Y`` and the short-circuit noise correlation ``C_Y``.

    The input-referred sources are ``vn = -i2/Y21`` and ``in = i1 - (Y11/Y21) i2``
    (ABCD representation, ``[vn, in] = T [i1, i2]`` with ``T = [[0, B], [1, D]]``,
    ``B = -1/Y21``, ``D = -Y11/Y21``), whose correlation matrix is ``C_A = T C_Y T^H``.
    ``t0`` is the temperature of the source resistance in the definition of F (IEEE: 290 K).
    """
    four_kt0 = 4.0 * K_BOLTZMANN * t0
    nf = len(freqs)
    CA = np.zeros((nf, 2, 2), dtype=complex)
    for k in range(nf):
        B = -1.0 / Y[k, 1, 0]
        D = -Y[k, 0, 0] / Y[k, 1, 0]
        T = np.array([[0.0, B], [1.0, D]], dtype=complex)
        CA[k] = T @ CY[k] @ T.conj().T
    sv = CA[:, 0, 0].real
    Rn = sv / four_kt0
    Ycor = np.asarray(CA[:, 1, 0] / CA[:, 0, 0], dtype=complex)  # <in vn*> / <|vn|²>
    Gu = (CA[:, 1, 1].real - np.abs(CA[:, 0, 1]) ** 2 / sv) / four_kt0
    Gu = np.maximum(Gu, 0.0)
    Gopt = np.sqrt(Gu / Rn + Ycor.real**2)
    Yopt = Gopt - 1j * Ycor.imag
    Fmin = 1.0 + 2.0 * Rn * (Gopt + Ycor.real)
    return NoiseParameters(np.asarray(freqs, dtype=float), Rn, Yopt, Fmin, Gu, Ycor, CA)
