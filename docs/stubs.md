# Stubs: requests the engine cannot serve yet

The plugin computes nothing itself. Where Stochastics lacks the function a request needs, or the plugin has no
input contract yet for an engine function, the action raises `UnsupportedRequestError`: exit code 2
(configuration: unsupported request), a terminal log record naming the missing function and the HYDRO issue that
delivers it. Every stub except the `seeds.json` one is raised while the payload is validated, before any input is
fetched or any action runs; the `seeds.json` stub first reads and checks the seeds, so a malformed `seeds.json` is
still reported as an input error (exit code 3).

| Action | Request | Missing | HYDRO issue | Lights up when |
|---|---|---|---|---|
| `sample-events` | `seed_source: seeds-json` (the `cc-per-event` stream layout, split design §9.3) | A Stochastics generator of `cc-per-event` recipes: the composer of the folded stream names `f"{name}#{high}"` from `split_cc_seed` (the stream registry lists `{name}#{high}` as reserved, "nothing composes the name yet") and generators that accept `cc_seeds` (`generate_sst_fixed_quota` takes a master seed only) | HYDRO-1334 | `stochastics_plugin.seeds.require_cc_per_event_generator` is replaced by the engine call |
| `resample-catalog` | `seed_source: seeds-json` (`realization_seed` for the `Catalog.Uncertainty` draw) | The same composer | HYDRO-1334 | as above |
| `sample-events` | `recipe_design_family: rainfall-frequency` (Mode 2) | Not an engine gap: `stochastics.recipe.rainfall.generate_rainfall_frequency` exists, but it needs a frequency curve, a magnitude stratification and pattern summaries, and the plugin has no input contract (files, schema) for them yet | HYDRO-4004 | the plugin defines those inputs |
| `export-event` | any HEC format on a Stochastics build without `stochastics.exports` (or without one of the public functions the plugin calls); `hms-bias-grid` without `stochastics.normalization`; `stac-item` without `stochastics.exports.stac` | the module or function, named in the message | HYDRO-2361 to HYDRO-2364 by format; HYDRO-2360; HYDRO-2367 | a build from commit `3fd72fb` (o3/integration-3) or later |
| `build-domain` | `domain_method: slam` | `stochastics.domain` (SLAM-SIGSIM vendored) | HYDRO-2368 | the module exists and the action calls it |

## How export-event calls the export writers

There is no common entry point: `export-event` calls each module's public functions (the scaffold's guessed
`export_event(...)` is gone). `ENGINE_EXPORTERS` in `src/stochastics_plugin/actions/export_event.py` lists, per
format, the module, the functions it calls and the HYDRO issue; a build without them is the stub of the last row
above.

