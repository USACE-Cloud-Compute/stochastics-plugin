# storm-cloud parity inventory

What `storm-cloud-plugin` (with its vendored `stormhub` fork) does, mapped against the Stochastics
package and the split design's materialization profiles. `stochastics-plugin` (this repository)
replaces it through the `build-catalog` action plus export actions. Read-only analysis.

## Sources and citation keys

| Key | Repository | Commit |
|---|---|---|
| SC | `storm-cloud-plugin` | d754419 |
| SH | `storm-cloud-plugin/lib/stormhub` (submodule, paths below `stormhub/`) | 6819c65 |
| S | Stochastics (`USACE-RMC/Stochastics`, package `stochastics`; paths below `src/stochastics/`, plus `docs/` and `pyproject.toml` at the root) | c4bff61 |
| P | `stochastics-plugin` (this repository; paths from the repository root) | b8b58b0 |
| SD | Hydrologics `docs/superpowers/specs/2026-10-17-stochastics-split-design.md` | 31d16e35 |
| PP | Hydrologics `docs/plans/2026-10-13-four-repo-program-plan.md` | 31d16e35 |
| CS | `cc-standards` `standards.md` | cc50e8b |
| M | `hms-mutator-plugin` | bfd7459 |

## Status on 25 November 2026

This section adds to the tables below, which record the commits above. Checks are named as on the
[hms-mutator inventory](hms-mutator-inventory.md#status-on-25-november-2026): confirmed live, layout-verified, read
from source.

| # | Now | Status | Checked |
|---|---|---|---|
| B1, B2 | `dss-precipitation`: under `storm_naming: hms-runner`, one DSS per event, `e<NNNNNN>_<YYYYMMDD>`, holding the storm's precipitation and temperature | equal | confirmed live (hms-runner 6ebfd39, HEC-HMS 4.13, Duwamish) |
| B3 | storm-cloud's `<YYYYMMDD>_<D>hr_st1_r<rank>` names lose their grids in hms-runner, which upper-cases "st" in its DSS copy and grid filter but not in the met. `storm_naming: storm-cloud` keeps them for storm-cloud's own readers; `hms-runner` names hold no "st" | equal (storm-cloud naming); exceeds (hms-runner naming) | confirmed live |
| B4 | `hms-grid` `grid_schema: hms-4.13` puts a second `Grid Manager` line on line 1, which survives hms-runner's rewrite of lines 0 and 1. `hms-4.11` keeps storm-cloud's header | equal | confirmed live (`hms-4.13`) |
| B5 | the storm-centre unit is required (`storm_center_unit`: `us-survey-foot` for storm-cloud catalogs, `metre` for SHG models) | equal | confirmed live (metres) |
| D7 | upload: every S3 operation retries transient failures, up to 4 tries with jittered exponential backoff from 1 s; other failures are raised at once. Outputs are published through temporary keys and a completion marker, so a run killed before its marker resumes without recomputing | exceeds | layout-verified (`tests/test_storage.py`, `tests/test_checkpoint.py`) |

Decision D1 is taken: the unit is the payload's, with no default. Decision D2 is taken: `storm_naming` chooses
between storm-cloud's names and the hms-runner names.

## Licences

| Repository | Licence fact |
|---|---|
| SC | no `LICENSE` file at the root (`git ls-files` lists none; PP §11 Q3 already lists `storm-cloud` as missing a licence) |
| SH | MIT, "Copyright (c) 2024 Dewberry" (SH `LICENSE:1-3`) |
| S, P | 0BSD (S `pyproject.toml:11-12`; P `LICENSE`, P `Dockerfile:97`) |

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

Status is the Stochastics stack (package S at `c4bff61` plus this plugin P at `b8b58b0`, as of 2026-10-24)
against storm-cloud: **exceeds**, **equal**, **partial**, **gap**. Size: S (days, plumbing or formatting), M (a
module with tests and goldens), L (a new data path or a cross-repository contract). Where the package and the
plugin differ, the column says which one a status applies to.

### A. Compute: candidate scan, statistics, ranking, extraction

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| A1 | Candidate dates every `check_every_n_hours` (default 24) from `start_date` to `end_date` (SH `stormhub/met/storm_catalog.py:1657-1665`; SC `src/actions/process_storms.py:66-77`) | `archive.scan`: every hourly window start, one calendar year at a time, both watershed kernels (S `archive/scan.py:1-14`, `709`, `1197`); P `build-catalog` runs `stochastics archive stats` with `check_every_hours` (default 24) (P `src/stochastics_plugin/actions/build_catalog.py:136-137`; P `src/stochastics_plugin/schemas/build-catalog.schema.json:30`) | exceeds | S | HYDRO-4002 |
| A2 | Per date: watershed sum over the storm window, best ("max transpose") placement over the valid transposition region, stats `min/mean/max` in inches, centroid of the transposed watershed (SH `stormhub/met/storm_catalog.py:704-781`, SH `stormhub/met/aorc/aorc.py:236-264`); optional rolling-window scan, "bit-equivalent to upstream at valid shifts" (SC `src/actions/rolling_scan.py:1-33`) | `archive.mirror.stats.compute_storm_stats` / `write_storm_stats` reproduce `storm-stats.csv` with exact integer window sums (S `archive/mirror/stats.py:1-20`, `1404`, `1516`; contracts §7, S `docs/contracts.md:452-607`) | exceeds | S | HYDRO-4002 |
| A3 | Ranking: threshold on mean, sort descending, non-overlapping walk with `duration + buffer` (24 h) blocking, `por_rank`, `annual_rank`, top `top_n_events` (SH `stormhub/met/analysis.py:17-125`, SH `stormhub/met/storm_catalog.py:1693-1701`) | `archive.mirror.ranking.rank_storms` / `write_ranked_storms` reproduce pandas' order and the walk (S `archive/mirror/ranking.py:1-14`, `382`, `458`); `archive.decluster` (S `archive/decluster.py:1-11`); P runs `rank` with the stormhub profile by default (P `src/stochastics_plugin/actions/build_catalog.py:138-140`) | exceeds | S | HYDRO-4002 |
| A4 | Valid transposition region polygonized from valid placements (SH `stormhub/met/storm_catalog.py:371-396`, SH `stormhub/met/aorc/aorc.py:339`) | `geometry.placements.valid_placements` (S `geometry/placements.py:1-30`, `163`); stormhub's region rebuilt by `valid_transposition_region` and `statistics_grid` (S `archive/mirror/stats.py:390`, `423`) | exceeds | S | HYDRO-4001, HYDRO-4003 |
| A5 | Storm extraction: AORC `APCP_surface` for `storm_start + 1 h .. storm_start + D h`, clipped (all-touched) to the transposition domain bounds and shape, reprojected with `rio.reproject` to `SHG_WKT` at 4000 m, flipped so row 0 is south (SH `stormhub/met/zarr_to_dss.py:356-430`, `456-481`, `513-555`; SC `src/actions/convert_to_dss.py:21-23`, `69-71`) | `archive.mirror.extract.extract_storms` / `StormExtractor` gather the same cells through a nearest-neighbour sampling map, in memory, inches or mm (S `archive/mirror/extract.py:1-26`, `1404`, `1727-1729`); `catalog.readers.read_stormhub_catalog` reads storm-cloud's own DSS tree (S `catalog/readers.py:1-34`, `535`); P extracts each event's storm in mm for DSS (P `src/stochastics_plugin/actions/export_event.py:706-727`) | equal | S, the content matches and the writer exists (B1) | HYDRO-4002 |
| A6 | AORC access: anonymous NOAA bucket `s3://noaa-nws-aorc-v1-1-1km` through `s3fs`, cached `open_mfdataset` per process (SH `stormhub/met/consts.py:5-7`, SH `stormhub/met/zarr_to_dss.py:32-46`, `327-353`) | `archive.fetch.HttpObjectSource` over HTTPS with retries, `Retry-After`, jitter, bucket listings (S `archive/fetch.py:59-63`, `163-230`, `313`, `369`); verbatim chunk cache with manifests and a store availability snapshot (S `archive/cache.py:1-14`; contracts §3, S `docs/contracts.md:210-311`) | exceeds | S | HYDRO-4002 |
| A7 | Year preflight: HEAD each year's `.zmetadata` in the private mirror before the scan; skipped when `AORC_S3_BASE_URL` is unset; the remediation hint names `./run.py mirror`, a command `run.py` does not have (SC `src/actions/aorc_preflight.py:30-42`, `45-58`, `107-130`; SC `run.py:112-120`) | `archive.scan.touched_store_years` and the cache's store snapshot (S `archive/scan.py:352`, S `archive/cache.py:1-14`); P logs the fetch budget and refuses the download until `confirm_archive_download` (P `src/stochastics_plugin/actions/build_catalog.py:119-133`) | exceeds | S | HYDRO-4002 |
| A8 | Scan checkpoint/resume: per-action `.checkpoint` file, reload of a saved collection, DSS and grid outputs skipped when present, cache directory kept on failure and removed on success, `cache_dir` attribute (SC `src/plugin.py:88-97`, `189-210`, `235-272`; SC `src/actions/process_storms.py:21-47`, `79-82`; SC `src/actions/convert_to_dss.py:93-102`; SC `src/actions/create_grid_file.py:200-203`) | S: scan and statistics checkpoints per year (contracts §6 and §7.3, S `docs/contracts.md:414-451`, `510-577`), atomic writes (S `archive/_files.py:105`), cache manifests. P: a content-keyed run key, outputs committed through temporary keys and a completion marker, a run whose marker is complete skipped, staged outputs republished without recomputing, work directory removed on success and left on failure (P `src/stochastics_plugin/checkpoint.py:1-22`, `310-347`; P `src/stochastics_plugin/runtime.py:465-506`, `527-529`) | partial | S, the action-level checkpoint now exceeds storm-cloud's; missing is compute resume across attempts: each attempt gets a new work directory (P `src/stochastics_plugin/runtime.py:433`), so a retried `build-catalog` re-fetches into a new chunk cache and restarts the statistics run, whose checkpoints live below that directory (P `src/stochastics_plugin/actions/build_catalog.py:114`, `136-137`) | HYDRO-4002, HYDRO-4007 |

### B. Export formats

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| B1 | DSS precipitation: one record per hourly stamp, path `/SHG4K/<CATALOG_ID upper>/PRECIPITATION/<start>/<end>/AORC/`, start = stamp - 1 h, end = stamp or `<start date>:2400` at midnight, uppercase; grid type 420, data type PER-CUM (1), units `MM`, cell 4000, lower-left indices `floor(min / cell)`, `srsName "WKT"` with `SHG_WKT`, null value 0 (SH `stormhub/met/zarr_to_dss.py:62-87`, `141-165`, `168-188`, `216-297`, `433-510`; SH `stormhub/met/consts.py:15-16`) | `exports.dss`: `grid_pathname`, `grids_from_extracted_storm`, `write_grids`, `export_storm`, records equal to stormhub 0.5.0 with hecdss 0.1.29 bit for bit, pathnames, header fields and binary32 cells (S `exports/dss.py:1-40`, `171-228`, `372`, `571`, `714`; contracts §11.1, S `docs/contracts.md:957-1022`, conformance `1015-1022`); P `export-event` format `dss-precipitation` writes the event's storm (P `src/stochastics_plugin/actions/export_event.py:800-833`); the image pins `hecdss==0.1.33` (P `constraints/linux-py312.txt:14`) | equal | S, done; the DSS file bytes are not deterministic (DSS records write times, S `docs/contracts.md:1021-1022`) | HYDRO-2361, HYDRO-2353 |
| B2 | DSS temperature in the same file: `TMP_2maboveground` K -> `DEG C` (subtract 273.15), INST-VAL (2), D part = stamp (midnight written as the previous day `2400`), empty E part, same duration as precipitation (SC `src/actions/convert_to_dss.py:41-51`; SH `stormhub/met/zarr_to_dss.py:89-127`, `141-165`, `191-213`, `536-555`) | `TemperatureExtractor` / `extract_temperatures` gather `TMP_2maboveground` through the precipitation's sampling map (S `archive/mirror/extract.py:923-975`, `1582-1631`, `1782`); `grids_from_extracted_temperature` and `export_storm` write it after the precipitation records, for the precipitation block's steps only (S `exports/dss.py:8-17`, `430`, `714-730`); §11.1 temperature bullet (S `docs/contracts.md:974-983`). P: opt-in `dss_include_temperature` (default false) with `include_temperature_chunks` on `build-catalog` (P `src/stochastics_plugin/actions/export_event.py:784-797`, `812`; P `src/stochastics_plugin/actions/build_catalog.py:150-160`; P `src/stochastics_plugin/schemas/export-event.schema.json:45`) | equal | S, done; temperature is off by default in P, and the chunk-cache layout of contracts §3.2 still lists only `APCP_surface` (S `docs/contracts.md:219-231`) although the temperature reader takes `TMP_2maboveground` keys from the same cache (S `archive/mirror/extract.py:1366-1370`) | HYDRO-2361 |
| B3 | DSS file naming `<YYYYMMDD>_<D>hr_st1_r<rank:03d>.dss`, rank = `int(item.id)` (the `por_rank`), storm type fixed to `st1`; files under `<catalog_id>/data/` (SC `src/actions/__init__.py:32-56`, SC `src/actions/convert_to_dss.py:64-67`, `90-91`) | layout `storm-cloud` is the default of `export_storm` and `storm_file_name` (`st<k>`, `k` default 1, rank at least three digits), beside `flat` and `stormhub-tree` (S `exports/dss.py:79-81`, `657-711`; S `exports/hms_grid.py:193`; S `docs/contracts.md:959-965`); P names every storm by the blob's source rank with `hms_grid.storm_file_name` and defaults `dss_layout` to `storm-cloud` (P `src/stochastics_plugin/actions/export_event.py:300-312`, `806-816`; P `src/stochastics_plugin/schemas/export-event.schema.json:44`) | equal | S, done; P offers `storm-cloud` and `flat` only, not `stormhub-tree` | HYDRO-2361, HYDRO-2362 |
| B4 | HMS `catalog.grid`: header `Grid Manager: <catalog_id>` / `Version: 4.11` / `Filepath Separator: /` / `End:` + blank; per storm a `Precipitation` and a `Temperature` grid, both named `<YYYYMMDD>_<D>hr_st1_r<rank>`, External DSS, `Variant-1`, `DSS File Name: data/<file>`, `DSS Pathname:` the earliest record's pathname, `Reference Height Units: Meters`, `Reference Height: 10.0`, `Use Lookup Table: No`, optional `Storm Center X/Y`, block end `End:` + blank; 5-space and 7-space indents, LF, UTF-8, date `%d %B %Y` with the leading zero stripped, time `%H:%M:%S`, UTC now (SC `src/actions/create_grid_file.py:1-35`, `72-174`, `205-293`) | `exports.hms_grid.write_grid_file`, schema `hms-4.11` byte for byte with `build_grid_file`, plus `hms-4.13`; `GridRecord` takes `Precipitation` or `Temperature`; the modified time is supplied, never read from the clock (S `exports/hms_grid.py:1-27`, `278-324`, `343`, `413`; contracts §35.2, S `docs/contracts.md:2837-2863`). P format `hms-grid` writes one `Precipitation` grid per catalog storm, `grid_modified_time` required (P `src/stochastics_plugin/actions/export_event.py:580-624`; P `docs/stubs.md:22`, `44`) | partial | S, S equal; P writes no `Temperature` grid records, so the `.grid` matches storm-cloud's only for precipitation-only catalogs | HYDRO-2362 |
| B5 | Storm centre in the grid: the centroid of the watershed at its max-transpose placement (item geometry, lon/lat), projected to USGS Albers in **US survey feet** and written with Python `str(float)` (SH `stormhub/met/aorc/aorc.py:249-250`; SC `src/actions/create_grid_file.py:37-53`, `56-69`, `130-133`, `157-162`, `209`) while the DSS grids are SHG metres (SH `stormhub/met/consts.py:15-16`) and M's fishnet path assumes EPSG:5070 metres (M `actions/stratifiedlocations.go:203-204`) | S projects centres onto Albers in US survey feet (default) or the metre SHG projection (`STORM_CENTER_UNITS`, `storm_center_from_lonlat`; S `exports/hms_grid.py:58-86`, `243-275`), and the `storms.csv` sidecar records the unit (S `docs/contracts.md:2813-2829`); S states that which unit HEC-HMS expects is open (S `exports/hms_grid.py:24-27`). P takes `storm_center_unit` (default `us-survey-foot`) and uses as a storm's own centre the centre of its source placement's cell, projected from the catalog grid's CRS (P `src/stochastics_plugin/actions/export_event.py:372-376`, `599-619`; P `src/stochastics_plugin/schemas/export-event.schema.json:25`) | partial | S, the writer takes an explicit unit; the HEC-HMS unit is still unresolved (PP §11 Q4), and P's centre (source-placement cell) is not storm-cloud's (moved watershed centroid), so P's `.grid` centres differ from storm-cloud's | HYDRO-2362, HYDRO-2371 |
| B6 | STAC: `catalog.json`, a storm collection per duration, one item per ranked storm (`aorc:statistics`, `aorc:transform`, `aorc:max_precip_location`, point geometry), collection assets `ranked-storms.csv`, summary statistics, watershed-centroid and max-precip feature collections (SH `stormhub/met/storm_catalog.py:1568-1616`, `1617-1727`; SH `stormhub/met/aorc/aorc.py:236-274`) | `exports.stac.write_storm_catalog` / `storm_catalog_documents` write stormhub's tree (catalog, hydro domains, `<D>hr-events` collection, items, both GeoJSON summaries), equal to a stormhub `6819c65` tree key for key except the domain items' `datetime`, plus checksummed export assets (S `exports/stac.py:579`, `790`, `906`; contracts §11.3, S `docs/contracts.md:1060-1108`). P `build-catalog` output `stac` writes that tree from its own tables and lists the blob as a checksummed asset; `export-event` format `stac-item` writes one standalone item per event with every file it wrote (P `src/stochastics_plugin/actions/_stac.py:1-25`, `158-174`; P `src/stochastics_plugin/actions/build_catalog.py:265-269`) | partial | S, S equal; P leaves out `aorc:transform` and `aorc:max_precip_location` (the statistics table carries neither, P `src/stochastics_plugin/actions/_stac.py:17-20`) | HYDRO-2367 |
| B7 | Thumbnails: `<item_id>.thumbnail.png`, matplotlib `Spectral_r`, accumulation in inches with `vmax = scale_max` (12), outlines of the valid region, the home and the transposed watershed; STAC asset role `thumbnail` (SH `stormhub/met/aorc/aorc.py:276-336`, SH `stormhub/met/storm_catalog.py:704-772`) | `exports.thumbnails.write_storm_thumbnail` draws the same picture (not the same PNG bytes) behind the `plots` extra (S `exports/thumbnails.py:1-15`, `28`, `90`; S `pyproject.toml:66`; S `docs/contracts.md:1106-1108`) | partial | S, S equal; P writes no thumbnails and lists no `thumbnail` asset (P `src/stochastics_plugin/actions/_stac.py:18-20`, `173`), and the image installs no `plots` extra (P `Dockerfile:32`) | HYDRO-2367 |
| B8 | NetCDF: none in storm-cloud | contracts §11.2 RainyDay2 archive, writer `exports.rainyday.export_rainyday_archive` (S `exports/rainyday.py:604`, `668`; S `docs/contracts.md:1024-1058`); P format `netcdf` (P `src/stochastics_plugin/actions/export_event.py:872-900`) | exceeds (plan, not parity) | M, done | HYDRO-2364 |
| B9 | Per-subbasin precipitation-gauge DSS for HMS: none in storm-cloud | sub-basin hyetograph kernel (S `transposition/kernels.py:872`); `exports.dss.write_gage_series` writes `PRECIP-INC` and `TEMPERATURE` series, profile `hms-gage-dss` (SD §7.6; S `exports/dss.py:18-22`, `929`; S `docs/contracts.md:1007-1014`); P writes them from an optional `sub_basin_hyetographs` CSV (P `src/stochastics_plugin/actions/export_event.py:817-827`) | partial (plan) | S, writer done; the hyetograph CSV has no producer in the plugin chain yet (P `docs/stubs.md:32-33`) | HYDRO-2361, HYDRO-2321 |
| B10 | Output layout uploaded under `output_path`: `catalog.json` tree, `data/*.dss`, `catalog.grid` (SC `src/actions/upload_outputs.py:45-67`) | P: `build-catalog` publishes the blob, reports, chunk cache and `stac` tree as separate outputs; `export-event` writes one directory per job with a subdirectory per format, the `.grid` naming DSS files below `grid_dss_directory` (default `data`) (P `README.md:45`, `48`; P `src/stochastics_plugin/actions/export_event.py:956-977`, `620`); S `stormhub-tree` layout (S `docs/contracts.md:959-965`) | partial | S, every piece exists but no step assembles storm-cloud's single tree (`catalog.json`, `data/*.dss`, `catalog.grid` under one root) | HYDRO-4002, HYDRO-4005 |

### C. Inputs, data access, forced dates

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| C1 | Inputs: first input's paths `watershed` and `transposition`, GeoJSON (Feature, FeatureCollection or bare geometry) (SC `src/plugin.py:89`, `176-184`; SC `src/actions/download_inputs.py:39-60`, `76-98`) | `catalog.readers.read_geojson_polygon`, `read_geopackage_polygon`, `read_wkb_polygon`, with reprojection (S `catalog/readers.py:1-16`, `184`, `250`, `421`) | exceeds | S | HYDRO-4001 |
| C2 | Credentialed AORC mirror: CC profile `AORC` -> `AORC_AWS_*` env -> `AORC_S3_KEY/SECRET/ENDPOINT/REGION` and `AORC_S3_BASE_URL = s3://<bucket>[/<AORC_S3_PREFIX>]`, applied at import before stormhub reads it; `s3fs` with key, secret, endpoint, region (SC `src/aorc_env.py:1-53`, SC `src/plugin.py:8-11`, SC `manifest.example.json:18-25`; SH `stormhub/met/zarr_to_dss.py:327-353`) | `archive.s3.S3ObjectSource`: `HttpObjectSource` with every request signed by SigV4 (standard library only), endpoint, region, prefix, path-style, session token, renewed credentials, redirects refused, credentials never logged (S `archive/s3.py:1-19`, `218-260`); `from_environment` reads stormhub's `AORC_S3_*` names with the `AORC_AWS_*` profile names as fallback (S `archive/s3.py:352-360`). P `aorc_source: signed-mirror` on `build-catalog` and `export-event`: the `AORC` profile or, without static keys, the job role through boto3; the source is left out of the run key (P `src/stochastics_plugin/actions/_aorc_source.py:1-21`, `75-106`, `127`, `168`; P `src/stochastics_plugin/actions/build_catalog.py:119-130`) | exceeds | S | HYDRO-2365 |
| C3 | Mirror population: not in SC (the preflight hint points at a `mirror` command that `run.py` lacks, SC `src/actions/aorc_preflight.py:125-130`, SC `run.py:112-120`) | the verbatim chunk cache is a byte-identical partial store (S `archive/cache.py:1-14`; contracts §3.2, S `docs/contracts.md:219-236`); P publishes the cache `build-catalog` filled as its `aorc_cache` output (P `src/stochastics_plugin/actions/build_catalog.py:262-264`; P `src/stochastics_plugin/actions/_archive.py:74-96`) | exceeds | S, publishing the cache tree to a mirror bucket is a sync, not a computation; no tool does that sync | HYDRO-2365 |
| C4 | `specific_dates` (JSON array of strings): **replaces** the generated date range as the candidate set, which is then ranked and cut to `top_n_events` like any scan (SH `stormhub/met/storm_catalog.py:1663-1668`, `1679-1701`; SC `src/actions/process_storms.py:74-76`); the README calls it "force-include" (SC `README.md:45`), which the code does not do | `stochastics archive catalog --forced-dates` with two modes: `enter` (default; forced storms enter, the ranking fills the rest) and `replace-candidates` (storm-cloud's semantics), the forced-storms record `stochastics.forcing.forced-storms` 1.0 (S `archive/assemble.py:752-769`, `817`, `1022`, `1239-1290`; S `archive/storms.py:1-6`, `210-229`; S `cli/catalog.py:23-29`, `224`; contracts §36, S `docs/contracts.md:2894-2946`); P passes `forced_dates`, `forced_mode` (default `enter`), `forced_arrival_rate` and publishes the record as `forced_storms` (P `src/stochastics_plugin/actions/build_catalog.py:9-13`, `89-98`, `141-149`, `213-233`; P `src/stochastics_plugin/schemas/build-catalog.schema.json:39`) | exceeds | S | HYDRO-2366 |
| C5 | Payload validation: required attributes, every attribute a string, formats (date, positive int, non-negative float, JSON list), required input keys (SC `src/plugin.py:88-185`) | P: one JSON Schema 2020-12 per action, string attributes coerced to the declared type, every error reported with its JSON pointer, defaults applied after validation, exit 2 (P `src/stochastics_plugin/validation.py:1-12`, `81`, `164`; P `src/stochastics_plugin/schemas/`); unsupported requests refused before any input is fetched (P `docs/stubs.md:3-7`) | exceeds | S | HYDRO-4002, HYDRO-4007 |

### D. Runtime: workers, failures, exit codes, upload

| # | storm-cloud behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| D1 | Worker count: payload `num_workers` > env `CC_NUM_WORKERS` > cgroup v2 `memory.max` // 3072 MiB > 1 (SC `src/worker_sizing.py:22-63`); DSS pool `min(work, that)` unless `DSS_WORKERS` (SC `src/actions/convert_to_dss.py:108-120`); rolling scan caps by cgroup or `/proc/meminfo` (SC `src/actions/rolling_scan.py:256-380`) | S: `default_year_workers` takes an explicit `available_bytes` (S `archive/scan.py:1077-1122`), and the statistics runner sizes from `psutil.virtual_memory().available` when no worker count is given (S `archive/mirror/stats.py:1622`, `1723-1726`). P: payload `worker_count` > `CC_NUM_WORKERS` > the cgroup v2 or v1 memory and CPU limits over `memory_per_worker_megabytes` (default 3072), capped by the CPUs the process may use, and numba threads capped likewise; the count is passed as `--workers` to every archive command (P `src/stochastics_plugin/worker_sizing.py:1-20`, `37`, `126`, `170-237`, `249-296`; P `src/stochastics_plugin/runtime.py:409-410`; P `src/stochastics_plugin/actions/build_catalog.py:115-148`) | exceeds | S | HYDRO-4002 |
| D2 | Thread caps `DASK_SCHEDULER=synchronous`, `OMP/OPENBLAS/MKL/NUMEXPR_NUM_THREADS=1`; `spawn` start method forced (fork deadlocks on fsspec) (SC `Dockerfile:29-35`, SC `src/plugin.py:69-77`, SC `src/actions/convert_to_dss.py:122-127`) | `scan` shares FFT threads across year workers (S `archive/scan.py:698-706`); no dask, no fsspec; P image sets `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS` to 1 (P `Dockerfile:67-72`) and caps numba threads (P `src/stochastics_plugin/worker_sizing.py:211`) | exceeds | S, `NUMEXPR_NUM_THREADS` is not set | HYDRO-4002 |
| D3 | Failure tolerance: DSS conversion and grid entries fail the action only when all fail or the failed share exceeds `DSS_MAX_FAILURE_RATIO` / `GRID_MAX_FAILURE_RATIO` (0.5) (SC `src/actions/convert_to_dss.py:18-19`, `148-160`; SC `src/actions/create_grid_file.py:35`, `274-284`) | P: `export-event` writes one event per job, and any failure ends the process with a non-zero registered code (P `src/stochastics_plugin/actions/export_event.py:933-990`; P `src/stochastics_plugin/cli.py:260-268`); an event the recipe does not route is reported and skipped, not counted as a failure (P `src/stochastics_plugin/actions/export_event.py:959-962`, `980-988`) | not reproduced (decided by the code) | S, no failure ratio; see decision D4 | HYDRO-4007 |
| D4 | Exit codes 0 success, 1 interrupted, 2 `ValueError`, 3 `FileNotFoundError`, 4 any other exception (SC `src/plugin.py:80-85`, `282-296`); registry code 4 means "transient, retryable" (CS `standards.md:232-246`), so a processing failure is reported as retryable | P: the registry codes 0 to 7 with retryable 4 and 5, one `classify` over plugin errors, memory and disk, botocore, urllib3, .NET, engine, HTTP and numerical failures; an unexpected exception is 1 (P `src/stochastics_plugin/exit_codes.py:1-23`, `39-54`, `210-226`; P `src/stochastics_plugin/errors.py:24-172`) | exceeds | S | HYDRO-4007 |
| D5 | SIGTERM/SIGINT: finish the current action, then exit 1 (SC `src/plugin.py:194-203`, `220-224`, `285-287`) | P: SIGTERM and SIGINT raise `TerminationRequested` at once, which exits 4 (retryable) after one terminal log record; no output is promoted before the action finishes, and a retry republishes staged outputs (P `src/stochastics_plugin/cli.py:155-162`, `244`, `260-268`; P `src/stochastics_plugin/errors.py:109`; P `src/stochastics_plugin/runtime.py:487-489`) | equal | S, meets STD-PLG-012 (CS `standards.md:248-250`); P stops mid-action where storm-cloud finishes the action | HYDRO-4007 |
| D6 | Logging: JSON lines when `LOG_FORMAT=json`, else stormhub's logger; level from `LOG_LEVEL` (SC `src/plugin.py:35-66`) | P: the SDK logger (`cc.logger.initLogger`), level from `CC_LOGGING_LEVEL`, identity fields appended as `key=value`, UTC timestamps with `Z`, errors to standard error (P `src/stochastics_plugin/logging_setup.py:1-11`, `27-30`, `77-118`) | equal | S, structured per STD-PLG-020/022; no JSON-lines mode | HYDRO-2369 |
| D7 | Upload: every file under the catalog directory, to every output data source, key `<output_path>/<relative path>`, 3 attempts with 2 s doubling backoff (SC `src/actions/upload_outputs.py:14-67`) | P: every declared output to its own data source key, through temporary keys, promotion and a marker last; a directory output is its files plus a `.files.json` index (P `src/stochastics_plugin/checkpoint.py:1-22`, `310-347`; P `src/stochastics_plugin/runtime.py:508-522`); a transient S3 failure exits 4 (P `src/stochastics_plugin/exit_codes.py:120-138`) | partial | S, the commit exceeds storm-cloud's on integrity; missing is an in-process retry around the upload (P `src/stochastics_plugin/storage.py:459-471` calls the SDK session once; a failed upload fails the job and the platform retry resumes from the staged outputs) | HYDRO-4002, HYDRO-4005 |
| D8 | Image `amazonlinux:2023`, user `stormhub` uid 1000, editable stormhub install, `hecdss>=0.1.25` (SC `Dockerfile:1-38`, SC `requirements.txt:7`) | P image `python:3.12-slim` with the .NET 10.0.11 runtime, non-root user `stochastics` uid 1000, Stochastics installed from one recorded commit with the `archive,catalogs,domain,geo,netcdf` extras under a constraints file that pins `hecdss==0.1.33` (P `Dockerfile:8-16`, `30-32`, `47-59`, `66`; P `constraints/linux-py312.txt:14`) | equal | S, done | HYDRO-4000 scope, HYDRO-2353 |

## Prior audit findings, checked

The verdict is the 2026-10-22 check; the last column is the code at S `c4bff61` and P `b8b58b0`.

| Finding (program owner) | Verdict | Evidence | State on 2026-10-24 |
|---|---|---|---|
| Stochastics already exceeds storm-cloud on compute | **confirmed** | A1-A7: hourly scan versus 24-hourly candidates, exact stormhub statistics and ranking mirrors, verbatim cache, retries | unchanged |
| Gap: DSS precipitation + temperature export | **confirmed, and split**: precipitation is M (contract already written); temperature is L (no gridded temperature extraction, no contract text, cache layout names precipitation only) | B1, B2 | closed: both writers, the temperature extractor and the §11.1 temperature text exist (S `exports/dss.py:1-40`; S `archive/mirror/extract.py:1582`; S `docs/contracts.md:974-983`); §3.2 still names precipitation only |
| Gap: HMS `.grid` | **confirmed**, plus an unresolved storm-centre unit (US survey feet in storm-cloud versus metres elsewhere) | B4, B5 | writer closed (S `exports/hms_grid.py:343`); P writes precipitation grids only; the unit is a parameter defaulting to US survey feet and still open (S `exports/hms_grid.py:24-27`) |
| Gap: STAC and thumbnails | **confirmed** | B6, B7 | closed in S (S `exports/stac.py:906`; S `exports/thumbnails.py:90`); P writes the tree and per-event items without thumbnails, `aorc:transform` or `aorc:max_precip_location` |
| Gap: credentialed S3 mirror | **confirmed, narrowed**: Stochastics reads any anonymous HTTPS mirror today; missing are signed reads and credential plumbing | C2, C3 | closed: SigV4 reads (S `archive/s3.py:218`) and the plugin's `signed-mirror` route (P `src/stochastics_plugin/actions/_aorc_source.py:168`) |
| Gap: forced storm dates | **corrected**: storm-cloud's `specific_dates` replaces the candidate dates and is still ranked and truncated; it does not force inclusion, despite its README | C4 | closed: both semantics, `enter` the default (S `archive/assemble.py:752-756`) |
| cgroup worker sizing belongs in the plugin | **confirmed**: the package already takes `available_bytes`; the plugin derives it from `memory.max` | D1 | done in P, which passes a worker count rather than `available_bytes` (P `src/stochastics_plugin/worker_sizing.py:249-296`) |
| Not in the prior list | DSS file naming with `por_rank` and fixed `st1`; failure-ratio tolerance; exit-code 4 mislabelled as retryable; upload with retry; action checkpoint and cache-directory policy; no licence on storm-cloud | B3, D3, D4, D7, A8, Licences | naming, exit codes and the action checkpoint done (B3, D4, A8); no failure ratio (D3); upload without an in-process retry (D7); compute resume across attempts open (A8) |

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
- Stochastics' `write_grid_file` schema `hms-4.11` reproduces this writer byte for byte on its fixtures, with the
  modified time supplied by the caller (S `exports/hms_grid.py:5-11`; S `docs/contracts.md:2841-2845`, `2858-2860`).

## Decision candidates for the owner

| # | Question | Evidence | State in the code |
|---|---|---|---|
| D1 | Storm-centre unit and CRS in HMS grid and met files: US survey feet (storm-cloud) or metres (SHG grids, M fishnets)? This decides every `Storm Center` value Stochastics writes. | B5; PP §11 Q4 | open: both units are offered and US survey feet is the default in S and P (S `exports/hms_grid.py:84`, `243`; P `src/stochastics_plugin/schemas/export-event.schema.json:25`); S records the HEC-HMS expectation as an open question (S `exports/hms_grid.py:24-27`) |
| D2 | DSS file and grid naming: keep `<YYYYMMDD>_<D>hr_st<k>_r<rank>` (what M and R parse) or the §11.1 `<YYYYMMDD>.dss`; and the case of `st`. | B3; M `actions/full_simulation_sst.go:274`, `281-287` | taken: storm-cloud's names are the default layout, lower-case `st<k>` with `k` default 1, and `<YYYYMMDD>.dss` stays as `flat` (S `exports/dss.py:79-81`, `657-711`; S `docs/contracts.md:959-963`; P `src/stochastics_plugin/schemas/export-event.schema.json:44`) |
| D3 | Temperature in the DSS export: same window and grid as precipitation (storm-cloud), or omitted when the HMS model uses no gridded temperature. | B2 | taken: when written, temperature shares the precipitation's window start and SHG grid and covers the precipitation's steps only (S `exports/dss.py:714-730`; S `docs/contracts.md:974-983`); P makes it optional and off by default (P `src/stochastics_plugin/schemas/export-event.schema.json:45`) |
| D4 | Partial-failure policy for multi-storm exports: storm-cloud tolerates up to 50 % failed storms and still exits 0; STD-PLG-010 forbids exit 0 on a degraded run (CS `standards.md:228-231`). | D3 | taken by structure: P exports one event per job and any failure exits non-zero (P `src/stochastics_plugin/actions/export_event.py:933-990`; P `src/stochastics_plugin/cli.py:260-268`) |
| D5 | Forced dates: union with the ranked top N, or a replacement candidate list as storm-cloud does. | C4 | taken: both, `enter` (forced storms enter, the ranking fills the rest) the default and `replace-candidates` as storm-cloud does (S `archive/assemble.py:752-756`; S `docs/contracts.md:2909-2921`; P `src/stochastics_plugin/schemas/build-catalog.schema.json:39`) |
| D6 | STAC scope: full stormhub parity (feature collections, thumbnails) or the §11.1 minimum. | B6, B7 | S: full stormhub parity (S `docs/contracts.md:1060-1108`); P: the tree with feature collections but no thumbnails, `aorc:transform` or `aorc:max_precip_location` (P `src/stochastics_plugin/actions/_stac.py:17-20`); whether P should add them is open |
