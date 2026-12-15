"""Write the shg-storms fixture: a tiny AORC-shaped study on 4-km SHG cells for the export-event tests.

Run once from the repository root with the plugin's virtual environment (hydrostochastics of the recorded commit
installed) and a Stochastics checkout holding that commit:

    .venv/Scripts/python tests/fixtures/shg-storms/make_fixture.py --stochastics <Stochastics checkout> --commit v0.1.0

The synthetic Zarr store (precipitation and 2-m temperature) is written with ``build_synthetic_store`` and
``put_synthetic_store`` of the Stochastics test suite (``tests/gridded/conftest.py`` of that commit, read with
``git show``, 0BSD); everything else is written through the public Stochastics API: the scan geometry
(``write_geometry``), the sampling map (``write_sampling_map``), the storm blocks (``StormExtractor``) and the
catalog blobs (``covering_grid``, ``combine_observed``, ``write_blob_stream``), the way ``stochastics gridded
catalog`` writes a blob. The values are synthetic; only the layout and the arithmetic of the engine matter. The
normal grid ``normal-grid.tif`` (an Atlas 14 stand-in for the isopercentile tests) is a GeoTIFF on the catalog grid
written with rasterio. Every output is deterministic.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent

YEAR = 1980
FIRST_STAMP = "1980-05-01T00"
STAMPS = 72
LATITUDE_FIRST = 37.004166666666666
LONGITUDE_FIRST = -105.99583333333334
RESOLUTION = 1.0 / 120.0
DOMAIN_ROWS, DOMAIN_COLUMNS = 10, 12
SHG_ROWS, SHG_COLUMNS = 4, 5
DURATION_HOURS = 6
STARTS = ("1980-05-01T03", "1980-05-01T20", "1980-05-02T10")
SOURCE_CELLS = ((1, 2), (2, 1), (1, 3))
RECORD_YEARS = 1.0
SEED = 20261022
TEMPERATURE_SEED = 20261023
TEMPERATURE_COUNTS = (2700, 3000)
WIDE_PADDING = 2
"""Cells added on every side of the catalog grid for ``shg-storms-wide.stormcat`` and ``normal-grid.tif``."""
"""Temperature counts are drawn from [2700, 3000): 270.0 K to 300.0 K at the AORC scale of 0.1 K."""


def _conftest(repository: Path, commit: str, scratch: Path):
    """Load ``tests/gridded/conftest.py`` of the Stochastics commit as a module."""
    text = subprocess.run(["git", "-C", str(repository), "show", f"{commit}:tests/gridded/conftest.py"],
                          check=True, capture_output=True).stdout
    path = scratch / "stochastics_gridded_conftest.py"
    path.write_bytes(text)
    spec = importlib.util.spec_from_file_location("stochastics_gridded_conftest", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _polygon(name: str, x0: float, y0: float, x1: float, y1: float) -> dict:
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature", "properties": {"name": name, "coordinate_reference_system": "EPSG:5070"},
        "geometry": {"type": "Polygon", "coordinates": [[[x0, y0], [x1, y0], [x1, y1], [x0, y1], [x0, y0]]]}}]}


def _normal_grid(grid, padding: int) -> None:
    """Write ``normal-grid.tif``: a positive field on the wide grid (row 0 of the GeoTIFF is the north row).

    The value of a cell is ``10 + 0.75 r + 0.5 c`` with ``r`` and ``c`` counted from the narrow catalog grid's
    south-west cell (negative in the padding), so the narrow grid reads the same field as before the padding.
    """
    import rasterio
    from rasterio.transform import from_origin

    rows, columns = grid.rows, grid.columns
    values = (10.0 + 0.75 * (np.arange(rows, dtype=np.float64)[:, None] - padding)
              + 0.5 * (np.arange(columns, dtype=np.float64)[None, :] - padding))
    transform = from_origin(grid.origin_x, grid.origin_y + rows * grid.cell_height, grid.cell_width,
                            grid.cell_height)
    with rasterio.open(HERE / "normal-grid.tif", "w", driver="GTiff", width=columns, height=rows, count=1,
                       dtype="float64", crs=grid.crs_token, transform=transform, nodata=-9999.0) as raster:
        raster.write(values[::-1], 1)


def _wide_catalog(storms, entries, provenance, extent):
    """Write ``shg-storms-wide.stormcat``: the inch storms on the catalog grid padded by ``WIDE_PADDING`` cells."""
    from dataclasses import replace

    from stochastics.catalog.blob import BlobProvenance, write_blob_stream
    from stochastics.gridded.assemble import combine_observed, covering_grid
    from stochastics.gridded.mirror.extract import SHG_CELL_SIZE

    lower_left_x, lower_left_y, columns, rows = extent
    padded = (lower_left_x - WIDE_PADDING, lower_left_y - WIDE_PADDING, columns + 2 * WIDE_PADDING,
              rows + 2 * WIDE_PADDING)
    grid, footprints = covering_grid([padded] + [extent] * len(storms), SHG_CELL_SIZE)
    footprints = footprints[1:]
    wide = [replace(entry, source_row=entry.source_row + WIDE_PADDING,
                    source_column=entry.source_column + WIDE_PADDING, footprint_row=row, footprint_column=column)
            for entry, (row, column) in zip(entries, footprints, strict=True)]
    wide_provenance = BlobProvenance(selection=f"{provenance.selection}, on a grid padded by {WIDE_PADDING} cells",
                                     inputs_fingerprint=provenance.inputs_fingerprint,
                                     geometry_fingerprint=provenance.geometry_fingerprint)
    header = write_blob_stream(HERE / "shg-storms-wide.stormcat", grid, wide, [storm.depths for storm in storms],
                               RECORD_YEARS, provenance=wide_provenance, duration_hours=float(DURATION_HOURS),
                               data_valid=combine_observed(grid, footprints, [storm.observed for storm in storms]))
    print(f"shg-storms-wide.stormcat: content fingerprint {header.content_fingerprint}")
    return grid


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--stochastics", type=Path, required=True, help="a Stochastics checkout")
    parser.add_argument("--commit", default="v0.1.0", help="the commit whose test helpers write the store")
    arguments = parser.parse_args(argv)

    from pyproj import Transformer
    from stochastics.catalog.blob import BlobProvenance, BlobStorm, write_blob_stream
    from stochastics.gridded.assemble import combine_observed, covering_grid
    from stochastics.gridded.cache import ChunkCache, inputs_fingerprint
    from stochastics.gridded.mirror.extract import (
        SHG_CELL_SIZE,
        SamplingMap,
        StormExtractor,
        _coordinates_sha256,
        write_sampling_map,
    )
    from stochastics.gridded.scan_geometry import (
        BinaryKernel,
        FractionKernel,
        GeometryGrid,
        GeometryProbe,
        ScanGeometry,
        SourceFile,
        write_geometry,
    )

    for name in ("aorc-cache", "shg.geometry", "shg.shg4k"):
        shutil.rmtree(HERE / name, ignore_errors=True)
    latitudes = LATITUDE_FIRST + np.arange(DOMAIN_ROWS) * RESOLUTION
    longitudes = LONGITUDE_FIRST + np.arange(DOMAIN_COLUMNS) * RESOLUTION
    counts = np.random.default_rng(SEED).integers(0, 80, size=(STAMPS, DOMAIN_ROWS, DOMAIN_COLUMNS)).astype(np.int16)
    temperature = np.random.default_rng(TEMPERATURE_SEED).integers(
        *TEMPERATURE_COUNTS, size=(STAMPS, DOMAIN_ROWS, DOMAIN_COLUMNS)).astype(np.int16)

    with tempfile.TemporaryDirectory() as scratch:
        helpers = _conftest(arguments.stochastics, arguments.commit, Path(scratch))
        objects = helpers.build_synthetic_store(YEAR, FIRST_STAMP, counts, latitudes, longitudes,
                                                temperature_counts=temperature)
        cache = ChunkCache(HERE / "aorc-cache")
        cache.write_snapshot({YEAR: helpers.put_synthetic_store(cache, YEAR, objects)})

    grid = GeometryGrid(lat_index0=0, lon_index0=0, rows=DOMAIN_ROWS, columns=DOMAIN_COLUMNS,
                        lat_first=float(latitudes[0]), lon_first=float(longitudes[0]), resolution_x=RESOLUTION,
                        resolution_y=RESOLUTION)
    placements = np.ones((DOMAIN_ROWS - 1, DOMAIN_COLUMNS - 2), dtype=bool)
    lattice = np.zeros(placements.shape, dtype=bool)
    lattice[::4, ::4] = True
    mask = np.ones((2, 3), dtype=bool)
    geometry = ScanGeometry(
        grid=grid, domain=SourceFile("transposition-domain.geojson", "0" * 64),
        watershed=SourceFile("watershed.geojson", "1" * 64),
        probe=GeometryProbe(YEAR, "1980-05-01T00:00:00", "1980-05-03T23:00:00", STAMPS),
        valid_cells=np.ones((DOMAIN_ROWS, DOMAIN_COLUMNS), dtype=bool),
        binary=BinaryKernel(mask=mask, row0=0, col0=0, valid_full=placements, valid_stride4=placements & lattice),
        fraction=FractionKernel(weights=mask.astype(np.float64), row0=0, col0=0, weight_sum=6.0, valid_full=placements),
        watershed_centroid=(float(longitudes[5]), float(latitudes[4])))
    write_geometry(HERE / "shg.geometry", geometry)

    # The SHG cell that holds the domain's south-west corner, from the CONUS Albers projection.
    x, y = Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True).transform(LONGITUDE_FIRST, LATITUDE_FIRST)
    lower_left_x, lower_left_y = math.floor(x / SHG_CELL_SIZE), math.floor(y / SHG_CELL_SIZE)
    source_index = np.array([[(2 * r + 1) * DOMAIN_COLUMNS + 2 * c + 1 for c in range(SHG_COLUMNS)]
                             for r in range(SHG_ROWS)], dtype=np.int32)
    source_index[SHG_ROWS - 1, SHG_COLUMNS - 1] = -1  # one SHG cell samples no domain cell: never observed
    sampling_map = SamplingMap(
        domain=geometry.domain, grid=grid, geometry_fingerprint=geometry.fingerprint,
        coordinates_sha256=_coordinates_sha256(latitudes, longitudes, grid), band_count=DURATION_HOURS,
        lower_left_x=lower_left_x, lower_left_y=lower_left_y,
        transform=(SHG_CELL_SIZE, 0.0, lower_left_x * SHG_CELL_SIZE, 0.0, -SHG_CELL_SIZE,
                   (lower_left_y + SHG_ROWS) * SHG_CELL_SIZE),
        source_index=source_index, environment={"fixture": "tests/fixtures/shg-storms/make_fixture.py"})
    write_sampling_map(HERE / "shg.shg4k", sampling_map)

    cache = ChunkCache(HERE / "aorc-cache")
    for depth_unit, name in (("in", "shg-storms.stormcat"), ("mm", "shg-storms-mm.stormcat")):
        with StormExtractor(cache, sampling_map, duration_hours=DURATION_HOURS, depth_unit=depth_unit) as extractor:
            storms = [extractor.extract(np.datetime64(start)) for start in STARTS]
            inputs = extractor.input_entries()
        catalog_grid, footprints = covering_grid([sampling_map.extent] * len(storms), SHG_CELL_SIZE)
        depths = [float(storm.depths[:, storm.observed].mean(dtype=np.float64)) for storm in storms]
        ranks = {index: rank for rank, index in enumerate(sorted(range(len(storms)), key=lambda i: -depths[i]), 1)}
        entries, offset = [], 0
        for index, (storm, (row, column), (source_row, source_column)) in enumerate(
                zip(storms, footprints, SOURCE_CELLS, strict=True)):
            start = storm.start.astype(datetime)
            entry = BlobStorm(start, 1.0, RECORD_YEARS, depths[index], source_row, source_column, row, column,
                              storm.steps, storm.rows, storm.columns, offset, ranks[index])
            entries.append(entry)
            offset += entry.block_bytes
        provenance = BlobProvenance(
            selection=f"the shg-storms fixture: three synthetic storms in {depth_unit}",
            inputs_fingerprint=inputs_fingerprint(inputs), geometry_fingerprint=geometry.fingerprint)
        header = write_blob_stream(HERE / name, catalog_grid, entries, [storm.depths for storm in storms],
                                   RECORD_YEARS, provenance=provenance, duration_hours=float(DURATION_HOURS),
                                   data_valid=combine_observed(catalog_grid, footprints,
                                                               [storm.observed for storm in storms]))
        print(f"{name}: content fingerprint {header.content_fingerprint}")
        if depth_unit == "in":
            wide_grid = _wide_catalog(storms, entries, provenance, sampling_map.extent)
    _normal_grid(wide_grid, WIDE_PADDING)
    for lock in (HERE / "aorc-cache").rglob("*.lock"):
        lock.unlink()  # the cache's lock files are recreated on use

    x0, y0 = lower_left_x * SHG_CELL_SIZE, lower_left_y * SHG_CELL_SIZE
    documents = {
        "watershed.geojson": _polygon("shg-storms watershed", x0 + 4000.0, y0 + 4000.0, x0 + 12000.0, y0 + 12000.0),
        "transposition-domain.geojson": _polygon("shg-storms domain", x0, y0, x0 + SHG_COLUMNS * 4000.0,
                                                 y0 + SHG_ROWS * 4000.0),
    }
    for name, document in documents.items():
        (HERE / name).write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"SHG lower-left cell ({lower_left_x}, {lower_left_y}); geometry {geometry.fingerprint}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
