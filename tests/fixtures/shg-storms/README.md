# The shg-storms fixture

A tiny AORC-shaped study on 4-km SHG cells that the HEC export tests (`tests/test_export_formats.py`) and
`payloads/hec-exports.payload.json` run on. Every value is synthetic; the layout and the arithmetic are the
engine's. Written once by `make_fixture.py` (deterministic: a rerun writes the same bytes):

```
.venv/Scripts/python tests/fixtures/shg-storms/make_fixture.py --stochastics C:/GIT/HydroForcing --commit 6c5691d
```

| File | Content |
|---|---|
| `aorc-cache/` | A `stochastics.archive.cache.ChunkCache` holding one synthetic 1980 AORC store (Zarr version 2, zstd chunks of 12 x 4 x 5): 72 hourly stamps from `1980-05-01T00`, 10 latitudes from 37.004166666666666 and 12 longitudes from -105.99583333333334, one 120th of a degree apart; counts drawn uniformly from 0 to 79 (`numpy.random.default_rng(20261022)`). Written with `build_synthetic_store` and `put_synthetic_store` of Stochastics `tests/archive/conftest.py` at `6c5691d` (0BSD). |
| `shg.geometry/` | The scan geometry of that 10 by 12 window (`write_geometry`; fingerprint `5dea57c5984ba5304e3599abbf26889b2914e1fb7d6be8af9540d0e7509e4b8c`). |
| `shg.shg4k/` | A sampling map of 4 by 5 SHG cells from SHG cell (-220, 399) for 6-hour windows; output cell (r, c) samples domain cell (2r + 1, 2c + 1), and the north-east cell samples nothing (never observed). |
| `shg-storms.pyhcatlg` | The catalog of three 6-hour storms starting `1980-05-01T03`, `1980-05-01T20` and `1980-05-02T10`, extracted in inches through the map (`StormExtractor`, `covering_grid`, `combine_observed`, `write_blob_stream`, as `stochastics archive catalog` writes a blob); grid `EPSG:5070`, origin (-880000, 1596000), 4000 m cells; source ranks by mean depth. Content fingerprint `238d46a432bfae008dd24916e41bca98964aa4e89e7b455fd19a1d0722278480`; file SHA-256 `f8c8f2840818f5c15fed11c8e06e0e56abb600c81eee79856306c6c9dae1e009`. |
| `shg-storms-mm.pyhcatlg` | The same storms in millimetres (for `dss_grid_source: catalog`). Content fingerprint `61568a970decb4f952c6dc9f738801fc9a955c001511c0f7bbf85310fe1d1b5e`; file SHA-256 `a23d9dbd5ef8a265245c0fddd263f315a5a42d29ff08a88993f6875f5ae4fede`. |
| `watershed.geojson`, `transposition-domain.geojson` | Polygons in `EPSG:5070`: the 2 by 2 SHG cells from column 1, row 1, and the whole 4 by 5 grid. |
| `hms/SST.met`, `hms/SST.control` | A HEC-HMS 4.11 meteorologic model with gridded precipitation and temperature blocks, and a control specification, written for these tests (CRLF, kept by `.gitattributes`). |
