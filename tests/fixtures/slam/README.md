# The slam fixture

An AORC-shaped chunk cache for the SLAM build-domain tests (`tests/test_slam_domain.py`) and the local-loop job
`manifests/compute/build-domain-slam.json`. Written by `make_fixture.py` (deterministic: a rerun writes the same
bytes):

```
.venv/Scripts/python tests/fixtures/slam/make_fixture.py --stochastics <Stochastics checkout> --commit 5d07dc2
```

| File | Content |
|---|---|
| `aorc-cache/` | A `stochastics.archive.cache.ChunkCache` of eight synthetic yearly AORC v1.1 stores (1980 to 1987), each 72 hourly stamps from `<year>-05-01T00` over 16 latitudes from 37.004166666666666 and 20 longitudes from -105.99583333333334, one 120th of a degree apart, Zarr chunks of 24 x 8 x 10; precipitation counts gamma(0.4, 25) rounded and clipped to int16, independently per cell and stamp (`numpy.random.default_rng(20261024)`), written with `build_synthetic_store` and `put_synthetic_store` of Stochastics `tests/archive/conftest.py` at `5d07dc2` (0BSD). Every placement of a small watershed sees the same climate, so the similarity test passes many anchors (two SIM and two SIG domains on the test settings). |
| `watershed.geojson` | A 0.02-degree square (longitude -105.93 to -105.91, latitude 37.06 to 37.08), WGS 84. |
