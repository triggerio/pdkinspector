# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-PDK hints (``pdk_hints/*.yaml``): knowledge that cannot be derived from the files alone.

A hint file matches entry files by regular expression on their POSIX path and may add a
preamble (files included first), nominal values of statistical switches, the name of the nominal
corner, patterns marking statistical sections and section dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import yaml

HINT_DIR = Path(__file__).parent / "pdk_hints"


@dataclass(frozen=True)
class PdkHint:
    name: str
    match: tuple[re.Pattern[str], ...]
    nominal: tuple[str, ...] = ()
    corners: tuple[str, ...] = ()  # explicit process corners (else: all but statistical)
    preamble: tuple[str, ...] = ()
    classes: dict[str, str] = field(default_factory=dict)  # device name -> class
    addons: tuple[str, ...] = ()  # per-corner device-family sections ({c} = corner)
    addon_alias: dict[str, str] = field(default_factory=dict)  # corner -> corner of the addons
    defines: dict[str, float | str] = field(default_factory=dict)
    statistical: tuple[re.Pattern[str], ...] = ()
    depends: dict[str, tuple[tuple[str, str], ...]] = field(default_factory=dict)

    def matches(self, path: Path) -> bool:
        text = path.as_posix()
        return any(p.search(text) for p in self.match)

    def is_statistical(self, section: str) -> bool:
        return any(p.search(section) for p in self.statistical)


def _load(path: Path) -> PdkHint:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    nominal = raw.get("nominal", ())
    return PdkHint(
        name=raw["name"],
        match=tuple(re.compile(p) for p in raw.get("match", ())),
        nominal=(nominal,) if isinstance(nominal, str) else tuple(nominal),
        corners=tuple(raw.get("corners", ())),
        preamble=tuple(raw.get("preamble", ())),
        classes={str(k).lower(): str(v) for k, v in raw.get("classes", {}).items()},
        addons=tuple(raw.get("addons", ())),
        addon_alias={str(k): str(v) for k, v in raw.get("addon_alias", {}).items()},
        defines=dict(raw.get("defines", {})),
        statistical=tuple(re.compile(p) for p in raw.get("statistical", ())),
        depends={
            k: tuple((str(f), str(s)) for f, s in v) for k, v in raw.get("depends", {}).items()
        },
    )


@lru_cache(maxsize=1)
def builtin_hints() -> tuple[PdkHint, ...]:
    return tuple(_load(p) for p in sorted(HINT_DIR.glob("*.yaml")))


def hint_for(path: Path, extra: tuple[PdkHint, ...] = ()) -> PdkHint | None:
    """First hint (extra ones first) whose pattern matches ``path``."""
    for h in (*extra, *builtin_hints()):
        if h.matches(path):
            return h
    return None
