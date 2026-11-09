# SPDX-License-Identifier: GPL-3.0-or-later
"""Comparison of bench results (FR-CMP-01…06, decision D-8).

Every comparison runs one bench on several **subjects** under at most one **sweep** and overlays
the results:

* a :class:`Subject` is a device: the selected one, its counterpart in another open folder (a
  version of the same PDK or another PDK), a fixed device of any open folder, or the selected
  device with an alternative compact model (PSP QS/NQS, VBIC 4T/5T);
* a :class:`Condition` is one member of the sweep: a corner, a temperature, a geometry preset
  or a value of one instance parameter;
* a :class:`Link` says how the selection's geometry and bias carry over to the other devices
  (the same physical W/L, each device's own preset or default; bias expressions in ``vdd``
  evaluated per device or the selection's absolute voltages) and whether results are
  normalised to unit size (per µm of width, per square, per µm²).

:func:`run_comparison` resolves the subjects (:func:`resolve`), runs the bench once per subject
and condition (:func:`run_all`) and merges the results (:func:`merge`): curves tagged with the
run label (one colour per curve, one line style per run; with subjects *and* a sweep one colour
per sweep value and one line style per device), optional Δ curves against a reference subject
and Δ of every scalar. Pinned curves are plain :class:`Curve` objects that the GUI keeps while
the device, folder or settings change.
"""

from __future__ import annotations

import dataclasses
import json
import math
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .results import BenchResult, Curve
from .session import DeviceUnderTest, Session, SessionError, geometry_names, geometry_value
from .workspace import PdkFolder, Workspace, find_counterpart, map_corner

Progress = Callable[[float, str], None]

DELTA_MODES = ("none", "absolute", "relative")
#: geometry link: the same physical W/L, each device's own preset, each device's default
GEOMETRY_LINKS = ("physical", "preset:minimum", "preset:typical", "preset:large", "own")
#: bias link: settings in ``vdd`` per device, or the selection's resolved voltages for all
BIAS_LINKS = ("scaled", "absolute")
#: largest number of bench runs of one comparison (subjects × sweep values)
MAX_RUNS = 12
PRESETS = ("minimum", "typical", "large")


# --- the comparison -------------------------------------------------------------------------
@dataclass(frozen=True)
class Subject:
    """One device of a comparison.

    ``device=None`` follows the selection: in its own folder (``folder=None``) that is the
    selected device itself (with ``osdi_map`` an alternative compact model), in another folder
    its counterpart (:func:`~.workspace.find_counterpart`). A set ``device`` stays fixed."""

    folder: str | None = None
    device: str | None = None
    library: str | None = None  # library key in the folder; None: the first that lists it
    corner: str | None = None  # None: the selection's corner (or the matching one)
    #: replace compact-model libraries, ``{"psp103": "psp103_nqs"}`` (:func:`alternative_models`)
    osdi_map: Mapping[str, str] = field(default_factory=dict)
    #: model parameters set after the library swap (e.g. ``swnqs`` of PSP103)
    model_params: Mapping[str, float] = field(default_factory=dict)
    model_label: str = ""
    label: str = ""  # overrides the automatic label
    show: bool = True

    @property
    def follows(self) -> bool:
        return self.device is None

    def kind(self) -> str:
        """How the subject was chosen, for the GUI."""
        if self.osdi_map:
            return "model alternative"
        if self.device is None:
            return "selection" if self.folder is None else "counterpart"
        return "fixed"

    def to_json(self) -> dict[str, Any]:
        return {
            "folder": self.folder,
            "device": self.device,
            "library": self.library,
            "corner": self.corner,
            "osdi_map": dict(self.osdi_map),
            "model_params": dict(self.model_params),
            "label": self.label,
            "show": self.show,
        }


@dataclass(frozen=True)
class Condition:
    """One member of the sweep; ``None`` fields keep the selection's value."""

    label: str
    corner: str | None = None
    temperature: float | None = None
    params: Mapping[str, float] = field(default_factory=dict)
    preset: str | None = None  # each device at its own geometry preset

    def to_json(self) -> dict[str, Any]:
        return {
            "label": self.label,
            "corner": self.corner,
            "temperature": self.temperature,
            "params": dict(self.params),
            "preset": self.preset,
        }


