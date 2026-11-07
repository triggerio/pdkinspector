# SPDX-License-Identifier: GPL-3.0-or-later
"""User overrides of classification and terminal roles, stored per PDK (FR-CAT-03).

The sidecar file ``pdkinspector_overrides.yaml`` lives in the scanned root folder::

    devices:
      sg13_lv_nmos:
        class: mos            # optional
        roles: {d: d, g: g, s: s, b: b}     # optional, port -> role
        hidden: false         # optional

pdkInspector only reads PDK files; the sidecar is the one file it may create, and only on request.
"""

from __future__ import annotations

from pathlib import Path

import yaml

from .catalog import Catalog

SIDECAR_NAME = "pdkinspector_overrides.yaml"
CLASSES = frozenset({"mos", "bjt", "resistor", "capacitor", "diode", "other"})


def sidecar_path(root: Path) -> Path:
    return root / SIDECAR_NAME


def load_overrides(root: Path) -> dict[str, dict[str, object]]:
    path = sidecar_path(root)
    if not path.is_file():
        return {}
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    devices = raw.get("devices", {})
    if not isinstance(devices, dict):
        raise ValueError(f"{path}: 'devices' must be a mapping")
    return {str(k).lower(): dict(v or {}) for k, v in devices.items()}


def save_override(root: Path, device: str, **fields: object) -> Path:
    """Add or update the override of ``device`` (``class``, ``roles``, ``hidden``)."""
    path = sidecar_path(root)
    data: dict[str, dict[str, dict[str, object]]] = {"devices": {}}
    if path.is_file():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or data
        data.setdefault("devices", {})
    entry = data["devices"].setdefault(device.lower(), {})
    entry.update({k: v for k, v in fields.items() if v is not None})
    path.write_text(yaml.safe_dump(data, sort_keys=True), encoding="utf-8", newline="\n")
    return path


def apply_overrides(cat: Catalog, overrides: dict[str, dict[str, object]]) -> list[str]:
    """Apply overrides to ``cat``; returns messages about entries that do not fit."""
    problems: list[str] = []
    for name, ov in overrides.items():
        dev = cat.devices.get(name)
        if dev is None:
            problems.append(f"override for unknown device {name!r}")
            continue
        cls = ov.get("class")
        if cls is not None:
            if cls not in CLASSES:
                problems.append(f"{name}: unknown class {cls!r}")
            else:
                dev.device_class, dev.class_source = str(cls), "override"
        roles = ov.get("roles")
        if roles is not None:
            if not isinstance(roles, dict) or set(roles) - set(dev.ports):
                problems.append(f"{name}: roles must map ports {list(dev.ports)}")
            else:
                dev.roles = {p: str(roles.get(p, dev.roles.get(p, "aux"))) for p in dev.ports}
                dev.roles_source = "override"
        if ov.get("hidden"):
            dev.hidden = True
    return problems
