# SPDX-License-Identifier: GPL-3.0-or-later
"""Comparison of bench results (FR-CMP-01…03): corners, temperatures, geometries, alternative
compact models of the same device, difference plots and pinned curves.

``run_variants`` runs one bench for several variants of a device and ``overlay`` merges the
results into one :class:`BenchResult` whose curves carry the variant name as family, so that the
ordinary plot code draws one legend entry per variant. ``difference`` interpolates two results of
the same bench onto a common grid. Pinned curves are plain :class:`Curve` objects that the GUI
keeps while the device, PDK folder or settings change.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .results import BenchResult, Curve
from .session import DeviceUnderTest, Session
from .testbench import get_bench


@dataclass(frozen=True)
class Variant:
    """One member of a comparison; ``None`` fields keep the base value of the device."""

    label: str
    corner: str | None = None
    temperature: float | None = None
    params: Mapping[str, float] = field(default_factory=dict)
    #: replace compact-model libraries, ``{"psp103": "psp103_nqs"}`` (:func:`alternative_models`)
    osdi_map: Mapping[str, str] = field(default_factory=dict)
    #: model parameters set on the compact model after the library swap (e.g. ``swnqs`` of PSP103)
    model_params: Mapping[str, float] = field(default_factory=dict)
    #: another device instead of the compared one (e.g. a HICUM device next to a VBIC device),
    #: optionally from another library; of the base instance parameters it gets those it has
    device: str | None = None
    session: Session | None = None


#: alternative compiled models of the same device (v1: PSP quasi-static vs. NQS, VBIC 4T vs. 5T)
MODEL_ALTERNATIVES: dict[str, tuple[tuple[str, str, Mapping[str, float]], ...]] = {
    # the NQS library models non-quasi-static charge only if SWNQS > 0 (5 collocation points)
    "psp103": (("psp103_nqs", "PSP103 non-quasi-static", {"swnqs": 5.0}),),
    "psp103_nqs": (("psp103", "PSP103 quasi-static", {}),),
    "vbic_1p3_5t": (("vbic_1p3_4t", "VBIC 4-terminal", {}),),
    "vbic_1p3_4t": (("vbic_1p3_5t", "VBIC 5-terminal", {}),),
}


def alternative_models(dut: DeviceUnderTest) -> list[Variant]:
    """Variants of ``dut`` with another compiled model; empty if there is none."""
    from .netlist.modelmap import binding_for

    out: dict[str, Variant] = {}
    for el in dut.flat.elements:
        binding, _ = binding_for(el)
        if binding is None:
            continue
        for stem, label, params in MODEL_ALTERNATIVES.get(binding.osdi, ()):
            out.setdefault(
                stem, Variant(label, osdi_map={binding.osdi: stem}, model_params=dict(params))
            )
    return list(out.values())


def instantiate_variant(
    session: Session,
    device: str,
    base_params: Mapping[str, float],
    base_temperature: float,
    variant: Variant,
) -> DeviceUnderTest:
    """The device of ``variant``: corner, temperature, instance parameters, model libraries."""
    if variant.session is not None:
        session = variant.session
    sess = (
        session
        if variant.corner in (None, session.corner)
        else session.with_corner(str(variant.corner))
    )
    params = {**base_params, **variant.params}
    if variant.device is not None and variant.device != device:
        known = sess.catalog.devices[variant.device].params
        params = {k: v for k, v in base_params.items() if k in known} | dict(variant.params)
    dut = sess.instantiate(
        variant.device or device,
        params,
        temperature=base_temperature if variant.temperature is None else variant.temperature,
    )
    if variant.osdi_map:
        from .netlist.modelmap import CircuitBuilder

        dut = dataclasses.replace(
            dut, builder=CircuitBuilder(dut.builder.osdi_dir, osdi_map=dict(variant.osdi_map))
        )
    if variant.model_params:
        from .effects.engine import primary_view
        from .effects.prove import with_parameters

        view = primary_view(dut)
        if view is not None:
            dut = with_parameters(dut, view, variant.model_params)
    return dut


def run_variants(
    session: Session,
    device: str,
    bench_id: str,
    variants: Sequence[Variant],
    *,
    base_params: Mapping[str, float] | None = None,
    base_temperature: float = 27.0,
    settings: dict[str, Any] | None = None,
    progress: Callable[[float, str], None] | None = None,
) -> list[BenchResult]:
    """Run ``bench_id`` once per variant."""
    out: list[BenchResult] = []
    for k, v in enumerate(variants):
        if progress is not None:
            progress(k / max(len(variants), 1), v.label)
        dut = instantiate_variant(session, device, base_params or {}, base_temperature, v)
        res = get_bench(bench_id).run(dut, settings)
        res.provenance["variant"] = v.label
        out.append(res)
    return out


def device_variants(
    sessions: Sequence[Session], device_class: str, exclude: tuple[Session, str] | None = None
) -> list[Variant]:
    """Every listed device of ``device_class`` in ``sessions`` as a variant (FR-CMP-02: compare a
    device with another one, e.g. VBIC against HICUM); labels carry the library when needed."""
    found = [
        (s, d.name)
        for s in sessions
        for d in s.catalog.listed()
        if d.device_class == device_class and (exclude is None or (s, d.name) != exclude)
    ]
    names = [n for _, n in found]
    out: list[Variant] = []
    for s, n in found:
        label = n if names.count(n) == 1 else f"{n} ({s.entry.path.name})"
        out.append(Variant(label, device=n, session=s))
    return out


def corner_variants(session: Session, device: str) -> list[Variant]:
    return [Variant(c, corner=c) for c in session.corners_of(device)]


def temperature_variants(temperatures: Sequence[float]) -> list[Variant]:
    return [Variant(f"{t:g} °C", temperature=float(t)) for t in temperatures]


def parameter_variants(name: str, values: Sequence[float]) -> list[Variant]:
    """Variants that differ in one instance parameter (e.g. ``w`` or ``l``)."""
    return [Variant(f"{name} = {v:.4g}", params={name: float(v)}) for v in values]


def geometry_variants(session: Session, device: str) -> list[Variant]:
    """The minimum / typical / large presets of the session for the device."""
    presets = session.geometry_presets(device)
    return [
        Variant(
            label + " (" + ", ".join(f"{k} = {v:.4g}" for k, v in p.items()) + ")", params=dict(p)
        )
        for label, p in presets.items()
        if p
    ]


# --- merging and differences ----------------------------------------------------------------------
def _tag(curve: Curve, variant: str) -> Curve:
    """``curve`` as a member of ``variant`` (a nested tag keeps the inner one in the variant)."""
    family = f"{variant}, {curve.family}" if curve.family else variant
    inner = f"{variant}: {curve.variant}" if curve.variant else variant
    return dataclasses.replace(
        curve, label=f"{variant}: {curve.label}", family=family, variant=inner
    )


def overlay(results: Sequence[BenchResult], labels: Sequence[str]) -> BenchResult:
    """One result with the curves of all ``results``, tagged by ``labels``.

    Scalars are renamed ``<label>: <name>``; the provenance of the first result is kept and
    the labels recorded, so the caption of the plot stays honest.
    """
    if not results:
        raise ValueError("nothing to overlay")
    first = results[0]
    out = BenchResult(
        first.bench_id, f"{first.title}: {' / '.join(labels)}", settings=first.settings
    )
    out.provenance = {**first.provenance, "overlay": list(labels)}
    for res, lab in zip(results, labels, strict=True):
        out.curves += [_tag(c, lab) for c in res.curves]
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


def difference(
    a: BenchResult, b: BenchResult, *, relative: bool = False, labels: tuple[str, str] = ("A", "B")
) -> BenchResult:
    """``a - b`` for every curve label present in both (``b`` is interpolated onto ``a``'s x).

    With ``relative`` the result is ``(a - b) / |b|`` in percent. Curves outside the common x
    range are NaN there.
    """
    if a.bench_id != b.bench_id:
        raise ValueError(f"different benches: {a.bench_id} / {b.bench_id}")
    out = BenchResult(a.bench_id, f"{a.title}: {labels[0]} - {labels[1]}", settings=a.settings)
    out.provenance = {**a.provenance, "difference": list(labels)}
    by_label = {c.label: c for c in b.curves}
    for ca in a.curves:
        cb = by_label.get(ca.label)
        if cb is None:
            continue
        ya = np.asarray(ca.y, float)
        yb = _interp(np.asarray(ca.x, float), cb)
        with np.errstate(divide="ignore", invalid="ignore"):
            d = 100.0 * (ya - yb) / np.abs(yb) if relative else ya - yb
        out.curves.append(
            dataclasses.replace(
                ca,
                label=f"{ca.label} ({labels[0]} - {labels[1]})",
                y=d,
                y_label=f"Δ {ca.y_label}" + (" [%]" if relative else ""),
                y_unit="%" if relative else ca.y_unit,
                group=f"Δ {ca.group or ca.y_label or ca.label}",
                log_y=False,
            )
        )
    if not out.curves:
        raise ValueError("the two results have no curve in common")
    return out


def max_difference(a: BenchResult, b: BenchResult) -> dict[str, float]:
    """Largest relative difference (in % of the largest magnitude of the curve) per curve label."""
    diff = difference(a, b)
    ref = {c.label: c for c in a.curves}
    out: dict[str, float] = {}
    for c in diff.curves:
        base = ref[c.label.split(" (")[0]]
        scale = float(np.nanmax(np.abs(base.y))) or 1.0
        out[base.label] = float(100.0 * np.nanmax(np.abs(c.y)) / scale)
    return out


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
