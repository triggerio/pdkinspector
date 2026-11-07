# SPDX-License-Identifier: GPL-3.0-or-later
"""Harmonic balance, single and multi tone (P7-2, P7-3).

Steady state of ``f(x) + dq(x)/dt + sources = 0`` for a quasi-periodic excitation with tones
``f_1 .. f_m``. The unknown spectrum contains the frequencies ``k . f`` for the index vectors
``k`` of a truncation (box or diamond) in the half-plane; a signal is

    x(t) = A_0 + Re sum_k A_k exp(j k.w t)          (A_k: peak phasors)

``f`` and ``q`` are evaluated in the time domain on a regular grid in the tone phases (the
transform is an explicit DFT; the grid resolves products of two harmonics at least twice) and
projected back, so residual and Jacobian are those of the same discrete problem and Newton
converges quadratically. The Jacobian blocks only depend on the index differences, which are
evaluated once per iteration from the Fourier coefficients of ``G(t)`` and ``C(t)``.

Thermal nodes (unknown kind ``K``) can be frozen (``isothermal=True``, default): they keep their DC
value and have no harmonics, which is the physical situation at RF (thermal time constants >> 1/f).
"""

from __future__ import annotations

import itertools
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt

from ..circuit.system import System
from ..linalg import Factorization
from ..linalg import solve as lin_solve

FloatArray = npt.NDArray[np.float64]
ComplexArray = npt.NDArray[np.complex128]
Index = tuple[int, ...]


_DEBUG = bool(os.environ.get("PDKINSPECTOR_HB_DEBUG"))


class HbError(RuntimeError):
    pass


@dataclass(frozen=True)
class Drive:
    """Tone ``tone``: ``source`` (voltage or current source) delivers ``amplitude`` (peak)."""

    source: str
    tone: int
    amplitude: float
    phase: float = 0.0  # radians, cosine reference


@dataclass(frozen=True)
class HbSpec:
    tones: tuple[float, ...]  # Hz
    harmonics: tuple[int, ...]  # K_i per tone
    truncation: str = "box"  # "box" or "diamond" (|k1| + |k2| + ... <= max(K_i))
    oversample: int = 2  # grid points per axis: oversample * (2 K_i) + 1 (at least 4 K_i + 1)

    def __post_init__(self) -> None:
        if len(self.tones) != len(self.harmonics) or not self.tones:
            raise ValueError("one harmonic order per tone")
        if self.truncation not in ("box", "diamond"):
            raise ValueError(self.truncation)

    def indices(self) -> list[Index]:
        """Half-plane index vectors, DC first."""
        out: list[Index] = [tuple(0 for _ in self.tones)]
        ranges = [range(-k, k + 1) for k in self.harmonics]
        cap = max(self.harmonics)
        for k in itertools.product(*ranges):
            if all(c == 0 for c in k):
                continue
            first = next(c for c in k if c != 0)
            if first < 0:
                continue
            if self.truncation == "diamond" and sum(abs(c) for c in k) > cap:
                continue
            out.append(tuple(k))
        return out

    def grid(self) -> FloatArray:
        """Sample phases ``theta[s, tone]``."""
        n = [max(self.oversample * 2 * k + 1, 4 * k + 1) for k in self.harmonics]
        axes = [2 * np.pi * np.arange(m) / m for m in n]
        mesh = np.meshgrid(*axes, indexing="ij")
        return np.stack([m.ravel() for m in mesh], axis=1)


@dataclass
class HbSolution:
    system: System
    spec: HbSpec
    indices: list[Index]
    x0: FloatArray  # DC part, [n]
    A: ComplexArray  # peak phasors [index, n]; row 0 (DC) is zero (see x0)
    drives: tuple[Drive, ...]
    scale: float = 1.0
    iterations: int = 0

    def freq(self, k: Index) -> float:
        return float(np.dot(k, self.spec.tones))

    @property
    def freqs(self) -> FloatArray:
        return np.array([self.freq(k) for k in self.indices])

    def position(self, k: Index) -> int:
        return self.indices.index(tuple(k))

    def phasor(self, name: str, k: Index) -> complex:
        """Peak phasor of an unknown at index ``k`` (DC: the real DC value)."""
        i = self.system.index(name)
        pos = self.position(k)
        return complex(self.x0[i]) if pos == 0 else complex(self.A[pos, i])

    def spectrum(self, name: str) -> ComplexArray:
        """Peak phasors of ``name`` at all indices (DC value in the first entry)."""
        i = self.system.index(name)
        out = np.array(self.A[:, i], dtype=complex)
        out[0] = self.x0[i]
        return out

    def waveform(self, name: str, t: FloatArray) -> FloatArray:
        i = self.system.index(name)
        w = np.full(len(t), self.x0[i], dtype=float)
        for pos, k in enumerate(self.indices):
            if pos:
                w += np.real(self.A[pos, i] * np.exp(2j * np.pi * self.freq(k) * t))
        return w


