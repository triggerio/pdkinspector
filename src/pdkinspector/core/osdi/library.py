# SPDX-License-Identifier: GPL-3.0-or-later
"""Load OSDI libraries and expose their device descriptors as Python objects.

Reference implementations of the simulator side of OSDI: ngspice ``src/spicelib/devices/osdi``
and VACASK ``lib/osdi``.
"""

from __future__ import annotations

import ctypes as C
import hashlib
import logging
import threading
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

from . import abi

if TYPE_CHECKING:
    from .instance import OsdiModel

log = logging.getLogger(__name__)


#: thermal nodes declared with the electrical discipline (module name -> node names, lower case);
#: Newton's voltage-step limit must not apply to them (a step of 100 K is not a 100 V step)
ELECTRICAL_THERMAL_NODES: dict[str, frozenset[str]] = {
    "hicuml2va": frozenset({"tnode"}),
    "hicuml0va": frozenset({"tnode"}),
}


class OsdiError(RuntimeError):
    """Raised for unusable libraries, unknown parameters and model errors."""


class ParamKind(Enum):
    MODEL = "model"
    INSTANCE = "instance"
    OPVAR = "opvar"


class ParamType(Enum):
    REAL = "real"
    INT = "int"
    STR = "str"


@dataclass(frozen=True)
class ParamInfo:
    """One entry of the descriptor's parameter/op-var table."""

    id: int
    name: str
    aliases: tuple[str, ...]
    description: str
    units: str
    kind: ParamKind
    type: ParamType
    length: int  # 0 for scalars, number of elements for arrays

    @property
    def names(self) -> tuple[str, ...]:
        return (self.name, *self.aliases)


@dataclass(frozen=True)
class NodeInfo:
    index: int
    name: str
    units: str
    residual_units: str
    is_flow: bool
    is_terminal: bool


@dataclass(frozen=True)
class JacobianEntryInfo:
    row: int  # node index (equation)
    col: int  # node index (unknown)
    flags: int
    react_ptr_off: int  # UINT32_MAX if the entry has no reactive part

    @property
    def has_resist(self) -> bool:
        return bool(self.flags & abi.JACOBIAN_ENTRY_RESIST)

    @property
    def has_react(self) -> bool:
        return bool(self.flags & abi.JACOBIAN_ENTRY_REACT)


@dataclass(frozen=True)
class NoiseSourceInfo:
    index: int
    name: str
    node_1: int
    node_2: int  # UINT32_MAX means ground
    type: int  # abi.NOISE_TYPE_*


def _s(p: bytes | None) -> str:
    return p.decode("utf-8", errors="replace") if p else ""


