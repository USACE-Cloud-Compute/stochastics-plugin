"""Regenerate ``constraints/linux-py312.txt`` from the image's builder stage (cc-standards STD-DEP-001).

The image installs its direct dependencies at exact versions (``pyproject.toml``) and every transitive dependency
at the versions this file pins. Regenerate it after changing a dependency or the base image:

    docker build --build-context rmcnumerics=... --build-context stochastics=build/stochastics-src \
                 --target builder -t stochastics-plugin-builder .
    python scripts/freeze_constraints.py

The packages installed from local sources or a pinned commit (rmc-numerics, hydrostochastics, cc-py-sdk, the
plugin itself) are pinned where they are installed, not here.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "constraints" / "linux-py312.txt"
LOCAL = ("rmc-numerics", "rmc_numerics", "hydrostochastics", "cc_py_sdk", "cc-py-sdk", "stochastics-plugin",
         "stochastics_plugin")
HEADER = """\
# Transitive pins of the stochastics-plugin image (python:3.12-slim, linux/amd64).
# Written by scripts/freeze_constraints.py from the builder stage; do not edit by hand.
# rmc-numerics, hydrostochastics, cc_py_sdk and the plugin are pinned where they are installed.
"""


def main(image: str = "stochastics-plugin-builder") -> int:
    """Write the constraints file from ``pip freeze`` in the builder image."""
    frozen = subprocess.run(["docker", "run", "--rm", "--entrypoint", "pip", image, "freeze", "--all"],
                            check=True, capture_output=True, text=True).stdout
    lines = sorted({line.strip() for line in frozen.splitlines()
                    if line.strip() and "@" not in line and not line.split("==")[0].strip().lower().startswith(LOCAL)},
                   key=str.lower)
    lines = [line for line in lines if line.split("==")[0].lower() not in ("pip", "setuptools", "wheel")]
    TARGET.write_text(HEADER + "\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    print(f"Wrote {len(lines)} pins to {TARGET}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:]))
