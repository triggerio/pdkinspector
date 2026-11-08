# SPDX-License-Identifier: GPL-3.0-or-later
"""OSDI model and instance objects: parameter access, setup, evaluation and loading.

Each instance works in a *local* unknown space: connected terminals first (in terminal order),
then the remaining internal unknowns after node collapsing. One extra slot at the end stands for
ground; values written there are discarded. The circuit engine maps local unknowns to global ones.

Sign conventions are those of OSDI: the resistive residual f and the reactive residual q are the
currents / charges *leaving* each node through the device, the Jacobians are df/dx and dq/dx.
"""

from __future__ import annotations

import ctypes as C
import itertools
from collections.abc import Mapping

import numpy as np
import numpy.typing as npt

from . import abi
from .library import OsdiDevice, OsdiError, OsdiLibrary, ParamInfo, ParamKind, ParamType

FloatArray = npt.NDArray[np.float64]
ParamValue = float | int | str

_handle_counter = itertools.count(1)

# Default simulator parameters ($simparam). tnom is in degrees Celsius as in VACASK and the
# Verilog-A defaults ($simparam("tnom", 27)).
DEFAULT_SIM_PARAMS: dict[str, float] = {
    "gmin": 1e-12,
    "gdev": 0.0,
    "tnom": 27.0,
    "scale": 1.0,
    "shrink": 0.0,
    "reltol": 1e-3,
    "vntol": 1e-6,
    "abstol": 1e-12,
    "epsmin": 1e-28,
    "iteration": 1.0,
    "iniLim": -1.0,
}


class SimParams:
    """``OsdiSimParas``: NULL-terminated name/value arrays. Values can be changed in place."""

    def __init__(self, values: Mapping[str, float] | None = None) -> None:
        vals = dict(DEFAULT_SIM_PARAMS)
        if values:
            vals.update(values)
        self._names = list(vals)
        self._name_bytes = [n.encode() for n in self._names]
        n = len(self._names)
        self._c_names = (C.c_char_p * (n + 1))(*self._name_bytes, None)
        self._c_vals = (C.c_double * (n + 1))(*[float(vals[k]) for k in self._names], 0.0)
        self._c_str_names = (C.c_char_p * 1)(None)
        self._c_str_vals = (C.c_char_p * 1)(None)
        self.struct = abi.OsdiSimParas(
            C.cast(self._c_names, C.POINTER(C.c_char_p)),
            C.cast(self._c_vals, C.POINTER(C.c_double)),
            C.cast(self._c_str_names, C.POINTER(C.c_char_p)),
            C.cast(self._c_str_vals, C.POINTER(C.c_char_p)),
        )
        self._index = {k: i for i, k in enumerate(self._names)}

    def __getitem__(self, name: str) -> float:
        return float(self._c_vals[self._index[name]])

    def __setitem__(self, name: str, value: float) -> None:
        self._c_vals[self._index[name]] = float(value)

    def as_dict(self) -> dict[str, float]:
        return {k: self[k] for k in self._names}


def _write_value(ptr: int, info: ParamInfo, value: ParamValue, keep: list[object]) -> None:
    if not ptr:
        raise OsdiError(f"access() returned NULL for parameter {info.name!r}")
    if info.length:
        raise OsdiError(f"array parameter {info.name!r} is not supported")
    if info.type is ParamType.REAL:
        C.c_double.from_address(ptr).value = float(value)
    elif info.type is ParamType.INT:
        if isinstance(value, float) and not value.is_integer():
            raise OsdiError(f"integer parameter {info.name!r} got non-integer value {value!r}")
        C.c_int32.from_address(ptr).value = int(value)
    else:
        b = C.create_string_buffer(str(value).encode())
        keep.append(b)
        C.c_void_p.from_address(ptr).value = C.addressof(b)


def _read_value(ptr: int, info: ParamInfo) -> ParamValue:
    if not ptr:
        raise OsdiError(f"access() returned NULL for {info.name!r}")
    if info.type is ParamType.REAL:
        return float(C.c_double.from_address(ptr).value)
    if info.type is ParamType.INT:
        return int(C.c_int32.from_address(ptr).value)
    p = C.c_char_p.from_address(ptr).value
    return p.decode() if p else ""