@dataclass
class OsdiDevice:
    """A device (Verilog-A module) described by one OSDI descriptor."""

    library: OsdiLibrary
    index: int
    desc: abi.OsdiDescriptor = field(repr=False)
    name: str = ""
    nodes: tuple[NodeInfo, ...] = ()
    num_terminals: int = 0
    jacobian: tuple[JacobianEntryInfo, ...] = ()
    collapsible: tuple[tuple[int, int], ...] = ()
    noise_sources: tuple[NoiseSourceInfo, ...] = ()
    params: tuple[ParamInfo, ...] = ()  # model and instance parameters
    opvars: tuple[ParamInfo, ...] = ()
    _by_name: dict[str, ParamInfo] = field(default_factory=dict, repr=False)
    _opvar_by_name: dict[str, ParamInfo] = field(default_factory=dict, repr=False)

    @classmethod
    def from_descriptor(cls, lib: OsdiLibrary, index: int, d: abi.OsdiDescriptor) -> OsdiDevice:
        dev = cls(library=lib, index=index, desc=d)
        dev.name = _s(d.name)
        dev.num_terminals = int(d.num_terminals)
        dev.nodes = tuple(
            NodeInfo(
                index=i,
                name=_s(d.nodes[i].name),
                units=_s(d.nodes[i].units),
                residual_units=_s(d.nodes[i].residual_units),
                is_flow=bool(d.nodes[i].is_flow),
                is_terminal=i < d.num_terminals,
            )
            for i in range(d.num_nodes)
        )
        dev.jacobian = tuple(
            JacobianEntryInfo(
                row=int(e.nodes.node_1),
                col=int(e.nodes.node_2),
                flags=int(e.flags),
                react_ptr_off=int(e.react_ptr_off),
            )
            for e in (d.jacobian_entries[k] for k in range(d.num_jacobian_entries))
        )
        dev.collapsible = tuple(
            (int(d.collapsible[k].node_1), int(d.collapsible[k].node_2))
            for k in range(d.num_collapsible)
        )
        types = (
            [int(d.noise_source_type[k]) for k in range(d.num_noise_src)]
            if d.noise_source_type
            else [abi.NOISE_TYPE_WHITE] * d.num_noise_src
        )
        dev.noise_sources = tuple(
            NoiseSourceInfo(
                index=k,
                name=_s(d.noise_sources[k].name),
                node_1=int(d.noise_sources[k].nodes.node_1),
                node_2=int(d.noise_sources[k].nodes.node_2),
                type=types[k],
            )
            for k in range(d.num_noise_src)
        )
        infos = []
        for i in range(d.num_params + d.num_opvars):
            po = d.param_opvar[i]
            names = [_s(po.name[j]) for j in range(1 + po.num_alias)]
            kind_bits = po.flags & abi.PARA_KIND_MASK
            kind = {
                abi.PARA_KIND_MODEL: ParamKind.MODEL,
                abi.PARA_KIND_INST: ParamKind.INSTANCE,
                abi.PARA_KIND_OPVAR: ParamKind.OPVAR,
            }[kind_bits]
            ty = {
                abi.PARA_TY_REAL: ParamType.REAL,
                abi.PARA_TY_INT: ParamType.INT,
                abi.PARA_TY_STR: ParamType.STR,
            }[po.flags & abi.PARA_TY_MASK]
            infos.append(
                ParamInfo(
                    id=i,
                    name=names[0],
                    aliases=tuple(names[1:]),
                    description=_s(po.description),
                    units=_s(po.units),
                    kind=kind,
                    type=ty,
                    length=int(po.len),
                )
            )
        dev.params = tuple(infos[: d.num_params])
        dev.opvars = tuple(infos[d.num_params :])
        for p in dev.params:
            for n in p.names:
                key = n.lower()
                if key in dev._by_name and dev._by_name[key].id != p.id:
                    log.debug("%s: parameter name collision on %r", dev.name, n)
                    continue
                dev._by_name[key] = p
        for p in dev.opvars:
            for n in p.names:
                dev._opvar_by_name.setdefault(n.lower(), p)
        return dev

    # --- lookup -------------------------------------------------------------------------------
    def param(self, name: str) -> ParamInfo:
        try:
            return self._by_name[name.lower()]
        except KeyError:
            raise OsdiError(f"{self.name}: unknown parameter {name!r}") from None

    def has_param(self, name: str) -> bool:
        return name.lower() in self._by_name

    def opvar(self, name: str) -> ParamInfo:
        try:
            return self._opvar_by_name[name.lower()]
        except KeyError:
            raise OsdiError(f"{self.name}: unknown operating-point variable {name!r}") from None

    @property
    def terminals(self) -> tuple[str, ...]:
        return tuple(n.name for n in self.nodes[: self.num_terminals])

    @property
    def num_nodes(self) -> int:
        return len(self.nodes)

    @property
    def instance_size(self) -> int:
        return int(self.desc.instance_size)

    @property
    def model_size(self) -> int:
        return int(self.desc.model_size)

    def node_index(self, name: str) -> int:
        for n in self.nodes:
            if n.name == name:
                return n.index
        raise OsdiError(f"{self.name}: unknown node {name!r}")

    def node_units(self, name: str) -> str:
        """Units of a node's potential; ``"K"`` also for thermal nodes that the Verilog-A declares
        ``electrical`` (HICUM's ``tnode`` carries the temperature rise as a voltage)."""
        if name.lower() in ELECTRICAL_THERMAL_NODES.get(self.name.lower(), ()):
            return "K"
        return self.nodes[self.node_index(name)].units

    def new_model(self, params: dict[str, float | int | str] | None = None) -> OsdiModel:
        from .instance import OsdiModel

        return OsdiModel(self, params or {})


class LogRecord:
    __slots__ = ("handle", "level", "message")

    def __init__(self, handle: int, level: int, message: str) -> None:
        self.handle = handle
        self.level = level
        self.message = message

    def __repr__(self) -> str:
        return f"LogRecord(level={self.level}, message={self.message!r})"