@dataclass(frozen=True)
class Link:
    geometry: str = "physical"
    bias: str = "scaled"
    normalise: bool = False

    def __post_init__(self) -> None:
        if self.geometry not in GEOMETRY_LINKS:
            raise ValueError(f"geometry link must be one of {', '.join(GEOMETRY_LINKS)}")
        if self.bias not in BIAS_LINKS:
            raise ValueError(f"bias link must be one of {', '.join(BIAS_LINKS)}")

    def describe(self) -> str:
        if self.geometry == "physical":
            geo = "the same physical W/L"
        elif self.geometry == "own":
            geo = "each device's default geometry"
        else:
            geo = f"each device's {self.geometry.split(':', 1)[1]} preset"
        bias = {
            "scaled": "bias scaled to each device's supply",
            "absolute": "the same absolute bias",
        }[self.bias]
        return f"{geo}, {bias}" + (", normalised to unit size" if self.normalise else "")


@dataclass
class Comparison:
    """Subjects (the first is the selection) × at most one sweep, with link and Δ rules."""

    subjects: list[Subject] = field(default_factory=lambda: [Subject()])
    sweep: list[Condition] = field(default_factory=list)
    link: Link = field(default_factory=Link)
    delta: str = "none"
    reference: int = 0  # index of the Δ reference in ``subjects``

    def __post_init__(self) -> None:
        if self.delta not in DELTA_MODES:
            raise ValueError(f"delta must be one of {', '.join(DELTA_MODES)}")

    @property
    def shown(self) -> list[int]:
        return [i for i, s in enumerate(self.subjects) if s.show]

    @property
    def active(self) -> bool:
        """More than one run: another subject is shown or a sweep is set."""
        return len(self.shown) > 1 or bool(self.sweep)

    def key(self) -> str:
        """Identity for caches and the result history."""
        return json.dumps(
            {
                "subjects": [s.to_json() for s in self.subjects],
                "sweep": [c.to_json() for c in self.sweep],
                "link": dataclasses.asdict(self.link),
                "delta": self.delta,
                "reference": self.reference,
            },
            sort_keys=True,
        )


@dataclass
class Selection:
    """The device in the settings panel: folder, library, device, corner, geometry, temperature."""

    folder: str
    library: str
    device: str
    corner: str
    params: dict[str, float] = field(default_factory=dict)
    temperature: float = 27.0


@dataclass
class Run:
    """One bench run of a comparison: a subject under one condition."""

    label: str
    subject: int
    condition: str = ""
    folder: str = ""
    library: str = ""
    device: str = ""
    corner: str = ""
    dut: DeviceUnderTest | None = None
    notes: list[str] = field(default_factory=list)
    result: BenchResult | None = None
    error: str = ""


# --- sweeps -----------------------------------------------------------------------------------
def corner_sweep(corners: Sequence[str]) -> list[Condition]:
    return [Condition(c, corner=c) for c in corners]


def temperature_sweep(temperatures: Sequence[float]) -> list[Condition]:
    return [Condition(f"{t:g} °C", temperature=float(t)) for t in temperatures]


def parameter_sweep(name: str, values: Sequence[float]) -> list[Condition]:
    """Values of one instance parameter of the selection (e.g. ``w`` or ``l``); the other
    devices get it through the geometry link."""
    return [Condition(f"{name} = {v:.4g}", params={name: float(v)}) for v in values]


def preset_sweep(presets: Sequence[str] = PRESETS) -> list[Condition]:
    """Each device at its own minimum / typical / large geometry."""
    return [Condition(p, preset=p) for p in presets]


def alternative_models(dut: DeviceUnderTest) -> list[Subject]:
    """Subjects with another compiled model of the selected device; empty if there is none."""
    from .netlist.modelmap import binding_for

    out: dict[str, Subject] = {}
    for el in dut.flat.elements:
        binding, _ = binding_for(el)
        if binding is None:
            continue
        for stem, label, params in MODEL_ALTERNATIVES.get(binding.osdi, ()):
            out.setdefault(
                stem,
                Subject(
                    osdi_map={binding.osdi: stem}, model_params=dict(params), model_label=label
                ),
            )
    return list(out.values())


#: alternative compiled models of the same device (v1: PSP quasi-static vs. NQS, VBIC 4T vs. 5T)
MODEL_ALTERNATIVES: dict[str, tuple[tuple[str, str, Mapping[str, float]], ...]] = {
    # the NQS library models non-quasi-static charge only if SWNQS > 0 (5 collocation points)
    "psp103": (("psp103_nqs", "PSP103 non-quasi-static", {"swnqs": 5.0}),),
    "psp103_nqs": (("psp103", "PSP103 quasi-static", {}),),
    "vbic_1p3_5t": (("vbic_1p3_4t", "VBIC 4-terminal", {}),),
    "vbic_1p3_4t": (("vbic_1p3_5t", "VBIC 5-terminal", {}),),
}


