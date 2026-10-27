"""Stage a reproducible hydrostochastics source tree for the plugin image and the local virtual environment.

Until hydrostochastics 0.3.0 is released, the plugin installs the package from one recorded commit of the
Stochastics repository instead of an index. This script exports exactly that commit with ``git archive`` (no
working-tree changes, no ignored files) into ``build/stochastics-src`` beside this repository and writes the full
commit identifier to ``build/stochastics-src/STOCHASTICS_COMMIT``. Only the files the package build reads are
exported (``PACKAGE_PATHS``: the project file, its readme and licence, and ``src``); the Stochastics test suite,
documentation and goldens stay out of the image. The Docker build reads the directory as the
named build context ``stochastics``:

    python scripts/stage_stochastics.py --repository <Stochastics checkout> --commit 0f7ae67
    docker build --build-context rmcnumerics=<Numerics checkout>/python/rmc-numerics \
                 --build-context stochastics=build/stochastics-src -t stochastics-plugin .

``--check`` verifies an existing staging directory against the requested commit without rewriting it.
"""

from __future__ import annotations

import argparse
import io
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

DEFAULT_COMMIT = "0f7ae676a17bc7c36761b7659f538ee15aa2ec00"
"""The Stochastics commit the plugin is built and tested against: it provides temperature grids, forced storm dates,
isopercentile normalization with the normal grid's own extent for moved storms, STAC with the engine's valid
transposition region, the signed AORC mirror, the SLAM transposition domains of stochastics.domain with LF domain
files, storms.csv centres measured from the watershed anchor, the helpers that hold the arithmetic the actions route
(the base annualizing rate, the export stamps and SHG cells, the SLAM record days and window, the storms' reach and
the .control end), the post-processor measures, Kish effective sample sizes and Beta intervals the assemble action
reports, the stormhub-6819c65 ranking profile, the Poisson synthetic years of the IID recipes, the HEC-HMS flow
series and gage files, the secondary-source apply kernels, the tail bin of the magnitude stratification, and the
recipe slices of stochastics.recipe.slices with their plan-size check, over which a cloud-compute run decided once
fans out."""

PACKAGE_PATHS: tuple[str, ...] = ("pyproject.toml", "README.md", "LICENSE", "src")
"""The paths of the commit that building the hydrostochastics distribution reads."""

COMMIT_FILE = "STOCHASTICS_COMMIT"
"""The file in the staging directory that records the full commit identifier."""

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TARGET = ROOT / "build" / "stochastics-src"


def _git(repository: Path, *arguments: str) -> bytes:
    """Run one git command in ``repository`` and return its standard output."""
    completed = subprocess.run(["git", "-C", str(repository), *arguments], check=True, capture_output=True)
    return completed.stdout


def resolve_commit(repository: Path, commit: str) -> str:
    """Return the full identifier of ``commit`` in ``repository``."""
    return _git(repository, "rev-parse", "--verify", f"{commit}^{{commit}}").decode("ascii").strip()


def stage(repository: Path, commit: str, target: Path) -> str:
    """Export ``commit`` of ``repository`` into a fresh ``target`` directory and record it.

    Returns
    -------
    str
        The full commit identifier written to ``target / COMMIT_FILE``.
    """
    full = resolve_commit(repository, commit)
    archive = _git(repository, "archive", "--format=tar", full, "--", *PACKAGE_PATHS)
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    with tarfile.open(fileobj=io.BytesIO(archive), mode="r:") as tar:
        tar.extractall(target, filter="data")
    (target / COMMIT_FILE).write_text(full + "\n", encoding="ascii", newline="\n")
    return full


def check(repository: Path, commit: str, target: Path) -> str:
    """Raise ``SystemExit`` unless ``target`` holds the staged export of ``commit``."""
    full = resolve_commit(repository, commit)
    recorded = target / COMMIT_FILE
    if not recorded.is_file():
        raise SystemExit(f"{target} is not staged; run this script without --check first.")
    staged = recorded.read_text(encoding="ascii").strip()
    if staged != full:
        raise SystemExit(f"{target} holds commit {staged}, not {full}; stage again.")
    return full


def main(argv: list[str] | None = None) -> int:
    """Run the command line."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repository", required=True, type=Path, help="the Stochastics checkout")
    parser.add_argument("--commit", default=DEFAULT_COMMIT, help=f"the commit to stage (default {DEFAULT_COMMIT})")
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET, help="the staging directory")
    parser.add_argument("--check", action="store_true", help="verify the staging directory instead of writing it")
    arguments = parser.parse_args(argv)
    if arguments.check:
        full = check(arguments.repository, arguments.commit, arguments.target)
        print(f"{arguments.target} holds Stochastics commit {full}.")
    else:
        full = stage(arguments.repository, arguments.commit, arguments.target)
        print(f"Staged Stochastics commit {full} into {arguments.target}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
