# SPDX-License-Identifier: GPL-3.0-or-later
"""Device catalogue on a synthetic PDK: FR-CAT-01…05 (VER-CAT-02 logic)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pdkinspector.cli import main as cli_main
from pdkinspector.core.catalog.catalog import Catalog, attach_corners, build_catalog
from pdkinspector.core.catalog.overrides import (
    SIDECAR_NAME,
    apply_overrides,
    load_overrides,
    save_override,
)
from pdkinspector.core.scan.layouts import detect_entries
from pdkinspector.core.scan.scanner import scan_folder

DEVICES = """\
.model nm nmos level=54 version=4.5 lmin=0.1u lmax=1u wmin=0.5u wmax=10u vth0={vt}
.model pm pmos level=54 lmin=0.1u lmax=1u wmin=0.5u wmax=10u
.model qn npn level=9
.model dj d is=1e-15
.model rm r rsh=100
.model lone nmos level=54 lmin=1u lmax=2u wmin=1u wmax=2u
.model dsolo d is=1e-14
.model bins.0 nmos level=54 lmin=0.1u lmax=0.5u wmin=1u wmax=2u
.model bins.1 nmos level=54 lmin=0.5u lmax=2u wmin=1u wmax=4u
.subckt nch d g s b
.param l=0.5u w=2u nf=1
m1 d g s b nm l={l} w={w} nf={nf}
.ends
.subckt nch_rf d g s b params: rf=0 l=0.5u w=2u
.model nm_rf nmos level=54 vth0=0.5
.if (rf == 0)
m1 d g s b nm l={l} w={w}
.else
m1 d g s b nm_rf l={l} w={w}
.endif
.ends
.subckt npn_dev c b e bn
q1 c b e si qn
rs si bn 100
dsub si bn dj
.ends
.subckt res_dev p n bn w=1u l=10u
r1 p n rm l={l} w={w}
dj1 p bn dj
dj2 n bn dj
.ends
.subckt cap_dev p n
c1 p n 10f
rleak p n 1e9
.ends
.subckt unknown_thing a b
v1 a b 1
.ends
.subckt top a b
x1 a b wrap_helper
.ends
.subckt wrap_helper a b
r1 a b 1
.ends
.subckt req d g s b w=w
m1 d g s b nm l=1u w={w}
.ends
"""
LIB = (
    ".lib tt\n.param vt=0.4\n.include 'devices.inc'\n.endl tt\n"
    ".lib ss\n.param vt=0.5\n.include 'devices.inc'\n"
    ".subckt only_ss a b\nr1 a b 5\n.ends\n.endl ss\n"
)


@pytest.fixture
def pdk(tmp_path: Path) -> Path:
    (tmp_path / "devices.inc").write_text(DEVICES, encoding="utf-8", newline="\n")
    (tmp_path / "pdk.lib").write_text(LIB, encoding="utf-8", newline="\n")
    return tmp_path


def catalog(root: Path, corner: str | None = None) -> Catalog:
    (entry,) = [e for e in detect_entries(scan_folder(root)) if e.kind == "corner-library"]
    return build_catalog(entry, corner)


def test_devices_and_helpers(pdk: Path) -> None:
    cat = catalog(pdk)
    assert cat.corner == "tt"
    listed = {d.name for d in cat.listed()}
    assert "wrap_helper" not in listed and "top" in listed  # FR-CAT-01: helpers hidden
    assert "wrap_helper" in {d.name for d in cat.listed(show_helpers=True)}
    assert cat.devices["wrap_helper"].helper
    # stand-alone model cards are devices of their own, bins collapsed, used models are not
    assert {"lone", "dsolo", "bins", "pm"} <= listed  # pm is used by no subcircuit
    assert not ({"nm", "qn", "dj", "rm"} & listed)
    assert cat.devices["bins"].kind == "model" and cat.devices["bins"].device_class == "mos"
    assert cat.devices["dsolo"].device_class == "diode"


def test_classification_from_structure(pdk: Path) -> None:
    cls = {d.name: d.device_class for d in catalog(pdk).listed()}
    assert cls["nch"] == "mos" and cls["nch_rf"] == "mos" and cls["req"] == "mos"
    assert cls["npn_dev"] == "bjt"
    assert cls["res_dev"] == "resistor"  # the wrapping diodes do not make it a diode
    assert cls["cap_dev"] == "capacitor"  # the leakage resistor does not make it a resistor
    assert cls["unknown_thing"] == "other"
    cat = catalog(pdk)
    assert cat.devices["nch"].class_source == "structure"
    assert cat.devices["unknown_thing"].class_source == "name"


def test_terminal_roles_follow_the_core_through_the_wrapper(pdk: Path) -> None:
    d = catalog(pdk).devices
    assert d["nch"].roles == {"d": "d", "g": "g", "s": "s", "b": "b"}
    # bn only reaches the transistor's substrate through a resistor and a diode
    assert d["npn_dev"].roles == {"c": "c", "b": "b", "e": "e", "bn": "s"}
    assert d["res_dev"].roles == {"p": "p", "n": "n", "bn": "b"}
    assert d["cap_dev"].roles == {"p": "p", "n": "n"}
    assert d["npn_dev"].roles_source == "structure"


def test_wrapper_and_variants(pdk: Path) -> None:
    d = catalog(pdk).devices
    assert d["npn_dev"].wrapper == {"d": 1, "r": 1}
    assert d["res_dev"].wrapper == {"d": 2}
    assert d["cap_dev"].wrapper == {"r": 1}
    assert d["nch"].wrapper == {}
    # both branches of the .if are alternatives; nm_rf is local to the subcircuit
    assert d["nch_rf"].variants == ["nm", "nm_rf"]
    assert set(d["nch_rf"].models) == {"nm", "nm_rf"}
    assert d["nch"].variants == []


def test_parameters_with_defaults(pdk: Path) -> None:
    d = catalog(pdk).devices
    p = d["nch"].params
    assert p["l"].value == pytest.approx(0.5e-6) and not p["l"].interface  # body .param
    assert p["nf"].value == 1.0 and p["w"].text == "2u"
    q = d["nch_rf"].params
    assert q["rf"].interface and q["rf"].value == 0.0 and q["l"].interface
    r = d["req"].params
    assert r["w"].interface and r["w"].value is None  # required parameter (w=w)


def test_geometry_limits(pdk: Path) -> None:
    d = catalog(pdk).devices
    g = d["nch"].geometry
    assert g is not None and g.source == "model"
    assert (g.l_min, g.l_max, g.w_min, g.w_max) == pytest.approx((0.1e-6, 1e-6, 0.5e-6, 10e-6))
    b = d["bins"].geometry
    assert b is not None and b.source == "bins"
    assert (b.l_min, b.l_max, b.w_min, b.w_max) == pytest.approx((0.1e-6, 2e-6, 1e-6, 4e-6))
    assert d["cap_dev"].geometry is None


def test_corner_dependent_values_and_corner_index(pdk: Path) -> None:
    tt, ss = catalog(pdk, "tt"), catalog(pdk, "ss")
    assert "only_ss" not in tt.devices and "only_ss" in ss.devices
    assert tt.devices["nch"].models == ["nm"]
    attach_corners(tt)
    assert tt.devices["nch"].corners == ["tt", "ss"]
    attach_corners(ss)
    assert ss.devices["only_ss"].corners == ["ss"]


def test_overrides_sidecar(pdk: Path) -> None:
    path = save_override(pdk, "unknown_thing", **{"class": "resistor"})
    save_override(pdk, "nch", roles={"d": "s", "s": "d"}, hidden=False)
    save_override(pdk, "cap_dev", hidden=True)
    assert path.name == SIDECAR_NAME
    ov = load_overrides(pdk)
    assert ov["unknown_thing"] == {"class": "resistor"}
    cat = catalog(pdk)
    assert apply_overrides(cat, ov) == []
    assert cat.devices["unknown_thing"].device_class == "resistor"
    assert cat.devices["unknown_thing"].class_source == "override"
    assert cat.devices["nch"].roles == {"d": "s", "g": "g", "s": "d", "b": "b"}
    assert cat.devices["nch"].roles_source == "override"
    assert "cap_dev" not in {d.name for d in cat.listed()}  # hidden by the user
    bad = apply_overrides(
        cat, {"nosuch": {}, "nch": {"class": "banana"}, "res_dev": {"roles": {"zz": "p"}}}
    )
    assert len(bad) == 3
    assert load_overrides(pdk / "elsewhere") == {}


def test_groups_of_alternative_models(pdk: Path) -> None:
    groups = catalog(pdk).groups()
    assert groups["nm_rf"] == ["nch_rf"]


def test_cli_scan_and_list(pdk: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli_main(["scan", str(pdk), "--no-cache"]) == 0
    out = capsys.readouterr().out
    assert "corner-library" in out and "nominal: tt" in out
    assert cli_main(["list", str(pdk), "--no-cache", "--class", "bjt", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [r["name"] for r in rows] == ["npn_dev"]
    assert rows[0]["roles"]["bn"] == "s"
    assert cli_main(["list", str(pdk), "--no-cache", "--corner", "ss", "--json"]) == 0
    assert "only_ss" in {r["name"] for r in json.loads(capsys.readouterr().out)}


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (["scan", "{root}/missing"], "no such folder"),
        (["list", "{root}", "--depth", "11"], "--depth"),
        (["elaborate", "{root}/pdk.lib", "-s", "xx", "-d", "nch"], "has no section 'xx'"),
        (["elaborate", "{root}/pdk.lib", "-s", "tt", "-d", "nope"], "not a subcircuit"),
        (["elaborate", "{root}/pdk.lib", "-s", "tt", "-d", "nch", "-p", "w=1u+"], "--param"),
        (["elaborate", "{root}/pdk.lib", "-s", "tt", "-d", "nch", "-p", "w"], "NAME=VALUE"),
        (["effects", "{root}/missing.lib", "-d", "nch"], "no such file"),
        (["effects", "{root}/pdk.lib", "-s", "xx", "-d", "nch"], "has no section"),
        (["report", "{root}/pdk.lib", "-d", "nch", "--bench", "mos.nope", "-o", "x"], "mos.nope"),
    ],
)
def test_cli_rejects_bad_input(
    pdk: Path, capsys: pytest.CaptureFixture[str], args: list[str], message: str
) -> None:
    """Bad command-line values give a one-line error and exit code 2, not a traceback."""
    assert cli_main([a.format(root=pdk) for a in args]) == 2
    err = capsys.readouterr().err
    assert err.startswith("error: ") and message in err and "Traceback" not in err