# --- instance parameters across devices --------------------------------------------------------
def accepted_params(
    device: Any, params: Mapping[str, float], *, strict: bool = False
) -> tuple[dict[str, float], list[str]]:
    """The instance parameters of ``params`` that ``device`` accepts, and the dropped names.

    Subcircuits accept their declared parameters and ``m``; a model device accepts everything
    unless ``strict`` (another device: only the parameters the catalogue lists)."""
    if device.kind != "subckt" and not strict:
        return dict(params), []
    known = {p.lower() for p in device.params} | {"m"}
    kept = {k: v for k, v in params.items() if k.lower() in known}
    return kept, sorted(k for k in params if k.lower() not in known)


def _limits(dev: Any, which: str) -> tuple[float | None, float | None]:
    g = dev.geometry
    if g is None:
        return None, None
    return (g.l_min, g.l_max) if which == "l" else (g.w_min, g.w_max)


def transfer_geometry(
    src: Session, src_dev: Any, params: Mapping[str, float], dst: Session, dst_dev: Any
) -> tuple[dict[str, float], list[str]]:
    """Length and width of ``src_dev`` with ``params`` as instance values of ``dst_dev`` with
    the same physical size (through ``.option scale`` of both libraries), clamped to the
    limits of ``dst_dev``; and notes on clamped values."""
    s_src, s_dst = src.catalog.scale or 1.0, dst.catalog.scale or 1.0
    out: dict[str, float] = {}
    notes: list[str] = []
    names = zip(("l", "w"), geometry_names(src_dev), geometry_names(dst_dev), strict=True)
    for which, ns, nd in names:
        if ns is None or nd is None:
            continue
        v = params.get(ns)
        if v is None:
            d = src_dev.params.get(ns)
            v = d.value if d is not None and isinstance(d.value, float) else None
        if v is None or v <= 0:
            continue
        metres = v * s_src
        lo, hi = _limits(dst_dev, which)
        clamped = metres
        if lo is not None and clamped < lo:
            clamped = lo
        if hi is not None and clamped > hi:
            clamped = hi
        if not math.isclose(clamped, metres, rel_tol=1e-9):
            notes.append(
                f"{dst_dev.name}: {which.upper()} = {metres * 1e6:.4g} µm is outside its range, "
                f"{clamped * 1e6:.4g} µm used"
            )
        out[nd] = v if s_src == s_dst and clamped == metres else clamped / s_dst
    return out, notes


def subject_params(
    src: Session,
    src_dev: Any,
    base: Mapping[str, float],
    dst: Session,
    dst_dev: Any,
    geometry: str,
) -> tuple[dict[str, float], list[str]]:
    """Instance parameters of ``dst_dev`` for the selection's ``base`` under the geometry link
    (``physical``, ``preset:<name>``, ``own``) and notes on what did not carry over."""
    same = dst_dev.name == src_dev.name and (dst.catalog.scale or 1.0) == (src.catalog.scale or 1.0)
    geo = {n for n in geometry_names(src_dev) if n}
    other = {k: v for k, v in base.items() if k not in geo}
    notes: list[str] = []
    if geometry.startswith("preset:"):
        preset = dst.geometry_presets(dst_dev.name).get(geometry.split(":", 1)[1], {})
        params = {**other, **preset}
    elif same:
        params = dict(base)
    elif geometry == "physical":
        moved, notes = transfer_geometry(src, src_dev, base, dst, dst_dev)
        params = {**other, **moved}
    else:
        params = other
    params, dropped = accepted_params(dst_dev, params, strict=not same)
    if dropped:
        notes.append(f"{dst_dev.name}: no parameter {', '.join(dropped)}; runs without it")
    return params, notes


# --- unit size ------------------------------------------------------------------------------
#: units that grow with the size of the device (and resistance, which shrinks with it)
_EXTENSIVE = {"A", "S", "F", "C", "A^2/Hz"}


def unit_size(dut: DeviceUnderTest) -> tuple[float, str, str] | None:
    """``(size, unit, text)``: the size results are divided by, the unit suffix and a note;
    ``None`` if the class has no unit size or the geometry is unknown."""
    dev = dut.device
    l_name, w_name = geometry_names(dev)
    w, l_ = geometry_value(dut, w_name), geometry_value(dut, l_name)
    mult = float(dut.params.get("m", 1.0))
    s = dut.scale or 1.0
    if dev.device_class == "mos" and w is not None:
        w_um = w * s * 1e6 * mult
        return w_um, "/µm", f"per µm of width (W = {w_um:.4g} µm)"
    if dev.device_class == "capacitor" and w is not None and l_ is not None:
        area = w * l_ * s * s * 1e12 * mult
        return area, "/µm²", f"per µm² (W·L = {area:.4g} µm²)"
    if dev.device_class == "resistor" and w is not None and l_ is not None:
        squares = l_ / w / mult
        return squares, "/sq", f"per square (L/W = {squares:.4g})"
    return None


