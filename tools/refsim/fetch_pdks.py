# SPDX-License-Identifier: GPL-3.0-or-later
"""Copy the PDK model libraries out of the reference container into ``.pdk/`` (git-ignored).

``uv run python -m tools.refsim.fetch_pdks`` copies, with symbolic links resolved,
``libs.tech/ngspice`` of sky130A, gf180mcuD, ihp-sg13g2 and ihp-sg13cmos5l plus the model folders
that sky130 and gf180mcu reference from ``libs.ref``. The files are only read, never executed.
Used by the front-end verification (VER-PARSE-01/03/05) and ``tools/parse_pdks.py``.
"""

from __future__ import annotations

from .docker import REPO, run_in_container

SCRIPT = r"""
set -e
cd /foss/pdks
for p in sky130A gf180mcuD ihp-sg13g2 ihp-sg13cmos5l; do
  mkdir -p /work/.pdk/$p/libs.tech
  cp -rL $p/libs.tech/ngspice /work/.pdk/$p/libs.tech/
done
for d in sky130A/libs.ref/sky130_fd_pr/spice gf180mcuD/libs.ref/gf180mcu_fd_pr/spice; do
  [ -d $d ] && mkdir -p /work/.pdk/$d && cp -rL $d/. /work/.pdk/$d/
done
du -sh /work/.pdk/*
"""


def main() -> None:
    res = run_in_container(SCRIPT, REPO)
    print(res.stdout[-800:])
    if res.returncode != 0:
        raise SystemExit(res.stderr[-2000:])


if __name__ == "__main__":
    main()
