# SPDX-License-Identifier: GPL-3.0-or-later
"""Run commands inside the pinned IIC-OSIC-TOOLS reference image."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
IMAGE = "hpretl/iic-osic-tools:2026.10"


def run_in_container(
    script: str, workdir: Path, timeout: float = 3600.0, image: str = IMAGE
) -> subprocess.CompletedProcess[str]:
    """Run a bash script in the container with the repository mounted at /work.

    ``workdir`` must lie inside the repository; it becomes the working directory.
    """
    rel = workdir.resolve().relative_to(REPO).as_posix()
    cmd = [
        "docker",
        "run",
        "--rm",
        "-v",
        f"{REPO.as_posix()}:/work",
        "-w",
        f"/work/{rel}",
        "--entrypoint",
        "bash",
        image,
        "-lc",
        script,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)


def tool_versions() -> dict[str, str]:
    script = (
        "echo vacask=$(vacask --version 2>&1 | head -1); "
        "echo ngspice=$(ngspice -v 2>&1 | grep -o 'ngspice-[0-9]*' | head -1); "
        "echo xyce=$(Xyce -v 2>&1 | head -1); "
        "echo openvaf=$(openvaf-r --version 2>&1 | head -1)"
    )
    res = run_in_container(script, REPO)
    out = {}
    for line in res.stdout.splitlines():
        if "=" in line and not line.startswith("["):
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip()
    return out


def quote(s: str) -> str:
    return shlex.quote(s)