def _normalised_axis(
    values: np.ndarray, unit: str, label: str, size: float, suffix: str, cls: str
) -> tuple[np.ndarray, str] | None:
    if "/(W/L)" in label or "/W" in label.replace(" ", ""):
        return None  # normalised by the bench already
    if cls == "resistor":
        return (values / size, f"{unit}{suffix}") if unit == "ohm" else None
    if unit in _EXTENSIVE:
        return values / size, f"{unit}{suffix}"
    if unit == "ohm" and cls == "mos":
        return values * size, "ohm·µm"
    return None


def normalise(result: BenchResult, dut: DeviceUnderTest) -> BenchResult:
    """``result`` with every size-proportional curve axis and scalar divided by the unit size
    of ``dut`` (:func:`unit_size`); a note says by what (or why not)."""
    size = unit_size(dut)
    out = dataclasses.replace(
        result, curves=list(result.curves), scalars=dict(result.scalars), notes=list(result.notes)
    )
    if size is None or size[0] <= 0:
        out.notes.append(f"{dut.device.name}: not normalised (no unit size known)")
        return out
    value, suffix, text = size
    cls = dut.device.device_class
    curves: list[Curve] = []
    for c in result.curves:
        nx = _normalised_axis(c.x, c.x_unit, c.x_label, value, suffix, cls)
        ny = _normalised_axis(c.y, c.y_unit, c.y_label, value, suffix, cls)
        if nx is None and ny is None:
            curves.append(c)
            continue
        changes: dict[str, Any] = {}
        if nx is not None:
            changes.update(x=nx[0], x_unit=nx[1])
        if ny is not None:
            changes.update(y=ny[0], y_unit=ny[1])
        curves.append(dataclasses.replace(c, **changes))
    out.curves = curves
    for name, sc in result.scalars.items():
        n = _normalised_axis(np.asarray([sc.value]), sc.unit, name, value, suffix, cls)
        if n is not None:
            out.scalars[name] = dataclasses.replace(sc, value=float(n[0][0]), unit=n[1])
    out.notes.append(f"{dut.device.name}: normalised {text}")
    out.provenance = {**result.provenance, "normalised": text}
    return out


# --- resolution -----------------------------------------------------------------------------
def _with_models(dut: DeviceUnderTest, s: Subject) -> DeviceUnderTest:
    if s.osdi_map:
        from .netlist.modelmap import CircuitBuilder

        dut = dataclasses.replace(
            dut, builder=CircuitBuilder(dut.builder.osdi_dir, osdi_map=dict(s.osdi_map))
        )
    if s.model_params:
        from .effects.engine import primary_view
        from .effects.prove import with_parameters

        view = primary_view(dut)
        if view is not None:
            dut = with_parameters(dut, view, s.model_params)
    return dut


def subject_target(
    ws: Workspace, sel: Selection, s: Subject
) -> tuple[tuple[str, str, str] | None, str]:
    """``(folder, library key, device)`` of subject ``s`` and a note."""
    if s.device is None:
        if s.folder is None or s.folder == sel.folder:
            return (sel.folder, sel.library, sel.device), ""
        if s.folder not in ws.folders:
            return None, f"folder {s.folder} is not open"
        found, note = find_counterpart(ws, sel.folder, sel.library, sel.device, s.folder)
        return ((s.folder, *found) if found else None), note
    fname = s.folder or sel.folder
    folder = ws.folders.get(fname)
    if folder is None:
        return None, f"folder {fname} is not open"
    if s.library is not None:
        if s.library in folder.sessions and s.device in folder.sessions[s.library].catalog.devices:
            return (fname, s.library, s.device), ""
        return None, f"{fname}: {s.device} is not in {Path(s.library).name}"
    libs = folder.libraries_with(s.device)
    if not libs:
        return None, f"{fname}: no device {s.device}"
    key = sel.library if fname == sel.folder and sel.library in libs else libs[0]
    return (fname, key, s.device), ""


