# SPDX-License-Identifier: GPL-3.0-or-later
"""PDK version summary (FR-PDKV-01…05, decisions D-7, D-8): two folders of the same PDK, version
A (the baseline) and version B (the candidate), both open in the :class:`~.workspace.Workspace`.

* :func:`canonical` writes an elaborated device as ``{element: {key: value text}}``; two versions
  of a device whose canonical forms are equal are electrically identical and need no simulation;
* :func:`compare_versions` builds the :class:`VersionDiff` on three levels: files, model
  (interface, parameters after elaboration, effects) and electrical (standard benches).

Folders and the pairing of their libraries live in :mod:`.workspace`; the A/B plots are an
ordinary comparison with the counterpart in B as second subject (:mod:`.compare`).
The summary is computed at the nominal corner, the "typical" geometry preset and 27 °C (D-7).
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .compare import accepted_params, relative_change
from .results import BenchResult, Curve
from .session import DeviceUnderTest, Session, SessionError
from .workspace import PdkFolder, _check, library_key, pair_libraries

IDENTICAL = "identical"
CHANGED = "changed"
ADDED = "new in B"
REMOVED = "missing in B"
FAILED = "failed"

LEVELS = ("files", "model", "electrical")

#: the summary's geometry preset and temperature (D-7)
SUMMARY_PRESET = "typical"
SUMMARY_TEMPERATURE = 27.0

#: relative difference below which two parameter values count as equal (evaluation round-off)
PARAM_RTOL = 1e-12

Progress = Callable[[float, str], None]


# --- canonical form of an elaborated device ----------------------------------------------------
def _text(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, bool):
        return str(int(v))
    if isinstance(v, int | float):
        return repr(float(v))
    return " ".join(str(v).lower().split())


def canonical(dut: DeviceUnderTest) -> dict[str, dict[str, str]]:
    """Every element of the elaborated device as ``{key: value text}``.

    Keys: ``letter``, ``nodes``, ``value``, ``model type``, ``i:<instance parameter>`` and
    ``m:<model parameter>``. The name of the selected model card is left out (bins may be
    renamed or re-split without any electrical change)."""
    out: dict[str, dict[str, str]] = {
        "<ports>": {"ports": " ".join(dut.flat.ports), "scale": _text(dut.flat.scale)}
    }
    for el in dut.flat.elements:
        d = {
            "letter": el.letter,
            "nodes": " ".join(el.nodes),
            "value": _text(el.value),
            "extra": " ".join(el.extra),
        }
        d.update({f"i:{k.lower()}": _text(v) for k, v in el.params.items()})
        if el.model is not None:
            d["model type"] = el.model.mtype.lower()
            d.update({f"m:{k.lower()}": _text(v) for k, v in el.model.params.items()})
        out[el.name.lower()] = d
    return out


def _numeric(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


@dataclass
class ParamChange:
    element: str
    name: str  # "m:vth0" (model card), "i:w" (instance), "nodes", "letter", ... or "<element>"
    a: str  # value text; "" if the side lacks it
    b: str

    @property
    def kind(self) -> str:
        return {"m": "model", "i": "instance"}.get(self.name.split(":")[0], "element")

    @property
    def parameter(self) -> str:
        return self.name.split(":", 1)[1] if ":" in self.name else self.name

    @property
    def rel(self) -> float | None:
        """Relative change of a numeric value, ``None`` for text or a missing side."""
        va, vb = _numeric(self.a), _numeric(self.b)
        if va is None or vb is None:
            return None
        return relative_change(va, vb)


def netlist_changes(
    ca: Mapping[str, Mapping[str, str]], cb: Mapping[str, Mapping[str, str]]
) -> list[ParamChange]:
    """Differences of two canonical forms, the largest relative changes first."""
    out: list[ParamChange] = []
    for name in sorted(set(ca) | set(cb)):
        ea, eb = ca.get(name), cb.get(name)
        if ea is None or eb is None:
            out.append(ParamChange(name, "<element>", "" if ea is None else "present",
                                   "" if eb is None else "present"))  # fmt: skip
            continue
        for key in sorted(set(ea) | set(eb)):
            va, vb = ea.get(key, ""), eb.get(key, "")
            if va == vb:
                continue
            na, nb = _numeric(va), _numeric(vb)
            if na is not None and nb is not None and math.isclose(na, nb, rel_tol=PARAM_RTOL):
                continue
            out.append(ParamChange(name, key, va, vb))

    def rank(c: ParamChange) -> tuple[int, float]:
        r = c.rel
        return (0, -abs(r)) if r is not None else (1, 0.0)

    out.sort(key=rank)
    return out


# --- results -----------------------------------------------------------------------------------
@dataclass
class Change:
    """A difference that is not a number of the netlist (interface, effect, corner, ...)."""

    item: str
    a: str
    b: str


@dataclass
class ScalarDelta:
    name: str
    unit: str
    a: float
    b: float
    valid: bool = True

    @property
    def delta(self) -> float:
        return self.b - self.a

    @property
    def rel_pct(self) -> float:
        return 100.0 * relative_change(self.a, self.b)

    @property
    def ranked(self) -> bool:
        """Valid and not the position of an extremum (``Ic_at_beta_max``, ``current_at_fT_peak``):
        on a flat peak the position moves a lot for a small change; it is listed, not ranked."""
        return self.valid and "_at_" not in self.name


@dataclass
class BenchDelta:
    bench_id: str
    title: str
    scalars: list[ScalarDelta] = field(default_factory=list)
    curves: dict[str, float] = field(default_factory=dict)  # curve label -> deviation in %
    result_a: BenchResult | None = None
    result_b: BenchResult | None = None
    error: str = ""

    @property
    def worst(self) -> float:
        """Largest |relative change| in % of a ranked scalar or a curve (0 if nothing)."""
        vals = [abs(s.rel_pct) for s in self.scalars if s.ranked and math.isfinite(s.rel_pct)]
        vals += [abs(v) for v in self.curves.values() if math.isfinite(v)]
        return max(vals, default=0.0)


@dataclass
class DeviceDiff:
    library: str  # library key in A (in B for a device new in B)
    name: str
    device_class: str
    status: str
    interface: list[Change] = field(default_factory=list)
    params: list[ParamChange] = field(default_factory=list)
    effects: list[Change] = field(default_factory=list)
    #: changed parameter -> labels of the effects whose rules use it
    param_effects: dict[str, list[str]] = field(default_factory=dict)
    benches: list[BenchDelta] = field(default_factory=list)
    instance_params: dict[str, float] = field(default_factory=dict)
    preset: str = SUMMARY_PRESET  # geometry preset used (another one if bins miss "typical")
    corner_a: str = ""
    corner_b: str = ""
    error: str = ""
    failed_side: str = ""  # "A", "B" or "both" for status FAILED

    @property
    def netlist_changed(self) -> bool:
        return bool(self.params)

    @property
    def worst(self) -> float:
        return max((bd.worst for bd in self.benches), default=0.0)

    def summary(self) -> str:
        """One line: what changed."""
        if self.status in (ADDED, REMOVED):
            return self.status
        if self.error:
            where = {"A": "fails in A only", "B": "fails in B only", "both": "fails in A and B"}
            return f"{where.get(self.failed_side, 'fails')}: {self.error}"
        parts: list[str] = []
        if self.interface:
            parts.append("interface: " + ", ".join(c.item for c in self.interface[:4]))
        n_model = sum(1 for p in self.params if p.kind == "model")
        n_other = len(self.params) - n_model
        if n_model:
            parts.append(f"{n_model} model parameter{'s' * (n_model > 1)}")
        if n_other:
            parts.append(f"{n_other} element change{'s' * (n_other > 1)}")
        if self.effects:
            parts.append(f"{len(self.effects)} effect{'s' * (len(self.effects) > 1)}")
        return "; ".join(parts) or "no change"


@dataclass
class FileChange:
    path: str
    status: str  # "changed", "new in B", "missing in B"
    sha_a: str = ""
    sha_b: str = ""


@dataclass
class LibraryDiff:
    key_a: str | None
    key_b: str | None
    corner_a: str = ""
    corner_b: str = ""
    corners_added: list[str] = field(default_factory=list)
    corners_removed: list[str] = field(default_factory=list)
    nominal_changed: bool = False


@dataclass
class VersionDiff:
    root_a: Path
    root_b: Path
    level: str
    threshold_pct: float
    libraries: list[LibraryDiff] = field(default_factory=list)
    files: list[FileChange] = field(default_factory=list)
    devices: list[DeviceDiff] = field(default_factory=list)
    seconds: float = 0.0
    temperature: float = SUMMARY_TEMPERATURE
    preset: str = SUMMARY_PRESET

    def counts(self) -> dict[str, int]:
        out = {s: 0 for s in (IDENTICAL, CHANGED, ADDED, REMOVED, FAILED)}
        for d in self.devices:
            out[d.status] = out.get(d.status, 0) + 1
        return out

    def device(self, name: str, library: str | None = None) -> DeviceDiff:
        for d in self.devices:
            if d.name == name and (library is None or d.library == library):
                return d
        raise KeyError(name)

    def significant(self) -> list[DeviceDiff]:
        """Changed devices whose largest electrical change reaches the threshold, largest first."""
        out = [d for d in self.devices if d.worst >= self.threshold_pct]
        return sorted(out, key=lambda d: -d.worst)

    @property
    def is_empty(self) -> bool:
        """Nothing differs (files, libraries, corners, devices)."""
        return (
            not self.files
            and all(
                lib.key_a and lib.key_b and not lib.corners_added and not lib.corners_removed
                for lib in self.libraries
            )
            and all(
                d.status == IDENTICAL
                or (d.status == FAILED and d.failed_side == "both" and not d.interface)
                for d in self.devices
            )
        )


# --- interface ------------------------------------------------------------------------------
def interface_changes(da: Any, db: Any) -> list[Change]:
    """Differences of two catalogue devices (class, ports, roles, parameters, geometry)."""
    out: list[Change] = []

    def add(item: str, a: object, b: object) -> None:
        if a != b:
            out.append(Change(item, _show(a), _show(b)))

    add("class", da.device_class, db.device_class)
    add("kind", da.kind, db.kind)
    add("ports", " ".join(da.ports), " ".join(db.ports))
    add("roles", _roles(da), _roles(db))
    for name in sorted(set(da.params) | set(db.params)):
        pa, pb = da.params.get(name), db.params.get(name)
        if pa is None or pb is None:
            add(f"parameter {name}", "" if pa is None else pa.text, "" if pb is None else pb.text)
        elif " ".join(pa.text.split()) != " ".join(pb.text.split()):
            add(f"default {name}", pa.text, pb.text)
    ga, gb = da.geometry, db.geometry
    for attr in ("l_min", "l_max", "w_min", "w_max"):
        add(
            f"geometry {attr}",
            getattr(ga, attr) if ga else None,
            getattr(gb, attr) if gb else None,
        )
    return out


def _roles(d: Any) -> str:
    return ", ".join(f"{p}={r}" for p, r in d.roles.items())


def _show(v: object) -> str:
    if v is None:
        return ""
    if isinstance(v, float):
        return f"{v:.6g}"
    return str(v)


# --- effects ---------------------------------------------------------------------------------
def effect_changes(
    dut_a: DeviceUnderTest, dut_b: DeviceUnderTest, changed: Iterable[str]
) -> tuple[list[Change], dict[str, list[str]]]:
    """Effects whose status differs, and the effects whose rules use a changed parameter."""
    from .effects.engine import inspect_device

    _, ta = inspect_device(dut_a)
    _, tb = inspect_device(dut_b)
    by_b = {s.id: s for s in tb}
    out: list[Change] = []
    uses: dict[str, set[str]] = {}
    for s in [*ta, *tb]:
        for n, _v in s.evidence:
            uses.setdefault(n.lower(), set()).add(s.rule.label)
    for s in ta:
        o = by_b.get(s.id)
        if o is not None and o.status != s.status:
            out.append(Change(s.rule.label, s.status, o.status))
    for s in tb:
        if s.id not in {x.id for x in ta}:
            out.append(Change(s.rule.label, "", s.status))
    links = {p: sorted(uses[p]) for p in changed if p in uses}
    return out, links


# --- electrical --------------------------------------------------------------------------------
def curve_deviation(ca: Curve, cb: Curve) -> float:
    """Largest deviation of ``cb`` from ``ca`` in %.

    Linear-y curves: relative to the largest magnitude of ``ca``. Log-y curves (currents over
    decades): the largest pointwise relative deviation where ``ca`` is not zero."""
    from .compare import _interp

    xa, ya = np.asarray(ca.x, float), np.asarray(ca.y, float)
    yb = _interp(xa, cb)
    ok = np.isfinite(ya) & np.isfinite(yb)
    if not ok.any():
        return math.nan
    ya, yb = ya[ok], yb[ok]
    if ca.log_y:
        nz = np.abs(ya) > 0
        if not nz.any():
            return 0.0
        return float(100.0 * np.max(np.abs(yb[nz] - ya[nz]) / np.abs(ya[nz])))
    scale = float(np.max(np.abs(ya)))
    if scale == 0.0:
        return 0.0 if not np.any(yb) else math.inf
    return float(100.0 * np.max(np.abs(yb - ya)) / scale)


def bench_delta(res_a: BenchResult, res_b: BenchResult) -> BenchDelta:
    """Scalars A/B/Δ and the deviation of every curve the two results have in common."""
    out = BenchDelta(res_a.bench_id, res_a.title, result_a=res_a, result_b=res_b)
    for name, sa in res_a.scalars.items():
        sb = res_b.scalars.get(name)
        if sb is not None:
            out.scalars.append(
                ScalarDelta(name, sa.unit, sa.value, sb.value, sa.valid and sb.valid)
            )
    by_b = {c.label: c for c in res_b.curves}
    for c in res_a.curves:
        cb = by_b.get(c.label)
        if cb is not None and len(c.x) and len(cb.x):
            out.curves[c.label] = curve_deviation(c, cb)
    return out


def summary_benches(device_class: str) -> tuple[str, ...]:
    from .export.report import STANDARD_BENCHES

    return STANDARD_BENCHES.get(device_class, ())


def run_benches(
    dut_a: DeviceUnderTest, dut_b: DeviceUnderTest, benches: Sequence[str], cancel: Any = None
) -> list[BenchDelta]:
    from .testbench import get_bench

    out: list[BenchDelta] = []
    for bid in benches:
        _check(cancel)
        bench = get_bench(bid)
        try:
            ra = bench.run(dut_a, None)
            rb = bench.run(dut_b, None)
        except Exception as exc:
            out.append(BenchDelta(bid, bench.title, error=str(exc).splitlines()[0][:300]))
            continue
        out.append(bench_delta(ra, rb))
    return out


# --- instantiation of the counterpart ----------------------------------------------------------
#: geometries tried in this order: binned PDKs (sky130) may not cover the "typical" preset
GEOMETRY_ORDER = (SUMMARY_PRESET, "minimum", "large", "default")


def summary_geometries(session: Session, name: str) -> list[tuple[str, dict[str, float]]]:
    """``(preset, instance parameters)`` to try for ``name``, the typical geometry first."""
    try:
        presets = session.geometry_presets(name)
    except Exception:
        presets = {}
    out: list[tuple[str, dict[str, float]]] = []
    for label in GEOMETRY_ORDER:
        p = {} if label == "default" else presets.get(label)
        if p is not None and all(p != q for _, q in out):
            out.append((label, dict(p)))
    return out


def _build(
    session: Session, name: str, geometries: Sequence[tuple[str, dict[str, float]]]
) -> tuple[DeviceUnderTest | None, str, dict[str, float], str]:
    """The first geometry that elaborates: ``(dut, preset, params, first error)``."""
    first = ""
    for label, params in geometries:
        try:
            dut = session.instantiate(name, params, temperature=SUMMARY_TEMPERATURE)
            return dut, label, params, first
        except (SessionError, KeyError, ValueError) as exc:
            first = first or str(exc).splitlines()[0][:300]
    return None, "", {}, first


# --- the diff ----------------------------------------------------------------------------------
def compare_versions(
    a: PdkFolder,
    b: PdkFolder,
    *,
    level: str = "electrical",
    devices: Sequence[str] | None = None,
    threshold_pct: float = 1.0,
    effects: bool = True,
    progress: Progress | None = None,
    cancel: Any = None,
) -> VersionDiff:
    """The version diff of ``a`` against ``b`` (see the module docstring)."""
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    t0 = time.perf_counter()
    diff = VersionDiff(a.root, b.root, level, threshold_pct)
    pairs = pair_libraries(a, b)
    wanted = {d.lower() for d in devices} if devices else None
    jobs: list[tuple[str | None, str | None, str]] = []
    files_a: dict[str, str] = {}
    files_b: dict[str, str] = {}
    for ka, kb in pairs:
        sa = a.sessions.get(ka) if ka else None
        sb = b.sessions.get(kb) if kb else None
        lib = LibraryDiff(ka, kb)
        if sa is not None:
            lib.corner_a = sa.corner
            files_a.update(_files(a.root, sa))
        if sb is not None:
            files_b.update(_files(b.root, sb))
        if sa is not None and sb is not None:
            # the summary runs at A's nominal corner; B at the same corner if it has it (D-7)
            lib.corner_b = sa.corner if sa.corner in sb.entry.sections else sb.corner
            ca, cb = sa.entry.corners, sb.entry.corners
            lib.corners_added = [c for c in cb if c not in ca]
            lib.corners_removed = [c for c in ca if c not in cb]
            lib.nominal_changed = sa.corner != sb.corner
        elif sb is not None:
            lib.corner_b = sb.corner
        diff.libraries.append(lib)
        if level == "files":
            continue
        names_a = [d.name for d in sa.catalog.listed()] if sa is not None else []
        names_b = [d.name for d in sb.catalog.listed()] if sb is not None else []
        for n in names_a:
            jobs.append((ka, kb if n in names_b else None, n))
        jobs += [(None, kb, n) for n in names_b if n not in names_a]
    for path in sorted(set(files_a) | set(files_b)):
        ha, hb = files_a.get(path, ""), files_b.get(path, "")
        if ha != hb:
            status = CHANGED if ha and hb else (ADDED if hb else REMOVED)
            diff.files.append(FileChange(path, status, ha, hb))
    if wanted is not None:
        jobs = [j for j in jobs if j[2].lower() in wanted]
    for k, (ka, kb, name) in enumerate(jobs):
        _check(cancel)
        if progress is not None:
            progress(k / max(len(jobs), 1), name)
        lib_diff = next(
            x for x in diff.libraries if x.key_a == ka or (ka is None and x.key_b == kb)
        )
        diff.devices.append(_device_diff(a, b, ka, kb, name, lib_diff, level, effects, cancel))
    diff.seconds = time.perf_counter() - t0
    if progress is not None:
        progress(1.0, "done")
    return diff


def _files(root: Path, session: Session) -> dict[str, str]:
    return {library_key(root, Path(f.path)): f.sha256 for f in session.deck.files}


def _device_diff(
    a: PdkFolder,
    b: PdkFolder,
    ka: str | None,
    kb: str | None,
    name: str,
    lib: LibraryDiff,
    level: str,
    effects: bool,
    cancel: Any,
) -> DeviceDiff:
    if ka is None or kb is None:
        side = b if ka is None else a
        key = kb if ka is None else ka
        assert key is not None
        dev = side.sessions[key].catalog.devices[name]
        return DeviceDiff(key, name, dev.device_class, ADDED if ka is None else REMOVED)
    sa = a.session(ka, lib.corner_a)
    sb = b.session(kb, lib.corner_b)
    assert sa is not None and sb is not None
    da, db = sa.catalog.devices[name], sb.catalog.devices[name]
    out = DeviceDiff(ka, name, da.device_class, IDENTICAL, corner_a=sa.corner, corner_b=sb.corner)
    out.interface = interface_changes(da, db)
    dut_a, out.preset, params, err_a = _build(sa, name, summary_geometries(sa, name))
    out.instance_params = params
    if dut_a is None:
        # A cannot be built at any preset: does B build (a fix) or fail too (no difference)?
        dut_b, _, _, _ = _build(sb, name, summary_geometries(sb, name))
        out.status, out.failed_side = FAILED, "A" if dut_b is not None else "both"
        out.error = err_a
        return out
    params_b, dropped = accepted_params(db, params)
    if dropped:
        out.interface.append(Change("instance parameters", ", ".join(dropped), "not accepted"))
    dut_b, _, _, err_b = _build(sb, name, [(out.preset, params_b)])
    if dut_b is None:
        out.status, out.failed_side, out.error = FAILED, "B", err_b
        return out
    out.params = netlist_changes(canonical(dut_a), canonical(dut_b))
    if out.params and effects:
        changed = {p.parameter for p in out.params if p.kind in ("model", "instance")}
        try:
            out.effects, out.param_effects = effect_changes(dut_a, dut_b, changed)
        except Exception as exc:  # no OSDI model, a build failure: not the summary's business
            out.effects = [Change("effects", "", f"not inspected: {str(exc)[:200]}")]
    if out.params and level == "electrical":
        out.benches = run_benches(dut_a, dut_b, summary_benches(da.device_class), cancel)
    if out.interface or out.params or out.effects:
        out.status = CHANGED
    return out


__all__ = [
    "ADDED",
    "CHANGED",
    "FAILED",
    "IDENTICAL",
    "LEVELS",
    "REMOVED",
    "BenchDelta",
    "Change",
    "DeviceDiff",
    "FileChange",
    "LibraryDiff",
    "ParamChange",
    "ScalarDelta",
    "VersionDiff",
    "bench_delta",
    "canonical",
    "compare_versions",
    "curve_deviation",
    "interface_changes",
    "netlist_changes",
]
