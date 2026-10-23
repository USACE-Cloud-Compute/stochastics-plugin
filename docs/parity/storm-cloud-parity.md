# storm-cloud parity inventory

What `storm-cloud-plugin` (with its vendored `stormhub` fork) does, mapped against the Stochastics
package and the split design's materialization profiles. `stochastics-plugin` (this repository)
replaces it through the `build-catalog` action plus export actions. Read-only analysis.

## Sources and citation keys

| Key | Repository | Commit |
|---|---|---|
| SC | `storm-cloud-plugin` | d754419 |
| SH | `storm-cloud-plugin/lib/stormhub` (submodule, paths below `stormhub/`) | 6819c65 |
| S | Stochastics (`USACE-RMC/HydroForcing`, package `src/stochastics`) | dacd4ba |
| SD | Hydrologics `docs/superpowers/specs/2026-10-17-stochastics-split-design.md` | 31d16e35 |
| PP | Hydrologics `docs/plans/2026-10-13-four-repo-program-plan.md` | 31d16e35 |
| CS | `cc-standards` `standards.md` | cc50e8b |
| M | `hms-mutator-plugin` | bfd7459 |

## Licences

| Repository | Licence fact |
|---|---|
| SC | no `LICENSE` file at the root (`git ls-files` lists none; PP §11 Q3 already lists `storm-cloud` as missing a licence) |
| SH | MIT, "Copyright (c) 2024 Dewberry" (SH `LICENSE:1-3`) |
| S, this plugin | 0BSD (S `pyproject.toml:11-12`; `LICENSE`) |

Nothing from SC can be copied while it has no licence; SH code is MIT. Stochastics' stormhub mirror
modules reimplement behaviour from observation (S `archive/mirror/stats.py:1-20`,
S `archive/mirror/ranking.py:1-14`).

## What storm-cloud is

A `cc-py-sdk` Python plugin (SC `requirements.txt:1-11`, `cc_py_sdk` 1.1.0 at line 5) on `amazonlinux:2023` with
Python 3.12 (SC `Dockerfile:1-38`), five actions run in payload order with a shared context
(SC `src/plugin.py:99-105`, `187-272`):

```
download-inputs -> process-storms -> convert-to-dss -> create-grid-file -> upload-outputs
```

| Action | What it does | Evidence |
|---|---|---|
| `download-inputs` | copies every path of every input (watershed and transposition GeoJSON) to the cache directory with 3 retries, validates GeoJSON, writes stormhub `config.json` | SC `src/actions/download_inputs.py:19-101` |
| `process-storms` | AORC preflight, new STAC catalog, storm search over candidate dates, ranking, top-N items (or reload of a saved collection) | SC `src/actions/process_storms.py:50-122` |
| `convert-to-dss` | one DSS file per storm: AORC precipitation and temperature on SHG 4 km | SC `src/actions/convert_to_dss.py:26-162` |
| `create-grid-file` | HEC-HMS Grid Manager file `catalog.grid` for all storms | SC `src/actions/create_grid_file.py:177-299` |
| `upload-outputs` | uploads every file under `<cache>/<catalog_id>/` to `<output_path>/<relative path>` | SC `src/actions/upload_outputs.py:39-67` |

## Capability table

Status is the Stochastics stack (package plus this plugin as of 2026-10-22) against storm-cloud:
**exceeds**, **equal**, **partial**, **gap**. Size: S (days, plumbing or formatting), M (a module with
tests and goldens), L (a new data path or a cross-repository contract).