class OsdiLibrary:
    """A loaded ``.osdi`` shared library. Use :meth:`load` (cached per path)."""

    _cache: ClassVar[dict[Path, OsdiLibrary]] = {}
    _lock: ClassVar[threading.Lock] = threading.Lock()

    # Messages emitted through osdi_log, keyed by handle (see OsdiModel/OsdiInstance).
    messages: ClassVar[dict[int, list[LogRecord]]] = {}

    def __init__(self, path: Path) -> None:
        self.path = path
        self.sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
        self._dll = C.CDLL(str(path))
        dll = self._dll
        try:
            major = C.c_uint32.in_dll(dll, "OSDI_VERSION_MAJOR").value
            minor = C.c_uint32.in_dll(dll, "OSDI_VERSION_MINOR").value
            num = C.c_uint32.in_dll(dll, "OSDI_NUM_DESCRIPTORS").value
        except ValueError as exc:
            raise OsdiError(f"{path}: not an OSDI library ({exc})") from exc
        if (major, minor) != (abi.OSDI_VERSION_MAJOR, abi.OSDI_VERSION_MINOR):
            raise OsdiError(
                f"{path}: OSDI version {major}.{minor}, expected "
                f"{abi.OSDI_VERSION_MAJOR}.{abi.OSDI_VERSION_MINOR}"
            )
        try:
            dsize = C.c_uint32.in_dll(dll, "OSDI_DESCRIPTOR_SIZE").value
        except ValueError:
            dsize = C.sizeof(abi.OsdiDescriptor)
        if dsize != C.sizeof(abi.OsdiDescriptor):
            raise OsdiError(
                f"{path}: descriptor size {dsize} != {C.sizeof(abi.OsdiDescriptor)} "
                "(compiler/ABI mismatch, see core/osdi/abi.py)"
            )
        self.version = (major, minor)
        base = C.addressof(C.c_char.in_dll(dll, "OSDI_DESCRIPTORS"))
        self.devices = [
            OsdiDevice.from_descriptor(self, i, abi.OsdiDescriptor.from_address(base + i * dsize))
            for i in range(num)
        ]
        self._install_logger()
        self._install_lim_table()

    # --- callbacks ----------------------------------------------------------------------------
    @staticmethod
    def _log_cb(handle: int | None, msg: int | None, lvl: int) -> None:
        text = C.string_at(msg).decode("utf-8", errors="replace") if msg else ""
        level = lvl & abi.LOG_LVL_MASK
        if lvl & abi.LOG_FMT_ERR:
            text = f"(failed to format) {text}"
        OsdiLibrary.messages.setdefault(int(handle or 0), []).append(
            LogRecord(int(handle or 0), level, text)
        )
        pylvl = {
            abi.LOG_LVL_DEBUG: logging.DEBUG,
            abi.LOG_LVL_DISPLAY: logging.INFO,
            abi.LOG_LVL_INFO: logging.INFO,
            abi.LOG_LVL_WARN: logging.WARNING,
            abi.LOG_LVL_ERR: logging.ERROR,
            abi.LOG_LVL_FATAL: logging.CRITICAL,
        }.get(level, logging.INFO)
        log.log(pylvl, "osdi: %s", text.rstrip())

    _log_fn = abi.LOG_FN(_log_cb)

    def _install_logger(self) -> None:
        try:
            slot = C.c_void_p.in_dll(self._dll, "osdi_log")
        except ValueError:
            return
        slot.value = C.cast(self._log_fn, C.c_void_p).value

    def _install_lim_table(self) -> None:
        """Built-in ``$limit`` functions (pnjlim, ...) are not provided yet.

        The pinned models implement limiting in Verilog-A or are compiled without simulator
        limiting; a library that requests built-ins is rejected instead of misbehaving.
        """
        try:
            n = C.c_uint32.in_dll(self._dll, "OSDI_LIM_TABLE_LEN").value
        except ValueError:
            return
        if n:
            table = (abi.OsdiLimFunction * n).in_dll(self._dll, "OSDI_LIM_TABLE")
            names = [_s(table[i].name) for i in range(n)]
            raise OsdiError(f"{self.path}: built-in limit functions not supported: {names}")

    # --- construction -------------------------------------------------------------------------
    @classmethod
    def load(cls, path: str | Path) -> OsdiLibrary:
        p = Path(path).resolve()
        with cls._lock:
            lib = cls._cache.get(p)
            if lib is None:
                lib = cls(p)
                cls._cache[p] = lib
            return lib

    def device(self, name: str | None = None) -> OsdiDevice:
        if name is None:
            if len(self.devices) != 1:
                raise OsdiError(f"{self.path}: {len(self.devices)} devices, name required")
            return self.devices[0]
        for d in self.devices:
            if d.name.lower() == name.lower():
                return d
        raise OsdiError(f"{self.path}: no device {name!r}")

    def __repr__(self) -> str:
        return f"OsdiLibrary({self.path.name!r}, devices={[d.name for d in self.devices]})"