@dataclass
class _Layout:
    """Which (harmonic, unknown) pairs are free: all, except harmonics of frozen unknowns."""

    n: int
    m: int
    free_ac: np.ndarray  # bool [n]: unknown has harmonics

    def size(self) -> int:
        return self.n + 2 * (self.m - 1) * int(self.free_ac.sum())


def _fourier(E: ComplexArray, M: ComplexArray) -> ComplexArray:
    """``(1/S) sum_s M_s exp(-j d.theta_s)`` for every row ``d`` of ``E`` (= exp(-j d.theta))."""
    s = M.shape[0]
    flat = M.reshape(s, -1)
    return np.asarray((E @ flat) / s).reshape((E.shape[0], *M.shape[1:]))


class HarmonicBalance:
    def __init__(
        self,
        system: System,
        spec: HbSpec,
        x_dc: FloatArray,
        *,
        isothermal: bool = True,
        reltol: float = 1e-8,
        abstol: float = 1e-13,
        max_iter: int = 25,
    ) -> None:
        self.system = system
        self.spec = spec
        self.x_dc = np.asarray(x_dc, dtype=float).copy()
        self.reltol = reltol
        self.abstol = abstol
        self.max_iter = max_iter
        self.indices = spec.indices()
        self.m = len(self.indices)
        self.n = system.n
        self.theta = spec.grid()
        self.S = self.theta.shape[0]
        k_arr = np.array(self.indices, dtype=float)  # [m, tones]
        self.k_arr = k_arr
        self.omega = 2 * np.pi * (k_arr @ np.array(spec.tones))  # [m]
        phase = self.theta @ k_arr.T  # [S, m]
        self.cos = np.cos(phase)
        self.sin = np.sin(phase)
        self.proj = np.exp(-1j * phase).T  # [m, S] projection on exp(-j k theta)
        free = np.ones(self.n, dtype=bool)
        if isothermal:
            free &= system.unknown_kind != "K"
        self.layout = _Layout(self.n, self.m, free)
        self.free_idx = np.nonzero(free)[0]
        self.nf = len(self.free_idx)
        # all index differences/sums needed for the Jacobian
        diffs: dict[Index, int] = {}
        for ka in self.indices:
            for kb in self.indices:
                for sgn in (-1, 1):
                    d = tuple(int(a + sgn * b) for a, b in zip(ka, kb, strict=True))
                    diffs.setdefault(d, len(diffs))
        self.diff_index = diffs
        dm = np.array(list(diffs), dtype=float)
        self.diff_proj = np.exp(-1j * (self.theta @ dm.T)).T  # [D, S]
        self._pos = {k: i for i, k in enumerate(self.indices)}
        self._source_B: dict[Drive, ComplexArray] = {}
        self._last_mag = np.zeros((self.m, self.n))

    # --- packing ------------------------------------------------------------------------------
    def pack(self, x0: FloatArray, A: ComplexArray) -> FloatArray:
        parts = [x0]
        for pos in range(1, self.m):
            parts.append(A[pos, self.free_idx].real)
            parts.append(A[pos, self.free_idx].imag)
        return np.concatenate(parts)

    def unpack(self, u: FloatArray) -> tuple[FloatArray, ComplexArray]:
        x0 = u[: self.n].copy()
        A = np.zeros((self.m, self.n), dtype=complex)
        off = self.n
        for pos in range(1, self.m):
            re = u[off : off + self.nf]
            im = u[off + self.nf : off + 2 * self.nf]
            A[pos, self.free_idx] = re + 1j * im
            off += 2 * self.nf
        return x0, A

    # --- time domain --------------------------------------------------------------------------
    def samples(self, x0: FloatArray, A: ComplexArray) -> FloatArray:
        return np.asarray(x0[None, :] + self.cos[:, 1:] @ A[1:].real - self.sin[:, 1:] @ A[1:].imag)

    def _evaluate(self, xs: FloatArray, jacobian: bool) -> tuple[FloatArray, FloatArray, list]:
        f = np.empty((self.S, self.n))
        q = np.empty((self.S, self.n))
        G = np.empty((self.S, self.n, self.n)) if jacobian else None
        C = np.empty((self.S, self.n, self.n)) if jacobian else None
        for s in range(self.S):
            ev = self.system.eval(xs[s], "ac")
            f[s] = ev.f
            q[s] = ev.q
            if jacobian:
                assert G is not None and C is not None
                G[s] = ev.G
                C[s] = ev.C
        return f, q, [G, C]

    def _source_term(self, drives: Sequence[Drive], scale: float) -> ComplexArray:
        """Excitation B[index, n] in ``Phi = f_k + j w_k q_k + B_k`` (peak phasors)."""
        B = np.zeros((self.m, self.n), dtype=complex)
        for d in drives:
            k: Index = tuple(1 if i == d.tone else 0 for i in range(len(self.spec.tones)))
            phasor = scale * d.amplitude * np.exp(1j * d.phase)
            B[self._pos[k]] += self.system.ac_excitation({d.source: phasor})
        return B

    def residual(
        self, u: FloatArray, drives: Sequence[Drive], scale: float, jacobian: bool = False
    ) -> tuple[ComplexArray, list | None]:
        x0, A = self.unpack(u)
        xs = self.samples(x0, A)
        f, q, mats = self._evaluate(xs, jacobian)
        Phi = np.zeros((self.m, self.n), dtype=complex)
        Pf = (self.proj @ f) / self.S  # two-sided coefficients, [m, n]
        Pq = (self.proj @ q) / self.S
        Phi[0] = Pf[0].real
        Phi[1:] = 2.0 * (Pf[1:] + 1j * self.omega[1:, None] * Pq[1:])
        B = self._source_term(drives, scale)
        Phi += B
        # magnitude of the terms of every equation (convergence scale), from the same evaluation
        mag = np.zeros((self.m, self.n))
        Af, Aq = np.abs(self.proj @ f) / self.S, np.abs(self.proj @ q) / self.S
        mag[0] = Af[0]
        mag[1:] = 2.0 * (Af[1:] + np.abs(self.omega[1:, None]) * Aq[1:]) + np.abs(B[1:])
        mag[0] += np.abs(B[0])
        self._last_mag = mag
        return Phi, (mats if jacobian else None)

    # --- Jacobian -----------------------------------------------------------------------------
    def _rows(self, pos: int, imag: bool) -> slice:
        """Rows (or columns) of harmonic ``pos`` (real or imaginary parts) in the real vector."""
        base = self.n + (pos - 1) * 2 * self.nf + (self.nf if imag else 0)
        return slice(base, base + self.nf)

    def jacobian(self, mats: list) -> FloatArray:
        G, C = mats
        n, m, nf = self.n, self.m, self.nf
        Gc = _fourier(self.diff_proj, G)  # [D, n, n]: Fourier coefficients of G(t)
        Cc = _fourier(self.diff_proj, C)
        fi = self.free_idx
        ff = np.ix_(fi, fi)
        J = np.zeros((n + 2 * (m - 1) * nf, n + 2 * (m - 1) * nf))
        di = self.diff_index
        for kp in range(m):
            k = self.indices[kp]
            jw = 1j * self.omega[kp]
            for lp in range(m):
                l_ = self.indices[lp]
                d_minus = di[tuple(a - b for a, b in zip(k, l_, strict=True))]
                d_plus = di[tuple(a + b for a, b in zip(k, l_, strict=True))]
                if lp == 0:  # DC unknown (real), all n unknowns
                    blk = (2.0 if kp else 1.0) * (Gc[di[k]] + jw * Cc[di[k]])
                    if kp == 0:
                        J[0:n, 0:n] += blk.real
                    else:
                        J[self._rows(kp, False), 0:n] += blk.real[fi, :]
                        J[self._rows(kp, True), 0:n] += blk.imag[fi, :]
                    continue
                to_a = Gc[d_minus] + jw * Cc[d_minus]  # response to A_l
                to_ac = Gc[d_plus] + jw * Cc[d_plus]  # response to conj(A_l)
                fac = 0.5 if kp == 0 else 1.0
                d_re = fac * (to_a + to_ac)  # for A_l = a + j b: d/da
                d_im = fac * 1j * (to_a - to_ac)  # d/db
                if kp == 0:
                    J[0:n, self._rows(lp, False)] += d_re.real[:, fi]
                    J[0:n, self._rows(lp, True)] += d_im.real[:, fi]
                else:
                    J[self._rows(kp, False), self._rows(lp, False)] += d_re.real[ff]
                    J[self._rows(kp, True), self._rows(lp, False)] += d_re.imag[ff]
                    J[self._rows(kp, False), self._rows(lp, True)] += d_im.real[ff]
                    J[self._rows(kp, True), self._rows(lp, True)] += d_im.imag[ff]
        return J

    def _pack_residual(self, Phi: ComplexArray) -> FloatArray:
        parts = [Phi[0].real]
        for pos in range(1, self.m):
            parts.append(Phi[pos, self.free_idx].real)
            parts.append(Phi[pos, self.free_idx].imag)
        return np.concatenate(parts)

    # --- Newton -------------------------------------------------------------------------------
    def term_magnitudes(self, u: FloatArray, drives: Sequence[Drive], scale: float) -> FloatArray:
        """Magnitude of the terms of every equation, ``[harmonic, unknown]`` (convergence scale)."""
        x0, A = self.unpack(u)
        f, q, _ = self._evaluate(self.samples(x0, A), False)
        mag = np.zeros((self.m, self.n))
        Pf = np.abs(self.proj @ f) / self.S
        Pq = np.abs(self.proj @ q) / self.S
        mag[0] = Pf[0]
        mag[1:] = 2.0 * (Pf[1:] + np.abs(self.omega[1:, None]) * Pq[1:])
        mag += np.abs(self._source_term(drives, scale))
        return mag

    def _expand(self, per_harmonic: FloatArray) -> FloatArray:
        """Packed-layout vector from a ``[harmonic, unknown]`` array (real, imaginary rows)."""
        parts = [per_harmonic[0]]
        for pos in range(1, self.m):
            parts += [per_harmonic[pos, self.free_idx]] * 2
        return np.concatenate(parts)

    def _scale(self, u: FloatArray, drives: Sequence[Drive], scale: float) -> FloatArray:
        return self._expand(self.term_magnitudes(u, drives, scale))

    def _rounding_floor(self, u: FloatArray, G: FloatArray, C: FloatArray) -> FloatArray:
        """Unavoidable residual of each equation from rounding of the unknowns: a few ulp of every
        unknown times the conductances (and, scaled by the harmonic's angular frequency, the
        capacitances) it feeds, e.g. a 1000 S internal short gives 1e-13 A, a 1 uF coupling
        capacitor at 1 GHz gives 1e-12 A."""
        x0, A = self.unpack(u)
        xs = self.samples(x0, A)
        ulp = 64.0 * np.spacing(np.abs(xs))  # [S, n]
        fg = np.max(np.einsum("sij,sj->si", np.abs(G), ulp), axis=0)  # [n]
        fc = np.max(np.einsum("sij,sj->si", np.abs(C), ulp), axis=0)
        floor = fg[None, :] + np.abs(self.omega)[:, None] * fc[None, :]
        return self._expand(np.asarray(floor))

    def newton(
        self, u: FloatArray, drives: Sequence[Drive], scale: float
    ) -> tuple[FloatArray, int]:
        """Newton with backtracking line search. After a step that cut the error by more than a
        factor 5 the factorised Jacobian is reused for the next step (chord method: no Jacobian
        assembly, no LU, one residual evaluation); a poorer step triggers a fresh Jacobian."""
        fac: Factorization | None = None
        floor: FloatArray | None = None
        ratio = float("inf")
        for it in range(self.max_iter):
            fresh = fac is None or ratio > 0.2
            Phi, mats = self.residual(u, drives, scale, jacobian=fresh)
            r = self._pack_residual(Phi)
            if fresh:
                assert mats is not None
                floor = self._rounding_floor(u, mats[0], mats[1])
            assert floor is not None
            tol = self.abstol + self.reltol * self._expand(self._last_mag) + floor
            err = float(np.max(np.abs(r) / tol))
            if _DEBUG:
                print(f"hb scale {scale:g} it {it} err {err:.3g}{'' if fresh else ' (chord)'}")
            if err <= 1.0:
                return u, it
            if fresh:
                assert mats is not None
                try:
                    fac = Factorization(self.jacobian(mats))
                except Exception as exc:  # singular
                    raise HbError(f"singular Jacobian: {exc}") from exc
            assert fac is not None
            du = -fac.solve(r)
            # backtracking line search on the scaled residual
            lam = 1.0
            err0 = err
            e_new = err0
            for _ in range(12):
                u_new = u + lam * du
                Phi_n, _ = self.residual(u_new, drives, scale)
                rn = self._pack_residual(Phi_n)
                e_new = float(np.max(np.abs(rn) / tol))
                if e_new < err0 or lam < 1e-3:
                    break
                lam *= 0.5
            ratio = e_new / err0 if lam == 1.0 else float("inf")
            u = u_new
        raise HbError(f"no convergence after {self.max_iter} iterations (scale {scale:g})")

    def solve(
        self,
        drives: Sequence[Drive],
        scales: Sequence[float] = (1.0,),
        guess: HbSolution | None = None,
    ) -> list[HbSolution]:
        """Solutions for ``scales`` times the drive amplitudes (continuation along the list)."""
        drives = tuple(drives)
        if guess is None:
            x0, A = self.x_dc.copy(), self.linear_guess(drives)
            prev = 0.0
        else:
            x0, A = guess.x0.copy(), guess.A.copy()
            # predictor: the response scales with the drive amplitude (exactly so if linear)
            old_amp = max((abs(d.amplitude) for d in guess.drives), default=0.0) * guess.scale
            new_amp = max((abs(d.amplitude) for d in drives), default=0.0)
            if old_amp > 0 and new_amp > 0:
                A = A * (new_amp / old_amp)
            prev = 0.0
        u = self.pack(x0, A)
        out: list[HbSolution] = []
        for target in scales:
            u, its = self._step(u, drives, prev, float(target))
            x0, A = self.unpack(u)
            out.append(HbSolution(self.system, self.spec, self.indices, x0, A, drives, target, its))
            prev = float(target)
        return out

    def linear_guess(self, drives: Sequence[Drive]) -> ComplexArray:
        """Small-signal response at the tone frequencies as the starting point of Newton:
        ``A_k = -(G + j w_k C)^-1 B_k`` for the driven fundamentals (zero elsewhere)."""
        ev = self.system.eval(self.x_dc, "ac")
        B = self._source_term(drives, 1.0)
        A = np.zeros((self.m, self.n), dtype=complex)
        fi = self.free_idx
        for pos in range(1, self.m):
            if not np.any(B[pos]):
                continue
            Y = (ev.G + 1j * self.omega[pos] * ev.C)[np.ix_(fi, fi)]
            try:
                A[pos, fi] = -lin_solve(Y, B[pos, fi])
            except Exception:
                A[pos, fi] = 0.0
        return A

    def _step(
        self, u: FloatArray, drives: tuple[Drive, ...], start: float, target: float, depth: int = 0
    ) -> tuple[FloatArray, int]:
        """Newton at ``target``, bisecting the step from ``start`` if it fails."""
        try:
            return self.newton(u, drives, target)
        except HbError:
            if depth >= 8:
                raise
        mid = 0.5 * (start + target)
        u, _ = self._step(u, drives, start, mid, depth + 1)
        return self._step(u, drives, mid, target, depth + 1)


@dataclass
class HbSweep:
    """Solutions along a drive-scale sweep."""

    scales: FloatArray
    solutions: list[HbSolution] = field(default_factory=list)


def hb_solve(
    system: System,
    x_dc: FloatArray,
    spec: HbSpec,
    drives: Sequence[Drive],
    scales: Sequence[float] = (1.0,),
    **kw: float | bool | int,
) -> list[HbSolution]:
    """Convenience wrapper: build the engine and solve along ``scales``."""
    hb = HarmonicBalance(system, spec, x_dc, **kw)  # type: ignore[arg-type]
    return hb.solve(drives, scales)


def amplitude(sol: HbSolution, name: str, k: Index) -> float:
    """Peak amplitude of ``name`` at index ``k``."""
    return float(abs(sol.phasor(name, k)))


__all__ = [
    "Drive",
    "HarmonicBalance",
    "HbError",
    "HbSolution",
    "HbSpec",
    "HbSweep",
    "Mapping",
    "amplitude",
    "hb_solve",
]