### A. Compute: candidate scan, statistics, ranking, extraction

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| A1 | Candidate dates every `check_every_n_hours` (default 24) from `start_date` to `end_date` (SH `stormhub/met/storm_catalog.py:1657-1665`; SC `src/actions/process_storms.py:66-77`) | `archive.scan`: every hourly window start, one calendar year at a time, both watershed kernels (S `archive/scan.py:1-14`, `709`, `1197`) | exceeds | S | HYDRO-4002 |
| A2 | Per date: watershed sum over the storm window, best ("max transpose") placement over the valid transposition region, stats `min/mean/max` in inches, centroid of the transposed watershed (SH `stormhub/met/storm_catalog.py:704-781`, SH `stormhub/met/aorc/aorc.py:236-264`); optional rolling-window scan, "bit-equivalent to upstream at valid shifts" (SC `src/actions/rolling_scan.py:1-33`) | `archive.mirror.stats.compute_storm_stats` / `write_storm_stats` reproduce `storm-stats.csv` with exact integer window sums (S `archive/mirror/stats.py:1-20`, `1354`, `1466`; contracts §7, S `docs/contracts.md:444-599`) | exceeds | S | HYDRO-4002 |
| A3 | Ranking: threshold on mean, sort descending, non-overlapping walk with `duration + buffer` (24 h) blocking, `por_rank`, `annual_rank`, top `top_n_events` (SH `stormhub/met/analysis.py:17-125`, SH `stormhub/met/storm_catalog.py:1693-1701`) | `archive.mirror.ranking.rank_storms` / `write_ranked_storms` reproduce pandas' order and the walk (S `archive/mirror/ranking.py:1-14`, `382`, `458`); `archive.decluster` (S `archive/decluster.py:1-11`) | exceeds | S | HYDRO-4002 |
| A4 | Valid transposition region polygonized from valid placements (SH `stormhub/met/storm_catalog.py:371-396`, SH `stormhub/met/aorc/aorc.py:339`) | `geometry.placements.valid_placements` (S `geometry/placements.py:1-30`, `131`); stormhub's region rebuilt by `statistics_grid` (S `archive/mirror/stats.py:347`) | exceeds | S | HYDRO-4001, HYDRO-4003 |
| A5 | Storm extraction: AORC `APCP_surface` for `storm_start + 1 h .. storm_start + D h`, clipped (all-touched) to the transposition domain bounds and shape, reprojected with `rio.reproject` to `SHG_WKT` at 4000 m, flipped so row 0 is south (SH `stormhub/met/zarr_to_dss.py:356-430`, `456-481`, `513-555`; SC `src/actions/convert_to_dss.py:21-23`, `69-71`) | `archive.mirror.extract.extract_storms` gathers the same cells through a nearest-neighbour sampling map, in memory, inches or mm (S `archive/mirror/extract.py:1-14`, `1312-1315`); `catalog.readers.read_stormhub_catalog` reads storm-cloud's own DSS tree (S `catalog/readers.py:1-34`, `527`) | equal | S, the content matches; only the writer is missing (B1) | HYDRO-4002 |
| A6 | AORC access: anonymous NOAA bucket `s3://noaa-nws-aorc-v1-1-1km` through `s3fs`, cached `open_mfdataset` per process (SH `stormhub/met/consts.py:5-7`, SH `stormhub/met/zarr_to_dss.py:32-46`, `327-353`) | `archive.fetch.HttpObjectSource` over HTTPS with retries, `Retry-After`, jitter, bucket listings (S `archive/fetch.py:137-200`, `217-231`); verbatim chunk cache with manifests and a store availability snapshot (S `archive/cache.py:1-14`; contracts §3, S `docs/contracts.md:206-303`) | exceeds | S | HYDRO-4002 |
| A7 | Year preflight: HEAD each year's `.zmetadata` in the private mirror before the scan; skipped when `AORC_S3_BASE_URL` is unset; the remediation hint names `./run.py mirror`, a command `run.py` does not have (SC `src/actions/aorc_preflight.py:30-42`, `45-58`, `107-130`; SC `run.py:112-120`) | `archive.scan.touched_store_years` and the cache's store snapshot (S `archive/scan.py:352`, S `archive/cache.py:1-14`) | exceeds | S | HYDRO-4002 |
| A8 | Scan checkpoint/resume: per-action `.checkpoint` file, reload of a saved collection, DSS and grid outputs skipped when present, cache directory kept on failure and removed on success, `cache_dir` attribute (SC `src/plugin.py:88-97`, `189-210`, `235-272`; SC `src/actions/process_storms.py:21-47`, `79-82`; SC `src/actions/convert_to_dss.py:93-102`; SC `src/actions/create_grid_file.py:200-203`) | scan checkpoints per year (contracts §6, S `docs/contracts.md:406-443`), atomic writes (S `archive/_files.py:105`), cache manifests | partial | S, compute resume exceeds; the action-level checkpoint and cache-directory policy are plugin work | HYDRO-4002, HYDRO-4007 |