| Format | Functions | Inputs beyond the recipe and catalog | Required attributes |
|---|---|---|---|
| `storms-csv` | `storms_csv.storms_rows_from_recipe`, `crs_sidecar`, `write_storms_csv` (7 columns, `storms.weights.csv`, `storms.crs.json`) | none | `basin_path_template` |
| `hms-grid` | `hms_grid.GridRecord`, `storm_file_name`, `write_grid_file` (`hms-4.11` default); `dss.grid_pathname` | none | `grid_manager_name`, `dss_area_name`, `grid_modified_time` |
| `hms-met` | `hms_met.rewrite_met`, `rewrite_control`, `read_control_start`, `time_shift_minutes` | `meteorologic_model`, `control_specification` | `event_index` |
| `dss-precipitation` | `dss.grids_from_extracted_storm`, `grids_from_extracted_temperature`, `export_storm` (storm-cloud layout default), `write_gage_series`; `archive.mirror.extract.StormExtractor`, `TemperatureExtractor`; with a normalization record `normalization.read_normal_grid`, `storm_displacement`, `normalized_shg_grids` | `domain/sampling_map` and AORC chunks (`aorc_cache`, the cache `build-catalog` published, or `domain/geometry` for the archive fallback); optional `sub_basin_hyetographs`; with a normalized catalog `normalization_record`, `normal_grid`, `watershed`, `transposition_domain` (and `source_catalog` for `dss_grid_source: catalog`) | `event_index`, `dss_area_name` |
| `netcdf` | `rainyday.export_rainyday_archive` | `domain/geometry` and AORC chunks | `event_index`, or `rainyday_first_day` and `rainyday_last_day` |
| `hms-bias-grid` | `normalization.require_bias_grid_file` (the staged file's SHA-256 against the record) | `normalization_record`, `normal_grid` | `hms_applies_bias_grid: true` |
| `stac-item` | `stac.storm_item_document`, `StormItem`, `ExportFile`, `write_storm_item`, `file_checksum`, `storm_collection_id` | `catalog_stac` (the `build-catalog` `catalog/stac` tree) | `event_index` |

Inputs that neither the recipe, the catalog nor a declared data source carries are attributes: the basin path
template, the Grid Manager name, the DSS area name (stormhub passes the catalog identifier, which the blob does not
record), and the `.grid` modified time (`grid_modified_time`, required so the `.grid` is byte-stable,
cc-standards STD-DET-008). The sub-basin hyetographs have no producer in the plugin chain yet; the input is a CSV the
plugin defines (a header of sub-basin names, one row of depths per interval).

## Decisions wired in this build (owner, 2026-10-22)

- **HEC-HMS clock.** `control_start_rule: storm-start` is the default: the `.control` starts at the catalog storm's
  own historical date and the `.met` time shift is zero. The recipe's month anchor stays in `storms.csv`
  (`storm_date`) as provenance. `event-start` and `unchanged` remain explicit options.
- **DSS source.** `build-catalog` publishes its AORC chunk cache once (`catalog/aorc_cache`, with the catalog
  storms' temperature chunks when `include_temperature_chunks`); `export-event` reads it as the `aorc_cache` input
  (`aorc_chunk_source: cache-input`, the default). `aorc_chunk_source: archive` re-fetches the event's chunks as a
  fallback.
- **`.grid` time.** `grid_modified_time` is required with `hms-grid`; no writer reads the clock.

## Isopercentile normalization (HYDRO-2360)

`prepare` with a `normal_grid` input normalizes the catalog (`read_normal_grid`, `normalize_catalog`) and prepares
the kernels on the normalized catalog. The normalized blob is the `normalized_catalog` output and its record
(contract `stochastics.normalization.isopercentile` 1.0) the same output's `record` path, beside the blob: the blob
cannot carry the record yet (the catalog has no field for the climatology-adjustment producer). `sample-events`
samples the normalized blob. `export-event` declares the record as `normalization_record`:

- `applied_by: stochastics`: the DSS storm is scaled cell by cell by the engine's isopercentile ratio of the
  event's placement (`storm_displacement` over the placement region of `watershed` and `transposition_domain`);
  HEC-HMS applies no bias grid (`hms_applies_bias_grid: false`).
- `applied_by: hec_hms`: the raw storm is written and `hms-bias-grid` stages the `normal_grid` file unchanged after
  `require_bias_grid_file` checks its SHA-256 against the record (`hms_applies_bias_grid: true`).
- The normal grid must cover the transposition domain and every cell a placement moves a storm's footprint to:
  `read_normal_grid` warps it onto the catalog grid and refuses a grid it does not cover, and with
  `normalization_outside_grid: refuse` (the default, owner 2026-10-22) the engine refuses a storm cell the event's
  placement moves off the catalog grid. A catalog whose grid is only its storms' covering grid therefore refuses
  every moved storm; the catalog grid has to reach beyond the transposition domain by the storms' reach.
  `payloads/isopercentile.payload.json` normalizes `shg-storms-wide.pyhcatlg` (the fixture storms on a grid two cells
  wider on every side) by a normal grid over that grid and exports with `refuse`; every event of its recipe exports.
  `unit_ratio` leaves moved-off cells unscaled.
- Refused (exit 2): normalizing a catalog that already carries a climatology adjustment; a run whose
  `hms_applies_bias_grid` would apply the ratio twice or never (`require_single_application`); `hms-bias-grid` for
  a record applied by Stochastics; a DSS export of a normalized catalog without its record; a storm cell moved off
  the catalog grid unless `normalization_outside_grid: unit_ratio`. A record, normal grid or source catalog that is
  not the one the record names is an input error (exit 3).

The scaling is the engine's `normalized_shg_grids` (the grid-level twin of `normalized_storm_block`, bit-equal to it
on every cell with data; tested), and the cache and catalog routes are bit-identical. How HEC-HMS is told to apply a bias
grid in an SST run is a HEC question (HYDRO-2371); `hms_applies_bias_grid` records the run's setting until the
`.met` key is known.

## STAC metadata (HYDRO-2367)

`build-catalog`'s optional `catalog/stac` output is the catalog's STAC tree as a stormhub build publishes it,
written by `stochastics.exports.stac.write_storm_catalog`: `catalog.json`, `hydro_domains/` (the watershed and the
transposition region from the `watershed` and `transposition_domain` GeoJSON inputs in longitude and latitude, and
the valid transposition region from the scan geometry), `<D>hr-events/collection.json`, one item per catalog storm
(`<D>hr-events/<rank>/<rank>.json`: rank, window, `aorc:statistics` and the moved watershed centroid from the run's
`storm-stats.csv`), `ranked-storms.csv` and the two GeoJSON summaries. The collection lists the blob as the asset
`catalog_blob` with its `file:checksum` (SHA-256 multihash) and `file:size`. `stac_created_time` (required) dates
the domain items, so the tree never reads the clock. A stormhub event tree (`catalog_source: stormhub-tree`) carries
its own items and is refused.

`export-event`'s `stac-item` format writes one standalone item per event, `stac-item/<stem>-event-<index>.json`: the
catalog tree's item of the event's storm (from the `catalog_stac` input; its collection's `catalog_blob` checksum
must be the `catalog` input's, or the `source_catalog`'s for a normalized catalog), rebuilt by
`storm_item_document` with every file the run wrote as an asset with `file:checksum` and `file:size`. One item per
event, not a collection per run: each export-event job is one CC event with one immutable output directory, and
the item lists exactly that directory's files; a collection of every event would need a fan-in step.

## Signed AORC mirror (HYDRO-2365)

`aorc_source: signed-mirror` (`build-catalog`; `export-event` with `aorc_chunk_source: archive`) reads AORC from a
credentialed bucket with signed requests (`stochastics.archive.s3.S3ObjectSource`); `noaa-anonymous` (the default)
reads the public bucket. Credentials come from the cloud-compute `AORC` credentials profile (`AORC_AWS_ACCESS_KEY_ID`,
`AORC_AWS_SECRET_ACCESS_KEY`, optional `AORC_AWS_SESSION_TOKEN`; stormhub's `AORC_S3_*` names also work) or, without
static keys, from the job role through boto3's default chain, consulted on every signed attempt. Never from an
attribute (the schemas take none), a log record or a run identity. The location: `AORC_AWS_S3_BUCKET` (or
`AORC_S3_BASE_URL`), `AORC_S3_PREFIX`, `AORC_AWS_DEFAULT_REGION`, `AORC_AWS_ENDPOINT`, and `AORC_S3_ALLOW_HTTP=true`
for a plain-http endpoint (the local loop). `archive_base_url` with the mirror is refused. The plugin fetches through
the engine's `StoreFetcher` with that source (the steps of `stochastics archive fetch`, whose own `--source s3`
cannot take the job-role credential function). `aorc_source` is left out of the run identity: the cache records the
same bytes and the canonical NOAA source either way, so the mirror route has the anonymous route's run key and
finds its checkpoint.

## Not stubs, but not wired

- Arrival-rate calibration (`stochastics.transposition.rate.ArrivalRateCalibrator`) needs observed annual-maximum
  anchors from the archive products; `prepare` reports the catalog's operative rate and the design's stratum
  masses but does not calibrate. A `calibrate-rate` option needs an input contract first.
- The `stormhub-tree` DSS layout (`export_storm(layout="stormhub-tree")`) needs each storm's STAC statistics and
  centroid, which the catalog blob does not carry; `dss_layout` offers `storm-cloud` and `flat`.
- `dss_grid_source: catalog` wraps the catalog block with no missing values in observed cells (the blob records no
  per-storm missing count); a catalog built with missing observed values writes 0 mm where stormhub writes the DSS
  undefined value. `aorc-cache` (the default) re-extracts with the engine's `missing_mask`, so such storms export
  exactly.
- Forced storm dates (`build-catalog` `forced_dates`, `forced_mode`, `forced_arrival_rate`) are passed to
  `stochastics archive catalog`; the forced-storms record (`stochastics.forcing.forced-storms` 1.0) is the
  `catalog/forced_storms` output. No later action reads it yet: the arrival-rate calibrator and the bootstrap
  multiset rate would read it once Stochastics accepts it (forced-dates notes, consumer edits 1 and 2).
- STAC fields left out (HYDRO-2367): `aorc:transform` (the statistics table carries no placement shift),
  `aorc:max_precip_location` (Stochastics does not compute it; stormhub finds it on the native AORC grid) and the
  storm thumbnails (`stochastics.exports.thumbnails` needs each storm's native-grid accumulation and the `plots`
  extra, which the image does not install). The items list no `thumbnail` asset, so no link dangles.
- The valid transposition region of the STAC tree is polygonized by the plugin (`_stac.valid_transposition_region`):
  stormhub's union of the kernel footprints at the valid stride-4 placements, which the engine's `statistics_grid`
  builds but does not return; a test checks the polygon's all-touched mask equals the engine's statistics region.
- `build-domain` has no `aorc_source`: its probe download runs `stochastics archive geometry`, whose `--source s3`
  reads only the process environment (the job-role route needs a source object the command cannot take).
- The materialization adapter (`stochastics.forcing.materialized` 1.0, split design §7.6) is planned in
  Stochastics (G5); `export-event` will gain its profiles when it exists.
