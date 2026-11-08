# SPDX-License-Identifier: GPL-3.0-or-later
"""``pdkinspector --selftest`` (VER-PKG-01) runs from the repository as well."""

from __future__ import annotations

import pytest

from pdkinspector import selftest
from pdkinspector.cli import main


def test_selftest_passes() -> None:
    lines: list[str] = []
    outcomes = selftest.run(lines.append)
    failed = [o for o in outcomes if not o.ok]
    assert not failed, [f"{o.name}: {o.detail}" for o in failed]
    assert len(outcomes) == len(selftest.CHECKS)
    assert lines[-1] == "self-test PASSED"


def test_selftest_flag_and_subcommand(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--selftest"]) == 0
    assert "self-test PASSED" in capsys.readouterr().out
    assert main(["selftest"]) == 0


def test_selftest_reports_a_failing_check(monkeypatch: pytest.MonkeyPatch) -> None:
    def broken() -> str:
        raise AssertionError("boom")

    monkeypatch.setattr(selftest, "CHECKS", [("broken", broken, False)])
    lines: list[str] = []
    (out,) = selftest.run(lines.append)
    assert not out.ok and "boom" in out.detail
    assert lines[-1].startswith("self-test FAILED")
