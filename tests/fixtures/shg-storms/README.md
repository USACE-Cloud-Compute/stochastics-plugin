# The shg-storms fixture

A tiny AORC-shaped study on 4-km SHG cells that the HEC export tests (`tests/test_export_formats.py`) and
`payloads/hec-exports.payload.json` run on. Every value is synthetic; the layout and the arithmetic are the
engine's. Written once by `make_fixture.py` (deterministic: a rerun writes the same bytes):

```
.venv/Scripts/python tests/fixtures/shg-storms/make_fixture.py --stochastics C:/GIT/HydroForcing --commit 5d07dc2
```

| File | Content |
|---|---|
| `aorc-cache/` | A `stochastics.archive.cache.ChunkCache` holding one synthetic 1980 AORC store (Zarr version 2, zstd chunks of 12 x 4 x 5): 72 hourly stamps from `1980-05-01T00`, 10 latitudes from 37.004166666666666 and 12 longitudes from -105.99583333333334, one 120th of a degree apart; precipitation counts drawn uniformly from 0 to 79 (`numpy.random.default_rng(20261022)`) and 2-m temperature counts from 2700 to 2999, 270.0 K to 299.9 K (`numpy.random.default_rng(20261023)`). Written with `build_synthetic_store` and `put_synthetic_store` of Stochastics `tests/archive/conftest.py` at `5d07dc2` (0BSD). |
| `shg.geometry/` | The scan geometry of that 10 by 12 window (`write_geometry`; fingerprint `5dea57c5984ba5304e3599abbf26889b2914e1fb7d6be8af9540d0e7509e4b8c`). |
| `shg.shg4k/` | A sampling map of 4 by 5 SHG cells from SHG cell (-220, 399) for 6-hour windows; output cell (r, c) samples domain cell (2r + 1, 2c + 1), and the north-east cell samples nothing (never observed). |
| `shg-storms.pyhcatlg` | The catalog of three 6-hour storms starting `1980-05-01T03`, `1980-05-01T20` and `1980-05-02T10`, extracted in inches through the map (`StormExtractor`, `covering_grid`, `combine_observed`, `write_blob_stream`, as `stochastics archive catalog` writes a blob); grid `EPSG:5070`, origin (-880000, 1596000), 4000 m cells; source ranks by mean depth. Content fingerprint `238d46a432bfae008dd24916e41bca98964aa4e89e7b455fd19a1d0722278480`; file SHA-256 `ae26b133fda65870d2e4dfc1c99305179c3bb88141ac1c6d1ef4976c5cca52c7` (the provenance's inputs fingerprint covers the store metadata, which now lists the temperature array). |
| `shg-storms-mm.pyhcatlg` | The same storms in millimetres (for `dss_grid_source: catalog`). Content fingerprint `61568a970decb4f952c6dc9f738801fc9a955c001511c0f7bbf85310fe1d1b5e`; file SHA-256 `2a0a96b100d323c078fe8f9c2b5dd6ecdfda302579abb699a2d810168bcb1371`. |
| `shg-storms-wide.pyhcatlg` | The inch storms of `shg-storms.pyhcatlg` on a grid two cells wider on every side (8 by 9 cells from origin (-888000, 1588000); `covering_grid` of the storms' extent and that extent padded by two cells), the padding unobserved; footprints at (2, 2), source cells moved by (2, 2). Every placement of the watershed inside `transposition-domain.geojson` moves a storm's footprint without leaving this grid, so the isopercentile payload runs with `normalization_outside_grid: refuse`. Content fingerprint `f5e18b5c42f5cf6ed9866642331600dd8e939779d461003bdb1c0de75f3a413e`; file SHA-256 `4caab43af41772b86f13a3609cbffd6016a225ce893b596705ff6a8c5a3b0329`. |
| `normal-grid.tif` | A float64 GeoTIFF on the wide grid (`EPSG:5070`, 4000 m cells, 8 by 9 cells), values `10 + 0.75 r + 0.5 c` with `r` and `c` counted from the narrow catalog grid's south-west cell (negative in the padding, smallest value 7.5): the Atlas 14 stand-in of the isopercentile tests (`payloads/isopercentile.payload.json`). It covers the transposition domain and every moved footprint; the narrow catalogs read exactly the values of the earlier 4-by-5 raster (same `NormalGrid` fingerprint). SHA-256 `248c811e09b2f9e95a3508eba7cf1da938a1a309ff74a9af2ec8693d237d086a` (rasterio 1.5.2, GDAL 3.12.2). |
| `watershed.geojson`, `transposition-domain.geojson` | Polygons in `EPSG:5070`: the 2 by 2 SHG cells from column 1, row 1, and the whole 4 by 5 grid. |
| `hms/SST.met`, `hms/SST.control` | A HEC-HMS 4.11 meteorologic model with gridded precipitation and temperature blocks, and a control specification, written for these tests (CRLF, kept by `.gitattributes`). |
