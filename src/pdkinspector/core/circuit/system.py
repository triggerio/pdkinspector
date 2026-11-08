# SPDX-License-Identifier: GPL-3.0-or-later
"""Compiled MNA system in charge form: f(x) + d/dt q(x) = 0.

Unknowns: circuit node voltages, branch currents (V, L, VCVS), ``dV/dt`` of behavioural
capacitors, then the internal unknowns of each OSDI instance (after node collapsing). The residual
f is "current leaving the node" for KCL rows and the branch equation for branch rows; G = df/dx
and C = dq/dx.

Independent sources enter f through ``source_scale`` (source stepping); ``gshunt`` adds a
conductance from every voltage unknown to ground (gmin stepping).
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import numpy.typing as npt

from ..osdi import abi
from ..osdi.instance import OsdiInstance, SimParams
from .circuit import (
    GROUND,
    VCCS,
    VCVS,
    BehavioralBranch,
    Capacitor,
    Circuit,
    Inductor,
    ISource,
    OsdiElement,
    Resistor,
    VSource,
)

FloatArray = npt.NDArray[np.float64]
ComplexArray = npt.NDArray[np.complex128]

KELVIN = 273.15


@dataclass
class Evaluation:
    f: FloatArray
    q: FloatArray
    G: FloatArray
    C: FloatArray
    limited: bool = False


@dataclass
class _OsdiSlot:
    element: OsdiElement
    inst: OsdiInstance
    gidx: npt.NDArray[np.int64]  # local unknown -> global index (n = ground slot)
    pair: npt.NDArray[np.int64]  # flattened (n+1)x(n+1) index for every local (i, j)


@dataclass
class _BehaviorSlot:
    element: BehavioralBranch
    p: int
    m: int
    ctrl: npt.NDArray[np.int64]  # global indices of the expression's control nodes
    aux: int  # the dV/dt unknown of a ``c`` element, -1 otherwise
    value: float = 0.0  # expression value at the last evaluation (noise of a behavioural r)


#: conductance of a terminal short made by a model (``V(t) <+ 0`` on a terminal): 1 mOhm
TERMINAL_SHORT_G = 1.0e3


class System:
    def __init__(self, circuit: Circuit) -> None:
        self.circuit = circuit
        self.temperature = KELVIN + circuit.temperature
        self.sim = circuit.sim()
        names: list[str] = []
        kinds: list[str] = []
        self.node_index: dict[str, int] = {}
        for nd in circuit.node_names():
            self.node_index[nd] = len(names)
            names.append(nd)
            kinds.append("V")
        # branch currents
        self.branch_index: dict[str, int] = {}
        for el in circuit.elements.values():
            if isinstance(el, (VSource, Inductor, VCVS)):
                self.branch_index[el.name.lower()] = len(names)
                names.append(f"i({el.name})")
                kinds.append("A")
        aux_index: dict[str, int] = {}
        for el in circuit.elements.values():
            if isinstance(el, BehavioralBranch) and el.quantity == "c":
                aux_index[el.name.lower()] = len(names)
                names.append(f"{el.name}:ddt")
                kinds.append("?")
        # OSDI instances and their internal unknowns
        self.osdi: list[_OsdiSlot] = []
        self._shorts: list[tuple[str, str]] = []  # terminal pairs the model shorts
        pending: list[tuple[OsdiElement, OsdiInstance, list[int]]] = []
        for el in circuit.elements.values():
            if not isinstance(el, OsdiElement):
                continue
            assert el.model is not None
            inst = el.model.new_instance(
                el.params,
                temperature=self.temperature,
                connected_terminals=len(el.nodes),
                sim=self.sim,
            )
            loc: list[int] = []
            for i, nm in enumerate(inst.unknown_names):
                if i < inst.num_connected:
                    loc.append(-1)  # resolved below (circuit node)
                    continue
                loc.append(len(names))
                names.append(f"{el.name}:{nm}")
                if inst.unknown_is_flow[i]:
                    kinds.append("A")
                else:
                    units = el.model.device.node_units(nm)
                    kinds.append({"V": "V", "K": "K"}.get(units, "?"))
            for a, b in inst.terminal_shorts:
                # the model shorts two terminals (or one to ground, HICUM's tnode without
                # self-heating): a 1 mOhm conductance, which unlike an ideal branch does not
                # conflict with a source the bench puts on the same terminal
                self._shorts.append((el.nodes[a], GROUND if b < 0 else el.nodes[b]))
            pending.append((el, inst, loc))
        self.n = len(names)
        self.unknown_names = names
        self.unknown_kind = np.array(kinds)
        n = self.n
        for el, inst, loc in pending:
            for i in range(inst.num_connected):
                loc[i] = self._idx(el.nodes[i])
            gidx = np.array(loc, dtype=np.int64)
            pair = (gidx[:, None] * (n + 1) + gidx[None, :]).ravel()
            self.osdi.append(_OsdiSlot(el, inst, gidx, pair))
        self.behavioral = [
            _BehaviorSlot(
                el,
                self._idx(el.nodes[0]),
                self._idx(el.nodes[1]),
                np.array([self._idx(nd) for nd in el.nodes[2:]], dtype=np.int64),
                aux_index.get(el.name.lower(), -1),
            )
            for el in circuit.elements.values()
            if isinstance(el, BehavioralBranch)
        ]
        self._build_linear()

    # --- indices ------------------------------------------------------------------------------
    def _idx(self, node: str) -> int:
        return self.n if node == GROUND else self.node_index[node]

    def index(self, name: str) -> int:
        """Global index of a node voltage, ``i(<element>)`` or ``<osdi element>:<node>``."""
        if name in self.node_index:
            return self.node_index[name]
        if name.lower().startswith("i(") and name.endswith(")"):
            return self.branch_index[name[2:-1].lower()]
        return self.unknown_names.index(name)

    def branch(self, element: str) -> int:
        return self.branch_index[element.lower()]

    # --- linear part --------------------------------------------------------------------------
    def _build_linear(self) -> None:
        n = self.n
        N = n + 1
        G = np.zeros((N, N))
        C = np.zeros((N, N))
        self._b_dc = np.zeros(N)
        self._src_rows: dict[str, list[tuple[int, float]]] = {}
        dT = self.circuit.temperature - self.circuit.tnom
        for el in self.circuit.elements.values():
            idx = [self._idx(nd) for nd in el.nodes]
            if isinstance(el, Resistor):
                r = el.r * (1.0 + el.tc1 * dT + el.tc2 * dT * dT)
                _stamp2(G, idx[0], idx[1], 1.0 / r)
            elif isinstance(el, Capacitor):
                _stamp2(C, idx[0], idx[1], el.c)
            elif isinstance(el, Inductor):
                b = self.branch(el.name)
                p, m = idx
                G[p, b] += 1.0
                G[m, b] -= 1.0
                G[b, p] += 1.0
                G[b, m] -= 1.0
                C[b, b] -= el.l
            elif isinstance(el, VSource):
                b = self.branch(el.name)
                p, m = idx
                G[p, b] += 1.0
                G[m, b] -= 1.0
                G[b, p] += 1.0
                G[b, m] -= 1.0
                self._src_rows[el.name.lower()] = [(b, -1.0)]
            elif isinstance(el, ISource):
                p, m = idx
                self._src_rows[el.name.lower()] = [(p, 1.0), (m, -1.0)]
            elif isinstance(el, VCVS):
                b = self.branch(el.name)
                p, m, cp, cm = idx
                G[p, b] += 1.0
                G[m, b] -= 1.0
                G[b, p] += 1.0
                G[b, m] -= 1.0
                G[b, cp] -= el.gain
                G[b, cm] += el.gain
            elif isinstance(el, VCCS):
                p, m, cp, cm = idx
                G[p, cp] += el.gm
                G[p, cm] -= el.gm
                G[m, cp] -= el.gm
                G[m, cm] += el.gm
        for plus, minus in self._shorts:
            _stamp2(G, self._idx(plus), self._idx(minus), TERMINAL_SHORT_G)
        self.G_lin = G
        self.C_lin = C
        self._update_sources()
        self._voltage_rows = np.nonzero(self.unknown_kind == "V")[0]

    def _update_sources(self) -> None:
        b = np.zeros(self.n + 1)
        for name, rows in self._src_rows.items():
            el = self.circuit[name]
            assert isinstance(el, (VSource, ISource))
            for r, s in rows:
                b[r] += s * el.dc
        self._b_dc = b

    def set_dc(self, source: str, value: float) -> None:
        """Change the DC value of an independent source (for sweeps)."""
        el = self.circuit[source]
        if not isinstance(el, (VSource, ISource)):
            raise TypeError(f"{source} is not an independent source")
        el.dc = float(value)
        self._update_sources()

    def ac_excitation(self, sources: Mapping[str, complex] | None = None) -> ComplexArray:
        """Excitation vector B of the AC system (G + jωC) X + B = 0.

        ``sources`` maps source names to AC phasors; default: the ``ac`` values of all sources.
        """
        B = np.zeros(self.n + 1, dtype=complex)
        if sources is None:
            sources = {
                k: el.ac
                for k, el in self.circuit.elements.items()
                if isinstance(el, (VSource, ISource)) and el.ac != 0
            }
        for name, val in sources.items():
            for r, s in self._src_rows[name.lower()]:
                B[r] += s * val
        return B[: self.n]

    # --- evaluation ---------------------------------------------------------------------------
    def eval(
        self,
        x: FloatArray,
        mode: str = "dc",
        source_scale: float = 1.0,
        gshunt: float = 0.0,
        limiting: bool = False,
        init_lim: bool = False,
        with_q: bool = True,
    ) -> Evaluation:
        """Residuals and Jacobians at ``x``.

        ``mode``: ``"dc"`` (operating point, integrators pinned, no reactive Jacobian requested
        from the models), ``"ac"`` or ``"noise"`` (small-signal evaluation at a solution).
        """
        n = self.n
        N = n + 1
        xe = np.zeros(N)
        xe[:n] = x
        f = self.G_lin @ xe + source_scale * self._b_dc
        q = self.C_lin @ xe
        G = self.G_lin.copy().ravel()
        C = self.C_lin.copy().ravel()
        limited = False
        for slot in self.osdi:
            inst = slot.inst
            if mode == "dc":
                flags = inst.DC_FLAGS
            elif mode == "ac":
                flags = inst.AC_FLAGS
            else:
                flags = inst.NOISE_FLAGS
            if limiting:
                flags |= abi.ENABLE_LIM | abi.CALC_RESIST_LIM_RHS | abi.CALC_REACT_LIM_RHS
                if init_lim:
                    flags |= abi.INIT_LIM
                inst.sim["iniLim"] = 1.0 if init_lim else 0.0
            ret = inst.eval(xe[slot.gidx], flags)
            fl = inst.residual_resist()
            ql = inst.residual_react() if with_q else None
            if limiting and ret & abi.EVAL_RET_FLAG_LIM:
                limited = True
                # OSDI limit RHS = -J (v_lim - v): the residual of the *unlimited* iterate that
                # makes the Newton step land on the linearisation around the limited point.
                # Sign verified empirically: the opposite sign diverges for the BJT at vb >= 1.2 V.
                fl = fl + inst.limit_rhs_resist()
                if ql is not None:
                    ql = ql + inst.limit_rhs_react()
            np.add.at(f, slot.gidx, fl)
            if ql is not None:
                np.add.at(q, slot.gidx, ql)
            np.add.at(G, slot.pair, inst.jacobian_resist().ravel())
            if mode != "dc":
                np.add.at(C, slot.pair, inst.jacobian_react().ravel())
        for b in self.behavioral:
            self._eval_behavioral(b, xe, f, q, G.reshape(N, N), C.reshape(N, N), mode, with_q)
        Gm = G.reshape(N, N)[:n, :n]
        Cm = C.reshape(N, N)[:n, :n]
        fv = f[:n]
        if gshunt:
            vr = self._voltage_rows
            fv[vr] += gshunt * x[vr]
            Gm[vr, vr] += gshunt
        return Evaluation(fv, q[:n], Gm, Cm, limited)

    @staticmethod
    def _eval_behavioral(
        b: _BehaviorSlot,
        xe: FloatArray,
        f: FloatArray,
        q: FloatArray,
        G: FloatArray,
        C: FloatArray,
        mode: str,
        with_q: bool,
    ) -> None:
        el = b.element
        assert el.expr is not None
        s = el.scale
        val, grad = el.expr.evaluate(xe[b.ctrl])
        b.value = val
        p, m, ctrl = b.p, b.m, b.ctrl
        reactive = mode != "dc"
        if el.quantity == "r":  # I = s V / r(v)
            v = xe[p] - xe[m]
            i = s * v / val
            gi = s / val
            f[p] += i
            f[m] -= i
            G[p, p] += gi
            G[m, m] += gi
            G[p, m] -= gi
            G[m, p] -= gi
            gc = (-s * v / (val * val)) * grad
            np.add.at(G[p], ctrl, gc)
            np.add.at(G[m], ctrl, -gc)
        elif el.quantity == "q":  # I = d/dt s q(v)
            if with_q:
                q[p] += s * val
                q[m] -= s * val
            if reactive:
                np.add.at(C[p], ctrl, s * grad)
                np.add.at(C[m], ctrl, -s * grad)
        else:  # I = s c(v) y with y = dV/dt (extra unknown: y - d/dt V = 0)
            a = b.aux
            y = xe[a]
            i = s * val * y
            f[p] += i
            f[m] -= i
            G[p, a] += s * val
            G[m, a] -= s * val
            gc = (s * y) * grad
            np.add.at(G[p], ctrl, gc)
            np.add.at(G[m], ctrl, -gc)
            f[a] += y
            G[a, a] += 1.0
            if with_q:
                q[a] -= xe[p] - xe[m]
            if reactive:
                C[a, p] -= 1.0
                C[a, m] += 1.0

    def accept_states(self) -> None:
        for slot in self.osdi:
            slot.inst.accept_state()

    def opvars(self, x: FloatArray) -> dict[str, dict[str, Any]]:
        """Operating-point variables of every OSDI instance at solution ``x``."""
        xe = np.zeros(self.n + 1)
        xe[: self.n] = x
        out: dict[str, dict[str, Any]] = {}
        for slot in self.osdi:
            slot.inst.eval(xe[slot.gidx], slot.inst.DC_FLAGS)
            out[slot.element.name] = slot.inst.opvars()
        return out

    def osdi_slot(self, name: str) -> _OsdiSlot:
        for s in self.osdi:
            if s.element.name.lower() == name.lower():
                return s
        raise KeyError(name)

    @property
    def sim_params(self) -> SimParams:
        return self.sim


def _stamp2(M: FloatArray, p: int, m: int, val: float) -> None:
    M[p, p] += val
    M[m, m] += val
    M[p, m] -= val
    M[m, p] -= val