def subject_labels(ws: Workspace, sel: Selection, cmp: Comparison) -> list[str]:
    """Short labels of the subjects: the parts in which the shown subjects differ (folder,
    device, compact model)."""
    targets = [subject_target(ws, sel, s)[0] for s in cmp.subjects]
    shown = [t for i, t in enumerate(targets) if i in cmp.shown and t is not None]
    folders = {t[0] for t in shown}
    devices = {t[2] for t in shown}
    models = {cmp.subjects[i].model_label for i in cmp.shown}
    out: list[str] = []
    for s, t in zip(cmp.subjects, targets, strict=True):
        if s.label:
            out.append(s.label)
            continue
        folder, device = (t[0], t[2]) if t else (s.folder or sel.folder, s.device or sel.device)
        parts: list[str] = []
        if len(devices) > 1 or not t:
            parts.append(device)
        if len(folders) > 1:
            parts.append(f"({folder})" if parts else folder)
        if len(models) > 1:
            model = s.model_label or "as simulated"
            parts.append(f"[{model}]" if parts else model)
        out.append(" ".join(parts) or device)
    seen: dict[str, int] = {}
    for k, lab in enumerate(out):  # unique labels: the variant tells curves apart
        n = seen[lab] = seen.get(lab, 0) + 1
        if n > 1:
            out[k] = f"{lab} #{n}"
    return out


def resolve(ws: Workspace, sel: Selection, cmp: Comparison) -> list[Run]:
    """The runs of ``cmp``: one per shown subject and sweep value, with the device under test
    (or the reason why it cannot be built) and notes on what did not carry over."""
    src_folder = ws.folders[sel.folder]
    src_sess = src_folder.session(sel.library, sel.corner) or src_folder.sessions[sel.library]
    src_dev = src_sess.catalog.devices[sel.device]
    conditions: list[Condition | None] = list(cmp.sweep) or [None]
    shown = cmp.shown or [0]
    if len(shown) * len(conditions) > MAX_RUNS:
        raise ValueError(
            f"{len(shown)} devices × {len(conditions)} sweep values = "
            f"{len(shown) * len(conditions)} runs; at most {MAX_RUNS}"
        )
    labels = subject_labels(ws, sel, cmp)
    runs: list[Run] = []
    for i in shown:
        s = cmp.subjects[i]
        target, note = subject_target(ws, sel, s)
        for cond in conditions:
            label = labels[i]
            if cond is not None:
                label = cond.label if len(shown) == 1 else f"{labels[i]}, {cond.label}"
            run = Run(label, i, cond.label if cond is not None else "")
            runs.append(run)
            if target is None:
                run.error = note or f"{labels[i]}: no device"
                continue
            if note:
                run.notes.append(note)
            run.folder, run.library, run.device = target
            _build_run(ws, sel, cmp, src_sess, src_dev, s, cond, run)
    return runs


def _build_run(
    ws: Workspace,
    sel: Selection,
    cmp: Comparison,
    src_sess: Session,
    src_dev: Any,
    s: Subject,
    cond: Condition | None,
    run: Run,
) -> None:
    folder: PdkFolder = ws.folders[run.folder]
    base_sess = folder.sessions[run.library]
    own = (run.folder, run.library) == (sel.folder, sel.library)
    wanted = (cond.corner if cond is not None else None) or s.corner or sel.corner
    exact = own or s.corner is not None or ws.are_versions(run.folder, sel.folder)
    corner, cnote = map_corner(wanted, base_sess, exact=exact)
    if corner is None:
        run.error = f"{run.folder}: {cnote}" if not own else cnote
        return
    if cnote:
        run.notes.append(f"{run.device}: {cnote}")
    run.corner = corner
    sess = folder.session(run.library, corner)
    assert sess is not None
    dst_dev = sess.catalog.devices[run.device]
    base = {**sel.params, **(cond.params if cond is not None else {})}
    geometry = cmp.link.geometry
    if cond is not None and cond.preset is not None:
        geometry = f"preset:{cond.preset}"
    if own and run.device == sel.device and not geometry.startswith("preset:"):
        params, notes = dict(base), list[str]()
    else:
        params, notes = subject_params(src_sess, src_dev, base, sess, dst_dev, geometry)
    run.notes += notes
    temperature = sel.temperature
    if cond is not None and cond.temperature is not None:
        temperature = cond.temperature
    try:
        dut = sess.instantiate(run.device, params, temperature=temperature)
    except (SessionError, KeyError, ValueError) as exc:
        if geometry != "own":
            run.error = f"{run.label}: {str(exc).splitlines()[0]}"
            return
        # the default geometry is a placeholder (sky130 l = -1): use the typical preset
        typical = sess.geometry_presets(run.device).get("typical", {})
        try:
            dut = sess.instantiate(run.device, {**params, **typical}, temperature=temperature)
        except (SessionError, KeyError, ValueError) as exc2:
            run.error = f"{run.label}: {str(exc2).splitlines()[0]}"
            return
        run.notes.append(f"{run.device}: no usable default geometry, typical preset used")
    run.dut = _with_models(dut, s)


