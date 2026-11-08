# SPDX-License-Identifier: GPL-3.0-or-later
# PyInstaller spec: ``uv run pyinstaller packaging/pdkinspector.spec`` (or tools/package.py).
# One folder with pdkinspector.exe (console, CLI and --selftest) and pdkinspector-gui.exe.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

ROOT = Path(SPECPATH).parent
datas = collect_data_files("pdkinspector")  # rule/bench YAML, hints, self-test data
datas += [(str(f), "models/osdi/win_x64") for f in (ROOT / "models/osdi/win_x64").glob("*.osdi")]
manifest = ROOT / "models/osdi/manifest.json"
if manifest.exists():
    datas.append((str(manifest), "models/osdi"))

EXCLUDES = [
    "tkinter", "pytest", "IPython", "jupyter", "notebook", "PIL.ImageTk",
    "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick",
    "PySide6.QtQml", "PySide6.QtQuick", "PySide6.Qt3DCore", "PySide6.QtMultimedia",
    "PySide6.QtBluetooth", "PySide6.QtSql", "PySide6.QtTest", "PySide6.QtPdf",
    "matplotlib.tests", "scipy.tests", "numpy.tests",
]  # fmt: skip

# matplotlib loads its writers by name (SVG/PNG plots, reports): PyInstaller cannot see that
HIDDEN = ["matplotlib.backends.backend_svg", "matplotlib.backends.backend_agg"]

a_cli = Analysis([str(ROOT / "packaging/launch_cli.py")], pathex=[str(ROOT / "src")],
                 datas=datas, excludes=EXCLUDES, hiddenimports=HIDDEN)
a_gui = Analysis([str(ROOT / "packaging/launch_gui.py")], pathex=[str(ROOT / "src")],
                 datas=datas, excludes=EXCLUDES, hiddenimports=HIDDEN)
MERGE((a_cli, "launch_cli", "pdkinspector"), (a_gui, "launch_gui", "pdkinspector-gui"))
pyz_cli, pyz_gui = PYZ(a_cli.pure), PYZ(a_gui.pure)
exe_cli = EXE(pyz_cli, a_cli.scripts, [], exclude_binaries=True, name="pdkinspector", console=True)
exe_gui = EXE(pyz_gui, a_gui.scripts, [], exclude_binaries=True, name="pdkinspector-gui",
              console=False)
coll = COLLECT(exe_cli, a_cli.binaries, a_cli.datas, exe_gui, a_gui.binaries, a_gui.datas,
               strip=False, upx=False, name="pdkinspector")
