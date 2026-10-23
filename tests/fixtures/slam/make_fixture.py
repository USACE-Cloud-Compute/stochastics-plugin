"""Write the slam fixture: an AORC-shaped chunk cache of eight short seasons for the SLAM domain tests.

Run once from the repository root with the plugin's virtual environment and a Stochastics checkout:

    .venv/Scripts/python tests/fixtures/slam/make_fixture.py --stochastics <Stochastics checkout> --commit 5d07dc2

Eight synthetic yearly stores (1980 to 1987) of the AORC v1.1 layout, each holding the 72 hourly stamps from
``<year>-05-01T00`` over 16 latitudes from 37.004166666666666 and 20 longitudes from -105.99583333333334, one 120th
of a degree apart (the shg-storms fixture's origin and spacing). Precipitation counts are gamma-distributed, rounded
and clipped to int16 (``numpy.random.default_rng(20261024)``), independently for every cell and stamp, so every
placement of a small watershed sees the same climate and SLAM's similarity test passes many of them. The stores are
written with ``build_synthetic_store`` and ``put_synthetic_store`` of the Stochastics test suite
(``tests/archive/conftest.py`` of that commit, read with ``git show``, 0BSD), as the shg-storms fixture is.
Deterministic: a rerun writes the same bytes. ``watershed.geojson`` is a 0.02-degree square near the grid's centre.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
YEARS = range(1980, 1988)
STAMPS = 72
LATITUDE_FIRST = 37.004166666666666
LONGITUDE_FIRST = -105.99583333333334
RESOLUTION = 1.0 / 120.0
ROWS, COLUMNS = 16, 20
SEED = 20261024
WATERSHED = [[-105.93, 37.06], [-105.91, 37.06], [-105.91, 37.08], [-105.93, 37.08], [-105.93, 37.06]]


def _conftest(repository: Path, commit: str, scratch: Path):
    text = subprocess.run(["git", "-C", str(repository), "show", f"{commit}:tests/archive/conftest.py"],
                          check=True, capture_output=True).stdout
    path = scratch / "stochastics_archive_conftest.py"
    path.write_bytes(text)
    spec = importlib.util.spec_from_file_location("stochastics_archive_conftest", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stochastics", type=Path, required=True, help="a Stochastics checkout")
    parser.add_argument("--commit", default="5d07dc2", help="the commit whose test helpers write the stores")
    arguments = parser.parse_args(argv)

    from stochastics.archive.cache import ChunkCache

    shutil.rmtree(HERE / "aorc-cache", ignore_errors=True)
    latitudes = LATITUDE_FIRST + np.arange(ROWS) * RESOLUTION
    longitudes = LONGITUDE_FIRST + np.arange(COLUMNS) * RESOLUTION
    rng = np.random.default_rng(SEED)
    with tempfile.TemporaryDirectory() as scratch:
        helpers = _conftest(arguments.stochastics, arguments.commit, Path(scratch))
        cache = ChunkCache(HERE / "aorc-cache")
        snapshot = {}
        for year in YEARS:
            counts = np.clip(np.rint(rng.gamma(0.4, 25.0, size=(STAMPS, ROWS, COLUMNS))), 0, 3000).astype(np.int16)
            objects = helpers.build_synthetic_store(year, f"{year}-05-01T00", counts, latitudes, longitudes,
                                                    chunks=(24, 8, 10))
            snapshot[year] = helpers.put_synthetic_store(cache, year, objects)
        cache.write_snapshot(snapshot)
    for lock in (HERE / "aorc-cache").rglob("*.lock"):
        lock.unlink()
    document = {"type": "FeatureCollection", "features": [{"type": "Feature", "properties": {"name": "slam fixture"},
                                                           "geometry": {"type": "Polygon",
                                                                        "coordinates": [WATERSHED]}}]}
    (HERE / "watershed.geojson").write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"wrote {len(list(YEARS))} stores")
    return 0


if __name__ == "__main__":
    sys.exit(main())