# --- running ---------------------------------------------------------------------------------
def _run_key(bench_id: str, run: Run, folder: PdkFolder, s: Subject, settings: Any) -> str:
    assert run.dut is not None
    return json.dumps(
        [
            bench_id,
            str(folder.root),
            run.library,
            run.corner,
            run.device,
            sorted(run.dut.params.items()),
            run.dut.temperature,
            settings,
            dict(s.osdi_map),
            dict(s.model_params),
        ],
        sort_keys=True,
        default=str,
    )


def run_all(
    ws: Workspace,
    sel: Selection,
    cmp: Comparison,
    bench_id: str,
    settings: dict[str, Any] | None = None,
    *,
    cache: MutableMapping[str, BenchResult] | None = None,
    cancel: Any = None,
    progress: Progress | None = None,
) -> list[Run]:
    """Resolve and run every run of ``cmp`` (results of earlier identical runs come from
    ``cache``). A run that fails keeps its error; the others go on."""
    from .testbench import get_bench
    from .testbench.framework import Cancelled

    bench = get_bench(bench_id)
    runs = resolve(ws, sel, cmp)
    used = settings
    if cmp.link.bias == "absolute":
        ref = next((r for r in runs if r.subject == 0 and r.dut is not None), None)
        ref = ref or next((r for r in runs if r.dut is not None), None)
        if ref is not None and ref.dut is not None:
            used = bench.resolve_settings(ref.dut, settings)[0]
    todo = [r for r in runs if r.dut is not None]
    for k, run in enumerate(todo):
        assert run.dut is not None
        if progress is not None:
            progress(k / max(len(todo), 1), run.label)
        key = _run_key(bench_id, run, ws.folders[run.folder], cmp.subjects[run.subject], used)
        result = cache.get(key) if cache is not None else None
        if result is None:
            try:
                result = bench.run(run.dut, used, cancel=cancel)
            except Cancelled:
                raise
            except Exception as exc:
                run.error = f"{run.label}: {str(exc).splitlines()[0][:300]}"
                continue
            if cache is not None:
                cache[key] = result
        result = dataclasses.replace(result, provenance=dict(result.provenance))
        result.provenance.update(folder=run.folder, library=run.library, corner=run.corner)
        if cmp.link.normalise:
            result = normalise(result, run.dut)
        run.result = result
    return runs


# --- merging and differences ----------------------------------------------------------------
def _tag(curve: Curve, variant: str, series: str = "") -> Curve:
    """``curve`` as a member of ``variant`` (a nested tag keeps the inner one in the variant)."""
    family = f"{variant}, {curve.family}" if curve.family else variant
    inner = f"{variant}: {curve.variant}" if curve.variant else variant
    return dataclasses.replace(
        curve,
        label=f"{variant}: {curve.label}",
        family=family,
        variant=inner,
        series=series or curve.series,
    )


def overlay(
    results: Sequence[BenchResult], labels: Sequence[str], series: Sequence[str] | None = None
) -> BenchResult:
    """One result with the curves of all ``results``, tagged by ``labels``.

    Scalars are renamed ``<label>: <name>``; the provenance of the first result is kept and
    the labels recorded, so the caption of the plot stays honest."""
    if not results:
        raise ValueError("nothing to overlay")
    first = results[0]
    out = BenchResult(
        first.bench_id, f"{first.title}: {' / '.join(labels)}", settings=first.settings
    )
    out.provenance = {**first.provenance, "overlay": list(labels)}
    for k, (res, lab) in enumerate(zip(results, labels, strict=True)):
        ser = series[k] if series is not None else ""
        out.curves += [_tag(c, lab, ser) for c in res.curves]
        for s in res.scalars.values():
            out.add_scalar(f"{lab}: {s.name}", s.value, s.unit, s.description, s.valid)
        out.notes += [f"{lab}: {n}" for n in res.notes]
        out.checks += res.checks
    return out


def _interp(x_to: np.ndarray, c: Curve) -> np.ndarray:
    x, y = np.asarray(c.x, float), np.asarray(c.y, float)
    order = np.argsort(x)
    x, y = x[order], y[order]
    if c.log_x and np.all(x > 0) and np.all(x_to > 0):
        return np.asarray(np.interp(np.log(x_to), np.log(x), y, left=np.nan, right=np.nan))
    return np.asarray(np.interp(x_to, x, y, left=np.nan, right=np.nan))