### B. Export formats

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| B1 | DSS precipitation: one record per hourly stamp, path `/SHG4K/<CATALOG_ID upper>/PRECIPITATION/<start>/<end>/AORC/`, start = stamp - 1 h, end = stamp or `<start date>:2400` at midnight, uppercase; grid type 420, data type PER-CUM (1), units `MM`, cell 4000, lower-left indices `floor(min / cell)`, `srsName "WKT"` with `SHG_WKT`, null value 0 (SH `stormhub/met/zarr_to_dss.py:62-87`, `141-165`, `168-188`, `216-297`, `433-510`; SH `stormhub/met/consts.py:15-16`) | contracts §11.1 specifies exactly this layout (S `docs/contracts.md:930-948`); no writer; `hecdss` only in the reader (S `catalog/readers.py:478-526`) | gap | M, writer plus Linux qualification (`hecdss` 0.1.33 bundles `libhecdss.so`, x86_64 only) | HYDRO-2361, HYDRO-2353 |
| B2 | DSS temperature in the same file: `TMP_2maboveground` K -> `DEG C` (subtract 273.15), INST-VAL (2), D part = stamp (midnight written as the previous day `2400`), empty E part, same duration as precipitation (SC `src/actions/convert_to_dss.py:41-51`; SH `stormhub/met/zarr_to_dss.py:89-127`, `141-165`, `191-213`, `536-555`) | `TEMPERATURE_VARIABLE` spec and basin-average temperature series only (S `archive/aorc.py:53-54`, S `archive/basin_series.py:1-14`); the chunk-cache layout names `APCP_surface` only (S `docs/contracts.md:213-226`); §11.1 is precipitation only | gap | L, gridded temperature extraction through the cache and reprojection, a contract revision of §11.1, and the writer | HYDRO-2361 |
| B3 | DSS file naming `<YYYYMMDD>_<D>hr_st1_r<rank:03d>.dss`, rank = `int(item.id)` (the `por_rank`), storm type fixed to `st1`; files under `<catalog_id>/data/` (SC `src/actions/__init__.py:32-56`, SC `src/actions/convert_to_dss.py:64-67`, `90-91`) | §11.1 layouts `flat` `<dir>/<YYYYMMDD>.dss` and `stormhub-tree` `<dir>/<rank>/<YYYYMMDD>.dss` (S `docs/contracts.md:932-934`) | partial | S, a third layout (or a renamed `flat`) matching what M and R parse (`yyyymmdd_xxhr_<type>_<rank>`, M `actions/full_simulation_sst.go:274`) | HYDRO-2361, HYDRO-2362 |
| B4 | HMS `catalog.grid`: header `Grid Manager: <catalog_id>` / `Version: 4.11` / `Filepath Separator: /` / `End:` + blank; per storm a `Precipitation` and a `Temperature` grid, both named `<YYYYMMDD>_<D>hr_st1_r<rank>`, External DSS, `Variant-1`, `DSS File Name: data/<file>`, `DSS Pathname:` the earliest record's pathname, `Reference Height Units: Meters`, `Reference Height: 10.0`, `Use Lookup Table: No`, optional `Storm Center X/Y`, block end `End:` + blank; 5-space and 7-space indents, LF, UTF-8, date `%d %B %Y` with the leading zero stripped, time `%H:%M:%S`, UTC now (SC `src/actions/create_grid_file.py:1-35`, `72-174`, `205-293`) | none | gap | M, writer (format spec below) | HYDRO-2362 |
| B5 | Storm centre in the grid: the centroid of the watershed at its max-transpose placement (item geometry, lon/lat), projected to USGS Albers in **US survey feet** and written with Python `str(float)` (SH `stormhub/met/aorc/aorc.py:249-250`; SC `src/actions/create_grid_file.py:37-53`, `56-69`, `130-133`, `157-162`, `209`) while the DSS grids are SHG metres (SH `stormhub/met/consts.py:15-16`) and M's fishnet path assumes EPSG:5070 metres (M `actions/stratifiedlocations.go:203-204`) | catalog storms keep a source placement on the grid; CRS token opaque (S `geometry/grid.py:1-8`, S `archive/assemble.py:482`) | gap | M, the unit is unresolved (PP §11 Q4); the writer must take an explicit CRS and unit | HYDRO-2362, HYDRO-2371 |
| B6 | STAC: `catalog.json`, a storm collection per duration, one item per ranked storm (`aorc:statistics`, `aorc:transform`, `aorc:max_precip_location`, point geometry), collection assets `ranked-storms.csv`, summary statistics, watershed-centroid and max-precip feature collections (SH `stormhub/met/storm_catalog.py:1568-1616`, `1617-1727`; SH `stormhub/met/aorc/aorc.py:236-274`) | reads the item JSON (S `catalog/readers.py:527-700`); §11.1 `stormhub-tree` requires at least `start_datetime`, `end_datetime`, `aorc:statistics`, point geometry (S `docs/contracts.md:941-944`) | gap | M, a STAC writer (items, collection, assets) with `pystac` or plain JSON | HYDRO-2367 |
| B7 | Thumbnails: `<item_id>.thumbnail.png`, matplotlib `Spectral_r`, accumulation in inches with `vmax = scale_max` (12), outlines of the valid region, the home and the transposed watershed; STAC asset role `thumbnail` (SH `stormhub/met/aorc/aorc.py:276-336`, SH `stormhub/met/storm_catalog.py:704-772`) | none | gap | S, a plotting helper behind an optional extra | HYDRO-2367 |
| B8 | NetCDF: none in storm-cloud | contracts §11.2 RainyDay2 archive specified, no writer (S `docs/contracts.md:950-966`) | gap (plan, not parity) | M | HYDRO-2364 |
| B9 | Per-subbasin precipitation-gauge DSS for HMS: none in storm-cloud | sub-basin hyetograph kernel (S `transposition/kernels.py:1-14`); profile `hms-gage-dss` (SD §7.6) | gap (plan) | M, kernel exists, DSS time-series writer missing | HYDRO-2361, HYDRO-2321 |
| B10 | Output layout uploaded under `output_path`: `catalog.json` tree, `data/*.dss`, `catalog.grid` (SC `src/actions/upload_outputs.py:45-67`) | `stormhub-tree` layout (S `docs/contracts.md:932-934`) | partial | S, `export-event` and `build-catalog` key layout | HYDRO-4002, HYDRO-4005 |