def _check_init(dev: OsdiDevice, info: abi.OsdiInitInfo, what: str) -> None:
    if info.flags & abi.EVAL_RET_FLAG_FATAL or info.num_errors:
        msgs = []
        for i in range(info.num_errors):
            e = info.errors[i]
            if e.code == abi.INIT_ERR_OUT_OF_BOUNDS:
                pid = e.payload.parameter_id
                pname = dev.params[pid].name if pid < len(dev.params) else str(pid)
                msgs.append(f"parameter {pname!r} out of bounds")
            else:
                msgs.append(f"error code {e.code}")
        raise OsdiError(f"{dev.name}: {what} failed: " + "; ".join(msgs or ["fatal"]))


class OsdiModel:
    """Model memory of one device: model parameters and model-level instance defaults."""

    def __init__(self, device: OsdiDevice, params: Mapping[str, ParamValue] | None = None):
        self.device = device
        self.handle = next(_handle_counter)
        self._mem = (C.c_char * max(device.model_size, 1))()
        self.ptr = C.addressof(self._mem)
        self._keep: list[object] = []
        self.params: dict[str, ParamValue] = {}  # values set so far (canonical names)
        self._dirty = True
        for k, v in (params or {}).items():
            self.set_param(k, v)

    @property
    def library(self) -> OsdiLibrary:
        return self.device.library

    def set_param(self, name: str, value: ParamValue) -> None:
        info = self.device.param(name)
        ptr = self.device.desc.access(None, self.ptr, info.id, abi.ACCESS_FLAG_SET)
        _write_value(ptr or 0, info, value, self._keep)
        self.params[info.name] = value
        self._dirty = True

    def set_params(self, params: Mapping[str, ParamValue]) -> None:
        for k, v in params.items():
            self.set_param(k, v)

    def get_param(self, name: str) -> ParamValue:
        info = self.device.param(name)
        ptr = self.device.desc.access(None, self.ptr, info.id, abi.ACCESS_FLAG_READ)
        return _read_value(ptr or 0, info)

    def is_given(self, name: str) -> bool:
        info = self.device.param(name)
        return bool(self.device.desc.given_flag_model(self.ptr, info.id))

    def setup(self, sim: SimParams | None = None) -> None:
        sim = sim or SimParams()
        info = abi.OsdiInitInfo()
        self.device.desc.setup_model(self.handle, self.ptr, C.byref(sim.struct), C.byref(info))
        _check_init(self.device, info, "setup_model")
        self._dirty = False

    def new_instance(
        self,
        params: Mapping[str, ParamValue] | None = None,
        temperature: float = 300.15,
        connected_terminals: int | None = None,
        sim: SimParams | None = None,
    ) -> OsdiInstance:
        inst = OsdiInstance(self, params)
        inst.setup(temperature, connected_terminals, sim)
        return inst