def _deltas(a: BenchResult, b: BenchResult, relative: bool) -> list[tuple[Curve, np.ndarray]]:
    """``(curve of a, a - b)`` for every curve label of ``a`` that ``b`` has too (``b``
    interpolated onto ``a``'s x; NaN outside the common range); relative: in % of |b|."""
    by_label = {c.label: c for c in b.curves}
    out: list[tuple[Curve, np.ndarray]] = []
    for ca in a.curves:
        cb = by_label.get(ca.label)
        if cb is None or not len(ca.x) or not len(cb.x):
            continue
        ya = np.asarray(ca.y, float)
        yb = _interp(np.asarray(ca.x, float), cb)
        with np.errstate(divide="ignore", invalid="ignore"):
            d = 100.0 * (ya - yb) / np.abs(yb) if relative else ya - yb
        out.append((ca, d))
    return out


def _delta_curve(ca: Curve, d: np.ndarray, relative: bool, **changes: Any) -> Curve:
    return dataclasses.replace(
        ca,
        y=d,
        y_label=f"Δ {ca.y_label}" + (" [%]" if relative else ""),
        y_unit="%" if relative else ca.y_unit,
        group=f"Δ {ca.group or ca.y_label or ca.label}",
        log_y=False,
        **changes,
    )


def difference(
    a: BenchResult, b: BenchResult, *, relative: bool = False, labels: tuple[str, str] = ("A", "B")
) -> BenchResult:
    """``a - b`` for every curve label present in both (``b`` is interpolated onto ``a``'s x).

    With ``relative`` the result is ``(a - b) / |b|`` in percent. Curves outside the common x
    range are NaN there."""
    if a.bench_id != b.bench_id:
        raise ValueError(f"different benches: {a.bench_id} / {b.bench_id}")
    out = BenchResult(a.bench_id, f"{a.title}: {labels[0]} - {labels[1]}", settings=a.settings)
    out.provenance = {**a.provenance, "difference": list(labels)}
    for ca, d in _deltas(a, b, relative):
        out.curves.append(
            _delta_curve(ca, d, relative, label=f"{ca.label} ({labels[0]} - {labels[1]})")
        )
    if not out.curves:
        raise ValueError("the two results have no curve in common")
    return out


def max_difference(a: BenchResult, b: BenchResult) -> dict[str, float]:
    """Largest relative difference (in % of the largest magnitude of the curve) per curve label."""
    out: dict[str, float] = {}
    for ca, d in _deltas(a, b, False):
        scale = float(np.nanmax(np.abs(ca.y))) or 1.0
        out[ca.label] = float(100.0 * np.nanmax(np.abs(d)) / scale)
    return out


def relative_change(a: float, b: float) -> float:
    """``(b - a) / |a|``; ``inf`` if only ``a`` is zero, 0 if both are."""
    if a == b:
        return 0.0
    if a == 0 or not math.isfinite(a):
        return math.inf
    return (b - a) / abs(a)


def merge_results(
    results: Sequence[BenchResult],
    labels: Sequence[str],
    *,
    series: Sequence[str] | None = None,
    delta: str = "none",
    references: Sequence[int | None] | None = None,
) -> BenchResult:
    """Overlay ``results``; with ``delta`` add the Δ curves of every result against its
    reference (``references[k]``, default the first result) as extra plot groups and, in every
    case, the Δ of every common scalar."""
    if delta not in DELTA_MODES:
        raise ValueError(f"delta must be one of {', '.join(DELTA_MODES)}")
    out = overlay(results, labels, series)
    refs = list(references) if references is not None else [0] * len(results)
    pairs = [(k, r) for k, r in enumerate(refs) if r is not None and r != k]
    single = len(pairs) == 1
    for k, r in pairs:
        a, b, lab = results[k], results[r], labels[k]
        ser = series[k] if series is not None else ""
        if delta != "none":
            rel = delta == "relative"
            for ca, d in _deltas(a, b, rel):
                out.curves.append(
                    _delta_curve(
                        ca,
                        d,
                        rel,
                        label=f"{lab}: Δ {ca.label}",
                        variant=lab,
                        series=ser,
                        family=f"{lab}, {ca.family}" if ca.family else lab,
                    )
                )
        for name, sb in b.scalars.items():
            sa = a.scalars.get(name)
            if sa is None:
                continue
            change = 100.0 * relative_change(sb.value, sa.value)
            out.add_scalar(
                f"Δ {name}" if single else f"{lab}: Δ {name}",
                sa.value - sb.value,
                sb.unit,
                f"{lab} − {labels[r]}" + (f" ({change:+.3g} %)" if math.isfinite(change) else ""),
                sa.valid and sb.valid,
            )
    return out