### C. Inputs, data access, forced dates

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| C1 | Inputs: first input's paths `watershed` and `transposition`, GeoJSON (Feature, FeatureCollection or bare geometry) (SC `src/plugin.py:89`, `176-184`; SC `src/actions/download_inputs.py:39-60`, `76-98`) | `catalog.readers.read_geojson_polygon`, `read_geopackage_polygon`, `read_wkb_polygon`, with reprojection (S `catalog/readers.py:1-16`, `180`, `246`, `417`) | exceeds | S | HYDRO-4001 |
| C2 | Credentialed AORC mirror: CC profile `AORC` -> `AORC_AWS_*` env -> `AORC_S3_KEY/SECRET/ENDPOINT/REGION` and `AORC_S3_BASE_URL = s3://<bucket>[/<AORC_S3_PREFIX>]`, applied at import before stormhub reads it; `s3fs` with key, secret, endpoint, region (SC `src/aorc_env.py:1-53`, SC `src/plugin.py:8-11`, SC `manifest.example.json:18-25`; SH `stormhub/met/zarr_to_dss.py:327-353`) | `HttpObjectSource(base_url=...)` reads any HTTPS root that answers anonymous GETs and ListObjectsV2; requests carry only `User-Agent`, no signing (S `archive/fetch.py:137-200`, `217-231`) | partial | M, signed S3 reads (SigV4) or an `s3fs` source, plus the credential mapping in the plugin | HYDRO-2365 |
| C3 | Mirror population: not in SC (the preflight hint points at a `mirror` command that `run.py` lacks, SC `src/actions/aorc_preflight.py:125-130`, SC `run.py:112-120`) | the verbatim chunk cache is a byte-identical partial store (S `archive/cache.py:1-14`; contracts §3.2, S `docs/contracts.md:229-232`) | exceeds | S, publishing the cache tree to S3 is a sync, not a computation | HYDRO-2365 |
| C4 | `specific_dates` (JSON array of strings): **replaces** the generated date range as the candidate set, which is then ranked and cut to `top_n_events` like any scan (SH `stormhub/met/storm_catalog.py:1663-1668`, `1679-1701`; SC `src/actions/process_storms.py:74-76`); the README calls it "force-include" (SC `README.md:45`), which the code does not do | `extract_storms(starts=...)` extracts any list of window starts (S `archive/mirror/extract.py:1312-1315`); no forced-date selection in catalog building | partial | S, a forced-date list that bypasses (or is unioned with) ranking, with the semantics confirmed first | HYDRO-2366 |
| C5 | Payload validation: required attributes, every attribute a string, formats (date, positive int, non-negative float, JSON list), required input keys (SC `src/plugin.py:88-185`) | none (plugin) | gap | S | HYDRO-4002, HYDRO-4007 |

