# SPDX-License-Identifier: GPL-3.0-or-later
"""Test benches: predefined characterisations per device class (SPEC 4.5, FR-ANA)."""

from __future__ import annotations

from .framework import REGISTRY, TestBench, benches_for, get_bench

# importing the modules registers their benches
from . import active as _active  # noqa: F401  isort: skip
from . import passive as _passive  # noqa: F401  isort: skip
from . import noise as _noise  # noqa: F401  isort: skip
from . import linearity as _linearity  # noqa: F401  isort: skip

__all__ = ["REGISTRY", "TestBench", "benches_for", "get_bench"]