class OsdiInstance:
    """One device instance in its local unknown space (see module docstring)."""

    def __init__(self, model: OsdiModel, params: Mapping[str, ParamValue] | None = None):
        self.model = model
        self.device = model.device
        self.handle = next(_handle_counter)
        dev = self.device
        self._mem = (C.c_char * max(dev.instance_size, 1))()
        self.ptr = C.addressof(self._mem)
        self._keep: list[object] = []
        self.temperature = 300.15
        self.sim = SimParams()
        self.n = 0  # local unknowns (without ground slot)
        self.node_map = np.zeros(0, dtype=np.int64)  # device node -> local unknown, -1 = ground
        self.unknown_names: list[str] = []
        self.terminal_shorts: list[tuple[int, int]] = []
        self.num_connected = dev.num_terminals
        for k, v in (params or {}).items():
            self.set_param(k, v)
        d = dev.desc
        # cache function pointers (attribute access on ctypes structs is slow)
        self._eval = d.eval
        self._load_res_resist = d.load_residual_resist
        self._load_res_react = d.load_residual_react
        self._load_lim_resist = d.load_limit_rhs_resist
        self._load_lim_react = d.load_limit_rhs_react
        self._load_jac_resist = d.load_jacobian_resist
        self._load_jac_react = d.load_jacobian_react
        self._load_noise = d.load_noise
        self._is_setup = False

    # --- parameters ---------------------------------------------------------------------------
    def set_param(self, name: str, value: ParamValue) -> None:
        info = self.device.param(name)
        if info.kind is not ParamKind.INSTANCE:
            raise OsdiError(f"{self.device.name}: {name!r} is a model parameter")
        ptr = self.device.desc.access(
            self.ptr, self.model.ptr, info.id, abi.ACCESS_FLAG_SET | abi.ACCESS_FLAG_INSTANCE
        )
        _write_value(ptr or 0, info, value, self._keep)
        self._is_setup = False

    def get_param(self, name: str) -> ParamValue:
        info = self.device.param(name)
        flags = abi.ACCESS_FLAG_READ
        if info.kind is ParamKind.INSTANCE:
            flags |= abi.ACCESS_FLAG_INSTANCE
        ptr = self.device.desc.access(self.ptr, self.model.ptr, info.id, flags)
        return _read_value(ptr or 0, info)

    def opvar(self, name: str) -> ParamValue:
        """Operating-point variable (valid after an eval with ``CALC_OP``)."""
        info = self.device.opvar(name)
        ptr = self.device.desc.access(
            self.ptr, self.model.ptr, info.id, abi.ACCESS_FLAG_READ | abi.ACCESS_FLAG_INSTANCE
        )
        return _read_value(ptr or 0, info)

    def opvars(self) -> dict[str, ParamValue]:
        out: dict[str, ParamValue] = {}
        for info in self.device.opvars:
            if info.length:
                continue
            ptr = self.device.desc.access(
                self.ptr, self.model.ptr, info.id, abi.ACCESS_FLAG_READ | abi.ACCESS_FLAG_INSTANCE
            )
            out[info.name] = _read_value(ptr or 0, info)
        return out

    # --- setup --------------------------------------------------------------------------------
    def setup(
        self,
        temperature: float = 300.15,
        connected_terminals: int | None = None,
        sim: SimParams | None = None,
    ) -> None:
        """Run ``setup_instance`` and build the local unknown space.

        ``temperature`` is in kelvin. ``connected_terminals`` (default: all) lets trailing
        optional terminals stay unconnected; they then behave like internal nodes.
        """
        dev = self.device
        d = dev.desc
        if sim is not None:
            self.sim = sim
        if self.model._dirty:
            self.model.setup(self.sim)
        nc = dev.num_terminals if connected_terminals is None else int(connected_terminals)
        if not 0 <= nc <= dev.num_terminals:
            raise OsdiError(f"{dev.name}: invalid number of connected terminals {nc}")
        self.num_connected = nc
        self.temperature = float(temperature)
        if dev.collapsible:
            # setup_instance() only writes True entries; clear the pattern before every setup
            C.memset(self.ptr + d.collapsed_offset, 0, len(dev.collapsible))
        info = abi.OsdiInitInfo()
        d.setup_instance(
            self.handle,
            self.ptr,
            self.model.ptr,
            self.temperature,
            nc,
            C.byref(self.sim.struct),
            C.byref(info),
        )
        _check_init(dev, info, "setup_instance")
        self._build_node_map()
        self._bind_pointers()
        self._is_setup = True

    def _build_node_map(self) -> None:
        dev = self.device
        d = dev.desc
        nn = dev.num_nodes
        GND = nn  # union-find element for ground
        parent = list(range(nn + 1))

        def find(a: int) -> int:
            while parent[a] != a:
                parent[a] = parent[parent[a]]
                a = parent[a]
            return a

        def rank(a: int) -> tuple[int, int]:
            # preferred representative: ground, then connected terminals, then lowest index
            if a == GND:
                return (0, 0)
            if a < self.num_connected:
                return (1, a)
            return (2, a)

        collapsed = (C.c_bool * max(len(dev.collapsible), 1)).from_address(
            self.ptr + d.collapsed_offset
        )
        # Two connected terminals collapsed together, or a terminal collapsed to ground (e.g.
        # HICUM's ``V(tnode) <+ 0`` without self-heating), would merge external nets: such a pair
        # is not merged but reported in ``terminal_shorts``; the circuit adds a 1 mOhm short.
        shorts: list[tuple[int, int]] = []
        for k, (n1, n2) in enumerate(dev.collapsible):
            if not collapsed[k]:
                continue
            a = find(n1)
            b = find(GND if n2 == abi.UINT32_MAX else n2)
            if a == b:
                continue
            if rank(a)[0] <= 1 and rank(b)[0] <= 1:  # both sets hold a terminal or ground
                pair = (min(a, b), max(a, b))
                if pair not in shorts:
                    shorts.append(pair)
                continue
            if rank(a) < rank(b):
                parent[b] = a
            else:
                parent[a] = b

        roots = [find(i) for i in range(nn)]
        term_roots = [roots[i] for i in range(self.num_connected)]
        if GND in term_roots or len(set(term_roots)) != len(term_roots):  # pragma: no cover
            raise OsdiError(f"{dev.name}: terminals collapsed together (zero-ohm terminal short)")
        #: (terminal, terminal or -1 for ground) pairs that the model shorts with V(..) <+ 0
        self.terminal_shorts = [(a, -1 if b == GND else b) for a, b in shorts]
        local: dict[int, int] = {}
        names: list[str] = []
        for i in range(self.num_connected):
            local[roots[i]] = i
            names.append(dev.nodes[i].name)
        for i in range(nn):
            r = roots[i]
            if r == GND or r in local:
                continue
            local[r] = len(names)
            names.append(dev.nodes[r].name)
        self.n = len(names)
        self.unknown_names = names
        self.node_map = np.array(
            [-1 if roots[i] == GND else local[roots[i]] for i in range(nn)], dtype=np.int64
        )
        self.unknown_is_flow = [False] * self.n
        for i in range(nn):
            if self.node_map[i] >= 0 and dev.nodes[i].is_flow:
                self.unknown_is_flow[self.node_map[i]] = True

    def _bind_pointers(self) -> None:
        dev = self.device
        d = dev.desc
        n = self.n
        gslot = n  # ground slot
        # node mapping written into the instance
        mapping = (C.c_uint32 * max(dev.num_nodes, 1)).from_address(
            self.ptr + d.node_mapping_offset
        )
        for i in range(dev.num_nodes):
            m = int(self.node_map[i])
            mapping[i] = gslot if m < 0 else m
        # buffers
        self.x = np.zeros(n + 1)
        self._f = np.zeros(n + 1)
        self._q = np.zeros(n + 1)
        self._flim = np.zeros(n + 1)
        self._qlim = np.zeros(n + 1)
        nj = len(dev.jacobian)
        self._g = np.zeros(max(nj, 1))
        self._c = np.zeros(max(nj, 1))
        self._noise = np.zeros(max(len(dev.noise_sources), 1))
        # Jacobian pointers: one private double per entry; scattered to the local matrix later.
        jptr = (C.c_void_p * max(nj, 1)).from_address(self.ptr + d.jacobian_ptr_resist_offset)
        gbase = self._g.ctypes.data
        cbase = self._c.ctypes.data
        for k, e in enumerate(dev.jacobian):
            jptr[k] = gbase + 8 * k
            if e.react_ptr_off != abi.UINT32_MAX:
                C.c_void_p.from_address(self.ptr + e.react_ptr_off).value = cbase + 8 * k
        rows = np.array([self.node_map[e.row] for e in dev.jacobian], dtype=np.int64)
        cols = np.array([self.node_map[e.col] for e in dev.jacobian], dtype=np.int64)
        keep = (rows >= 0) & (cols >= 0)
        self._jk = np.nonzero(keep)[0]
        self._jflat = rows[keep] * n + cols[keep]
        # states
        ns = int(d.num_states)
        self._prev_state = np.zeros(max(ns, 1))
        self._next_state = np.zeros(max(ns, 1))
        if ns:
            sidx = (C.c_uint32 * ns).from_address(self.ptr + d.state_idx_off)
            for i in range(ns):
                sidx[i] = i
        # sim info
        self._info = abi.OsdiSimInfo()
        self._info.paras = self.sim.struct
        self._info.abstime = 0.0
        self._info.prev_solve = self.x.ctypes.data_as(C.POINTER(C.c_double))
        self._info.prev_state = self._prev_state.ctypes.data_as(C.POINTER(C.c_double))
        self._info.next_state = self._next_state.ctypes.data_as(C.POINTER(C.c_double))
        self._info_ref = C.byref(self._info)
        self._fp = self._f.ctypes.data_as(C.POINTER(C.c_double))
        self._qp = self._q.ctypes.data_as(C.POINTER(C.c_double))
        self._flimp = self._flim.ctypes.data_as(C.POINTER(C.c_double))
        self._qlimp = self._qlim.ctypes.data_as(C.POINTER(C.c_double))
        self._noisep = self._noise.ctypes.data_as(C.POINTER(C.c_double))
        # noise source endpoints in local space (-1 = ground)
        self.noise_nodes = np.array(
            [
                (
                    int(self.node_map[s.node_1]),
                    -1 if s.node_2 == abi.UINT32_MAX else int(self.node_map[s.node_2]),
                )
                for s in dev.noise_sources
            ],
            dtype=np.int64,
        ).reshape(-1, 2)

    # --- evaluation ---------------------------------------------------------------------------
    # OpenVAF-compiled models decide "DC or not" from CALC_REACT_JACOBIAN: without it (or with
    # ANALYSIS_IC) integrators idt() are disabled and their outputs are pinned to the initial
    # condition. A DC operating point must therefore be solved WITHOUT CALC_REACT_JACOBIAN, and
    # small-signal quantities come from a separate evaluation at the solution (as in VACASK).
    DC_FLAGS = (
        abi.CALC_RESIST_RESIDUAL
        | abi.CALC_REACT_RESIDUAL
        | abi.CALC_RESIST_JACOBIAN
        | abi.CALC_OP
        | abi.ANALYSIS_DC
        | abi.ANALYSIS_STATIC
    )
    AC_FLAGS = (
        abi.CALC_RESIST_RESIDUAL
        | abi.CALC_REACT_RESIDUAL
        | abi.CALC_RESIST_JACOBIAN
        | abi.CALC_REACT_JACOBIAN
        | abi.CALC_OP
        | abi.ANALYSIS_AC
        | abi.ANALYSIS_STATIC
    )
    NOISE_FLAGS = AC_FLAGS | abi.CALC_NOISE | abi.ANALYSIS_NOISE

    def eval(self, x: npt.ArrayLike, flags: int | None = None) -> int:
        """Evaluate at local unknown vector ``x`` (length ``n``). Returns the OSDI return flags."""
        if not self._is_setup:
            raise OsdiError(f"{self.device.name}: instance not set up")
        self.x[: self.n] = x
        self.x[self.n] = 0.0
        self._info.flags = self.DC_FLAGS if flags is None else flags
        ret = int(self._eval(self.handle, self.ptr, self.model.ptr, self._info_ref))
        if ret & (abi.EVAL_RET_FLAG_FATAL | abi.EVAL_RET_FLAG_FINISH | abi.EVAL_RET_FLAG_STOP):
            msgs = OsdiLibrary.messages.get(self.handle, [])
            last = msgs[-1].message if msgs else ""
            raise OsdiError(f"{self.device.name}: eval returned flags {ret:#x} {last}".rstrip())
        return ret

    def accept_state(self) -> None:
        """Copy next_state to prev_state (after a converged Newton iteration)."""
        self._prev_state[:] = self._next_state

    def residual_resist(self) -> FloatArray:
        self._f[:] = 0.0
        self._load_res_resist(self.ptr, self.model.ptr, self._fp)
        return self._f[: self.n].copy()

    def residual_react(self) -> FloatArray:
        self._q[:] = 0.0
        self._load_res_react(self.ptr, self.model.ptr, self._qp)
        return self._q[: self.n].copy()

    def limit_rhs_resist(self) -> FloatArray:
        self._flim[:] = 0.0
        self._load_lim_resist(self.ptr, self.model.ptr, self._flimp)
        return self._flim[: self.n].copy()

    def limit_rhs_react(self) -> FloatArray:
        self._qlim[:] = 0.0
        self._load_lim_react(self.ptr, self.model.ptr, self._qlimp)
        return self._qlim[: self.n].copy()

    def jacobian_resist(self) -> FloatArray:
        self._g[:] = 0.0
        self._load_jac_resist(self.ptr, self.model.ptr)
        out = np.zeros(self.n * self.n)
        np.add.at(out, self._jflat, self._g[self._jk])
        return out.reshape(self.n, self.n)

    def jacobian_react(self) -> FloatArray:
        self._c[:] = 0.0
        self._load_jac_react(self.ptr, self.model.ptr, 1.0)
        out = np.zeros(self.n * self.n)
        np.add.at(out, self._jflat, self._c[self._jk])
        return out.reshape(self.n, self.n)

    def noise_psd(self, freq: float) -> FloatArray:
        """One-sided PSD of each noise source at ``freq`` (after an eval with ``CALC_NOISE``)."""
        self._noise[:] = 0.0
        self._load_noise(self.ptr, self.model.ptr, float(freq), self._noisep)
        return self._noise[: len(self.device.noise_sources)].copy()

    @property
    def messages(self) -> list[str]:
        return [r.message for r in OsdiLibrary.messages.get(self.handle, [])]