### D. Runtime: workers, failures, exit codes, upload

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| D1 | Worker count: payload `num_workers` > env `CC_NUM_WORKERS` > cgroup v2 `memory.max` // 3072 MiB > 1 (SC `src/worker_sizing.py:22-63`); DSS pool `min(work, that)` unless `DSS_WORKERS` (SC `src/actions/convert_to_dss.py:108-120`); rolling scan caps by cgroup or `/proc/meminfo` (SC `src/actions/rolling_scan.py:256-380`) | `default_year_workers` and the stats runner size from `psutil.virtual_memory().available` (host memory inside a container, not the cgroup limit) but accept an explicit `available_bytes` (S `archive/scan.py:1077-1122`; S `archive/mirror/stats.py:1586`, `1675-1676`) | partial | S, the plugin reads `memory.max` and passes `available_bytes`; no package change needed | HYDRO-4002 |
| D2 | Thread caps `DASK_SCHEDULER=synchronous`, `OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`; `spawn` start method forced (fork deadlocks on fsspec) (SC `Dockerfile:29-35`, SC `src/plugin.py:69-77`, SC `src/actions/convert_to_dss.py:122-127`) | `scan` shares FFT threads across year workers (S `archive/scan.py:699-706`); no dask, no fsspec | exceeds | S, set the BLAS caps in the plugin image anyway | HYDRO-4002 |
| D3 | Failure tolerance: DSS conversion and grid entries fail the action only when all fail or the failed share exceeds `DSS_MAX_FAILURE_RATIO` / `GRID_MAX_FAILURE_RATIO` (0.5) (SC `src/actions/convert_to_dss.py:18-19`, `148-160`; SC `src/actions/create_grid_file.py:35`, `274-284`) | none | gap | S, policy decision (decision D4) | HYDRO-4007 |
| D4 | Exit codes 0 success, 1 interrupted, 2 `ValueError`, 3 `FileNotFoundError`, 4 any other exception (SC `src/plugin.py:80-85`, `282-296`); registry code 4 means "transient, retryable" (CS `standards.md:232-246`), so a processing failure is reported as retryable | none (plugin) | gap | S, map to 1/2/3/4/5/6 by failure class | HYDRO-4007 |
| D5 | SIGTERM/SIGINT: finish the current action, then exit 1 (SC `src/plugin.py:194-203`, `220-224`, `285-287`) | none (plugin) | gap | S, STD-PLG-012 asks for flush and non-zero exit within the grace period (CS `standards.md:248-250`) | HYDRO-4007 |
| D6 | Logging: JSON lines when `LOG_FORMAT=json`, else stormhub's logger; level from `LOG_LEVEL` (SC `src/plugin.py:35-66`) | none (plugin) | gap | S | HYDRO-2369 |
| D7 | Upload: every file under the catalog directory, to every output data source, key `<output_path>/<relative path>`, 3 attempts with 2 s doubling backoff (SC `src/actions/upload_outputs.py:14-67`) | none (plugin) | gap | S | HYDRO-4002, HYDRO-4005 |
| D8 | Image `amazonlinux:2023`, user `stormhub` uid 1000, editable stormhub install, `hecdss>=0.1.25` (SC `Dockerfile:1-38`, SC `requirements.txt:7`) | plugin image `python:3.12-slim` (`CLAUDE.md`) | partial | S, pin `hecdss` exactly | HYDRO-4000 scope, HYDRO-2353 |

## Prior audit findings, checked

