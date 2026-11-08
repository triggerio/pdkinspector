# SPDX-License-Identifier: GPL-3.0-or-later
"""OSDI loader: ABI, parameter access, analytic devices, Jacobian consistency (VER-OSDI-02/04)."""

from __future__ import annotations

import ctypes
import json

import numpy as np
import pytest

from pdkinspector.core.analysis.device_op import solve_device
from pdkinspector.core.osdi import abi
from pdkinspector.core.osdi.instance import SimParams
from pdkinspector.core.osdi.library import OsdiError, OsdiLibrary, ParamKind, ParamType

from ..conftest import GOLDEN, OSDI_DIR, osdi_path

ALL_LIBS = sorted(p.stem for p in OSDI_DIR.glob("*.osdi"))
K_B = 1.3806503e-23  # Boltzmann constant as in OpenVAF's constants.vams (P_K)
Q_E = 1.602176462e-19  # P_Q in constants.vams


@pytest.mark.parametrize("name", ALL_LIBS)
def test_library_loads(name: str) -> None:
    lib = OsdiLibrary.load(osdi_path(name))
    assert lib.version == (abi.OSDI_VERSION_MAJOR, abi.OSDI_VERSION_MINOR)
    assert ctypes.sizeof(abi.OsdiDescriptor) == 368
    dev = lib.device()
    assert dev.num_terminals >= 2
    assert dev.params[0].name == "$mfactor"
    for e in dev.jacobian:
        assert 0 <= e.row < dev.num_nodes and 0 <= e.col < dev.num_nodes


@pytest.mark.parametrize("name", ALL_LIBS)
def test_parameter_roundtrip(name: str) -> None:
    """VER-OSDI-04: written parameter values read back unchanged."""
    dev = OsdiLibrary.load(osdi_path(name)).device()
    model = dev.new_model()
    rng = np.random.default_rng(0)
    for p in dev.params:
        if p.kind is not ParamKind.MODEL or p.length:
            continue
        if p.type is ParamType.REAL:
            v: float | int | str = float(rng.uniform(0.1, 2.0))
        elif p.type is ParamType.INT:
            v = int(rng.integers(0, 2))
        else:
            v = "abc"
        model.set_param(p.name, v)
        assert model.get_param(p.name) == v
        assert model.is_given(p.name)


def test_unknown_parameter() -> None:
    dev = OsdiLibrary.load(osdi_path("test_poly_g")).device()
    with pytest.raises(OsdiError):
        dev.new_model({"nonexistent": 1.0})


def test_parameter_case_insensitive() -> None:
    dev = OsdiLibrary.load(osdi_path("psp103")).device()
    m = dev.new_model({"type": -1})
    assert m.get_param("TYPE") == -1


def test_poly_g_exact() -> None:
    dev = OsdiLibrary.load(osdi_path("test_poly_g")).device()
    a1, a2, a3 = 1e-3, 2e-3, 3e-3
    inst = dev.new_model({"a1": a1, "a2": a2, "a3": a3}).new_instance()
    for v in (-0.7, 0.0, 0.3, 1.1):
        inst.eval([v + 0.2, 0.2])
        f = inst.residual_resist()
        G = inst.jacobian_resist()
        i = a1 * v + a2 * v**2 + a3 * v**3
        g = a1 + 2 * a2 * v + 3 * a3 * v**2
        np.testing.assert_allclose(f, [i, -i], rtol=1e-15, atol=1e-18)
        np.testing.assert_allclose(G, [[g, -g], [-g, g]], rtol=1e-15)


def test_poly_q_exact() -> None:
    dev = OsdiLibrary.load(osdi_path("test_poly_q")).device()
    c1, c2, c3 = 1e-12, 3e-12, -2e-12
    inst = dev.new_model({"c1": c1, "c2": c2, "c3": c3}).new_instance()
    v = 0.4
    inst.eval([v, 0.0], inst.AC_FLAGS)
    q = c1 * v + c2 * v**2 + c3 * v**3
    c = c1 + 2 * c2 * v + 3 * c3 * v**2
    np.testing.assert_allclose(inst.residual_react(), [q, -q], rtol=1e-15)
    np.testing.assert_allclose(inst.jacobian_react(), [[c, -c], [-c, c]], rtol=1e-15)
    assert np.all(inst.jacobian_resist() == 0)


@pytest.mark.parametrize("temp_c", [-40.0, 27.0, 125.0])
def test_noisy_r_thermal_noise(temp_c: float) -> None:
    """VER-UNIT-NOISE-01 at device level: each half of R has PSD 4kT/(R/2)."""
    dev = OsdiLibrary.load(osdi_path("test_noisy_r")).device()
    r = 1e3
    inst = dev.new_model({"r": r}).new_instance(temperature=273.15 + temp_c)
    assert inst.unknown_names == ["p", "n", "mid"]
    inst.eval([0.3, 0.0, 0.15], inst.NOISE_FLAGS)
    psd = inst.noise_psd(1e3)
    np.testing.assert_allclose(psd, 4 * K_B * (273.15 + temp_c) / (r / 2), rtol=1e-12)
    # sources between p-mid and mid-n
    assert inst.noise_nodes.tolist() == [[0, 2], [2, 1]]