def merge(runs: Sequence[Run], cmp: Comparison) -> BenchResult:
    """One result of the runs of ``cmp`` (see :func:`merge_results`); notes say what was
    compared, how and what did not carry over."""
    ok = [r for r in runs if r.result is not None]
    problems = [r.error for r in runs if r.error]
    notes = [n for r in runs for n in r.notes]
    if not ok:
        raise ValueError("; ".join(problems) or "nothing to compare")
    if len(ok) == 1:  # nothing to overlay: the plain result, and why the others are missing
        res = ok[0].result
        assert res is not None
        return dataclasses.replace(res, notes=[*problems, *notes, *res.notes])
    subjects = sorted({r.subject for r in ok})
    two_d = len(subjects) > 1 and bool(cmp.sweep)
    ref_subject = cmp.reference if cmp.reference in subjects else subjects[0]
    refs: list[int | None] = []
    for r in ok:
        if len(subjects) > 1:
            same = [k for k, o in enumerate(ok) if o.subject == ref_subject]
            match = [k for k in same if ok[k].condition == r.condition]
            refs.append(match[0] if match else None)
        else:
            refs.append(0)
    out = merge_results(
        [r.result for r in ok if r.result is not None],
        [r.label for r in ok],
        series=[r.condition if two_d else "" for r in ok],
        delta=cmp.delta,
        references=refs,
    )
    head = [f"compared: {' / '.join(r.label for r in ok)}"]
    if len(subjects) > 1:
        head.append(f"linked: {cmp.link.describe()}")
        if cmp.delta != "none":
            head.append(f"Δ against {next(r.label for r in ok if r.subject == ref_subject)}")
    elif cmp.link.normalise:
        head.append("normalised to unit size")
    for r in ok:
        if len(subjects) > 1 and r.condition == ok[0].condition:
            head.append(f"{r.label} = {r.folder}: {r.device} ({Path(r.library).name}, {r.corner})")
    out.notes = [*head, *problems, *notes, *out.notes]
    out.provenance["comparison"] = {
        "runs": [r.label for r in ok],
        "devices": [f"{r.folder}: {r.device}" for r in ok],
        "link": dataclasses.asdict(cmp.link),
        "delta": cmp.delta,
    }
    return out


def run_comparison(
    ws: Workspace,
    sel: Selection,
    cmp: Comparison,
    bench_id: str,
    settings: dict[str, Any] | None = None,
    *,
    cache: MutableMapping[str, BenchResult] | None = None,
    cancel: Any = None,
    progress: Progress | None = None,
) -> BenchResult:
    """Run ``bench_id`` for every subject and sweep value of ``cmp`` and merge the results."""
    runs = run_all(ws, sel, cmp, bench_id, settings, cache=cache, cancel=cancel, progress=progress)
    return merge(runs, cmp)


def single_workspace(
    session: Session,
    device: str,
    params: Mapping[str, float] | None = None,
    temperature: float = 27.0,
    name: str = "pdk",
) -> tuple[Workspace, Selection]:
    """A workspace with the one library of ``session`` and the selection of ``device`` in it
    (scripts and tests that start from a session)."""
    folder = PdkFolder.from_sessions(session.entry.path.parent, [session], name)
    ws = Workspace({name: folder})
    key = next(iter(folder.sessions))
    return ws, Selection(name, key, device, session.corner, dict(params or {}), temperature)


# --- pinned curves ---------------------------------------------------------------------------
@dataclass
class Pinboard:
    """Curves the user pinned; they survive changes of device, settings and PDK folder."""

    pinned: list[tuple[str, Curve]] = field(default_factory=list)

    def pin(self, result: BenchResult, tag: str) -> int:
        """Pin every curve of ``result`` under the label prefix ``tag``; returns their number."""
        for c in result.curves:
            self.pinned.append((result.bench_id, _tag(c, tag)))
        return len(result.curves)

    def clear(self) -> None:
        self.pinned.clear()

    def for_bench(self, bench_id: str) -> list[Curve]:
        return [c for b, c in self.pinned if b == bench_id]

    def __len__(self) -> int:
        return len(self.pinned)


__all__ = [
    "BIAS_LINKS",
    "DELTA_MODES",
    "GEOMETRY_LINKS",
    "MAX_RUNS",
    "MODEL_ALTERNATIVES",
    "PRESETS",
    "Comparison",
    "Condition",
    "Link",
    "Pinboard",
    "Run",
    "Selection",
    "Subject",
    "accepted_params",
    "alternative_models",
    "corner_sweep",
    "difference",
    "max_difference",
    "merge",
    "merge_results",
    "normalise",
    "overlay",
    "parameter_sweep",
    "preset_sweep",
    "relative_change",
    "resolve",
    "run_all",
    "run_comparison",
    "single_workspace",
    "subject_labels",
    "subject_params",
    "subject_target",
    "temperature_sweep",
    "transfer_geometry",
    "unit_size",
]