| Finding (program owner) | Verdict | Evidence |
|---|---|---|
| Stochastics already exceeds storm-cloud on compute | **confirmed** | A1-A7: hourly scan versus 24-hourly candidates, exact stormhub statistics and ranking mirrors, verbatim cache, retries |
| Gap: DSS precipitation + temperature export | **confirmed, and split**: precipitation is M (contract already written); temperature is L (no gridded temperature extraction, no contract text, cache layout names precipitation only) | B1, B2 |
| Gap: HMS `.grid` | **confirmed**, plus an unresolved storm-centre unit (US survey feet in storm-cloud versus metres elsewhere) | B4, B5 |
| Gap: STAC and thumbnails | **confirmed** | B6, B7 |
| Gap: credentialed S3 mirror | **confirmed, narrowed**: Stochastics reads any anonymous HTTPS mirror today; missing are signed reads and credential plumbing | C2, C3 |
| Gap: forced storm dates | **corrected**: storm-cloud's `specific_dates` replaces the candidate dates and is still ranked and truncated; it does not force inclusion, despite its README | C4 |
| cgroup worker sizing belongs in the plugin | **confirmed**: the package already takes `available_bytes`; the plugin derives it from `memory.max` | D1 |
| Not in the prior list | DSS file naming with `por_rank` and fixed `st1`; failure-ratio tolerance; exit-code 4 mislabelled as retryable; upload with retry; action checkpoint and cache-directory policy; no licence on storm-cloud | B3, D3, D4, D7, A8, Licences |

## `catalog.grid` format specification (SC `src/actions/create_grid_file.py`)

Byte-identical writer rules, from SC `src/actions/create_grid_file.py:27-35`, `102-174`, `205-293`:

```
"Grid Manager: <catalog_id>\n"
"     Version: 4.11\n"
"     Filepath Separator: /\n"
"End:\n\n"
per storm, in collection order (get_all_items(), not rank-sorted, SC src/actions/__init__.py:35-37):
  if a PRECIPITATION record exists, then if a TEMPERATURE record exists:
    "Grid: <YYYYMMDD>_<D>hr_st1_r<rank:03d>\n"
    "     Grid Type: Precipitation\n"            (or Temperature)
    "     Last Modified Date: <d Month YYYY>\n"  (UTC now, leading zero stripped)
    "     Last Modified Time: <HH:MM:SS>\n"
    "     Reference Height Units: Meters\n"
    "     Reference Height: 10.0\n"
    "     Data Source Type: External DSS\n"
    "     Variant: Variant-1\n"
    "       Last Variant Modified Date: <same>\n"
    "       Last Variant Modified Time: <same>\n"
    "       Default Variant: Yes\n"
    "       DSS File Name: data/<YYYYMMDD>_<D>hr_st1_r<rank:03d>.dss\n"
    "       DSS Pathname: <earliest record pathname of that parameter>\n"
    "     End Variant: Variant-1\n"
    "     Use Lookup Table: No\n"
    ["     Storm Center X: <str(x)>\n" "     Storm Center Y: <str(y)>\n"]   (when the item has a point geometry)
    "End:\n\n"
```

- "Earliest" is the minimum D part parsed `%d%b%Y:%H%M`; records whose D part does not parse
  (for example `2400`) are skipped (SC `src/actions/create_grid_file.py:72-99`).
- `x, y` = `Transformer.from_crs("EPSG:4326", <USGS Albers, US survey foot>, always_xy=True)` of the
  item's point (SC `src/actions/create_grid_file.py:37-53`, `158-162`, `209`); Python `str(float)`
  (shortest round-trip digits, exponent form only at `1e16`).
- LF line endings, UTF-8, `newline="\n"` (SC `src/actions/create_grid_file.py:293`).
- M reads this file correctly for precipitation (LF accepted, M `hms/grid.go:46`, `60-64`) but never
  recognises its temperature grids (see the hms-mutator page, §F2.3).

## Decision candidates for the owner

| # | Question | Evidence |
|---|---|---|
| D1 | Storm-centre unit and CRS in HMS grid and met files: US survey feet (storm-cloud) or metres (SHG grids, M fishnets)? This decides every `Storm Center` value Stochastics writes. | B5; PP §11 Q4 |
| D2 | DSS file and grid naming: keep `<YYYYMMDD>_<D>hr_st<k>_r<rank>` (what M and R parse) or the §11.1 `<YYYYMMDD>.dss`; and the case of `st`. | B3; M `actions/full_simulation_sst.go:274`, `281-287` |
| D3 | Temperature in the DSS export: same window and grid as precipitation (storm-cloud), or omitted when the HMS model uses no gridded temperature. | B2 |
| D4 | Partial-failure policy for multi-storm exports: storm-cloud tolerates up to 50 % failed storms and still exits 0; STD-PLG-010 forbids exit 0 on a degraded run (CS `standards.md:228-231`). | D3 |
| D5 | Forced dates: union with the ranked top N, or a replacement candidate list as storm-cloud does. | C4 |
| D6 | STAC scope: full stormhub parity (feature collections, thumbnails) or the §11.1 minimum. | B6, B7 |