def test_exp_diode_shot_and_flicker() -> None:
    """VER-UNIT-NOISE-03 at device level: 2qI + kf*I^af/f."""
    dev = OsdiLibrary.load(osdi_path("test_exp_diode")).device()
    is_, vt, kf, af = 1e-15, 0.025, 1e-12, 1.2
    inst = dev.new_model({"is": is_, "vt": vt, "kf": kf, "af": af}).new_instance()
    v = 0.6
    inst.eval([v, 0.0], inst.NOISE_FLAGS)
    i = is_ * (np.exp(v / vt) - 1)
    np.testing.assert_allclose(inst.residual_resist()[0], i, rtol=1e-14)
    for f in (1.0, 1e3, 1e6):
        psd = dict(zip([s.name for s in dev.noise_sources], inst.noise_psd(f), strict=True))
        np.testing.assert_allclose(psd["shot"], 2 * Q_E * i, rtol=1e-12)
        np.testing.assert_allclose(psd["flicker"], kf * i**af / f, rtol=1e-12)


def test_opvars_and_messages() -> None:
    dev = OsdiLibrary.load(osdi_path("psp103")).device()
    inst = dev.new_model({"TYPE": 1}).new_instance({"L": 1e-6, "W": 1e-6})
    op = solve_device(inst, [0.8, 0.9, 0.0, 0.0])
    ids = float(op.opvars["ids"])
    assert ids > 0
    # drain current = channel current + small junction/gate terms (none significant here)
    assert abs(op.i_terminals[0] - ids) < 1e-6 * abs(ids)
    assert isinstance(inst.messages, list)


def test_out_of_bounds_parameter_reported() -> None:
    dev = OsdiLibrary.load(osdi_path("test_exp_diode")).device()
    model = dev.new_model({"is": -1.0})  # range (0:inf)
    with pytest.raises(OsdiError, match="out of bounds"):
        model.setup(SimParams())


# --- VER-OSDI-02: Jacobians vs. finite differences ------------------------------------------
JAC_CASES = sorted(p.name for p in (GOLDEN / "osdi_single").iterdir() if (p / "meta.json").exists())

# Columns excluded from the finite-difference check (DISC-003): PSP builds correlated gate/drain
# noise through the noise-only branch NOII. The compiled residual omits the term
# migid*I(NOII) (I(NOII) is zero at every DC point) while the Jacobian keeps it for the noise
# analysis. Harmless for DC/AC; noise agrees with VACASK (test_osdi_noise_vs_vacask).
# HICUM/L2 likewise: the noise-only nodes n1/n2 of the correlated shot noise get
# I(n) <+ V(n) inside the noise block; the Jacobian has the 1 S entry, the DC residual does not
# (the nodes stay at 0 V either way).
FD_SKIP_COLUMNS = {
    "PSP103VA": {"flow(NOII)"},
    "PSPNQS103VA": {"flow(NOII)"},
    "hicumL2va": {"n1", "n2"},
}


def _fd_jacobian(inst, x, flags, which, h_scale):  # type: ignore[no-untyped-def]
    """Central differences with one Richardson step: D = (4 D(h/2) - D(h)) / 3."""
    n = len(x)
    out = np.zeros((n, n))

    def resid(xx):  # type: ignore[no-untyped-def]
        inst.eval(xx, flags)
        return inst.residual_resist() if which == "resist" else inst.residual_react()

    for j in range(n):
        h = h_scale[j]
        d = []
        for hh in (h, h / 2):
            xp = x.copy()
            xp[j] += hh
            xm = x.copy()
            xm[j] -= hh
            d.append((resid(xp) - resid(xm)) / (2 * hh))
        out[:, j] = (4 * d[1] - d[0]) / 3
    return out


@pytest.mark.parametrize("name", JAC_CASES)
def test_jacobian_vs_finite_differences(name: str) -> None:
    meta = json.loads((GOLDEN / "osdi_single" / name / "meta.json").read_text())
    data = np.load(GOLDEN / "osdi_single" / name / "vacask.npz")
    case = meta["case"]
    dev = OsdiLibrary.load(osdi_path(case["lib"])).device()
    inst = dev.new_model(case["model"]).new_instance(
        case["instance"], temperature=300.15, connected_terminals=len(case["terminals"])
    )
    worst = 0.0
    for k in range(0, data["v"].shape[0], 5):  # 10 points per case
        op = solve_device(inst, data["v"][k])
        x = op.x
        scale = np.where(np.array(inst.unknown_is_flow), 1e-6, 1.0)
        # 1 mV-class steps: Richardson removes the O(h^2) truncation error, while smaller steps
        # would expose model-internal numerical noise (PSP: ~1e-10 relative in sub-threshold)
        h = 1e-3 * np.maximum(np.abs(x), scale)
        for which, flags in (("resist", inst.DC_FLAGS), ("react", inst.AC_FLAGS)):
            inst.eval(x, flags)
            J = inst.jacobian_resist() if which == "resist" else inst.jacobian_react()
            fd = _fd_jacobian(inst, x, flags, which, h)
            skip = FD_SKIP_COLUMNS.get(dev.name, set())
            keep = np.array([nm not in skip for nm in inst.unknown_names])
            J, fd = J[:, keep], fd[:, keep]
            # absolute floor: conductances below 1e-15 S / capacitances below 1e-27 F are noise
            floor = 1e-15 if which == "resist" else 1e-27
            rowmax = np.abs(J).max(axis=1, keepdims=True)
            rows = rowmax[:, 0] > 0
            rel = np.abs(fd - J)[rows] / (rowmax[rows] + floor)
            worst = max(worst, float(rel.max(initial=0.0)))
            assert rel.max(initial=0.0) < 1e-4, (
                k,
                which,
                np.unravel_index(rel.argmax(), rel.shape),
            )
    print(f"{name}: worst row-relative Jacobian error {worst:.1e}")
