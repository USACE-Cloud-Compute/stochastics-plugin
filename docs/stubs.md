# Stubs: requests the engine cannot serve yet

The plugin computes nothing itself. Where Stochastics lacks the function a request needs, or the plugin has no
input contract yet for an engine function, the action raises `UnsupportedRequestError`: exit code 2
(configuration: unsupported request), a terminal log record naming the missing function and the HYDRO issue that
delivers it. Every stub is raised while the payload is validated, before any input is fetched or any action
runs.

| Action | Request | Missing | HYDRO issue | Lights up when |
|---|---|---|---|---|
| `export-event` | any HEC format on a Stochastics build without `stochastics.exports` (or without one of the public functions the plugin calls); `hms-bias-grid` without `stochastics.normalization`; `stac-item` without `stochastics.exports.stac`; `volume-hydrograph`, or a flow series of `chain-gages`, without `stochastics.exports.dss.write_flow_series` or `stochastics.exports.hms_gage` | the module or function, named in the message | HYDRO-2361 to HYDRO-2364 by format; HYDRO-2360; HYDRO-2367; HYDRO-5551 for the flow writers | a Stochastics build that provides the module (every build `scripts/stage_stochastics.py` stages does) |
| `sample-events` | `transposition_generator` `iid-events`, `annual-maxima` or `parent-events` with `uncertainty_mode` `FullUncertainty` or `Predictive`, or with `catalog_uncertainty` | the knowledge-uncertainty modes of `generate_sst_iid`, `generate_sst_annual_maxima` and `generate_sst_parent_events` (PointEstimate only) | HYDRO-2311 | a Stochastics build whose event-sampler generators take a mode and knowledge sources |

## How export-event calls the export writers

There is no common entry point: `export-event` calls each module's public functions. `ENGINE_EXPORTERS` in `src/stochastics_plugin/actions/export_event.py` lists, per
format, the module, the functions it calls and the HYDRO issue (`GAGE_EXPORTERS` the flow-series and gage-file
writers); a build without them is the stub of the first row above.

| Format | Functions | Inputs beyond the recipe and catalog | Required attributes |
|---|---|---|---|
| `storms-csv` | `storms_csv.storms_rows_from_recipe`, `crs_sidecar`, `write_storms_csv` (7 columns, `storms.weights.csv`, `storms.crs.json`) | none | `basin_path_template` |
| `hms-grid` | `hms_grid.GridRecord`, `storm_file_name`, `write_grid_file` (`hms-4.11` default); `dss.grid_pathname` | none | `grid_manager_name`, `dss_area_name`, `grid_modified_time` |
| `hms-met` | `hms_met.rewrite_met`, `rewrite_control`, `read_control_start`, `time_shift_minutes` | `meteorologic_model`, `control_specification` | `event_index` |
| `dss-precipitation` | `dss.grids_from_extracted_storm`, `grids_from_extracted_temperature`, `export_storm` (storm-cloud layout default), `write_gage_series`; `archive.mirror.extract.StormExtractor`, `TemperatureExtractor`; with a normalization record `normalization.read_normal_grid`, `storm_displacement`, `normalized_shg_grids` | `domain/sampling_map` and AORC chunks (`aorc_cache`, the cache `build-catalog` published, or `domain/geometry` for the archive fallback); optional `sub_basin_hyetographs`; with a normalized catalog `normalization_record`, `normal_grid`, `watershed`, `transposition_domain` (and `source_catalog` for `dss_grid_source: catalog`) | `event_index`, `dss_area_name` |
| `netcdf` | `rainyday.export_rainyday_archive` | `domain/geometry` and AORC chunks | `event_index`, or `rainyday_first_day` and `rainyday_last_day` |
| `hms-bias-grid` | `normalization.require_bias_grid_file` (the staged file's SHA-256 against the record) | `normalization_record`, `normal_grid` | `hms_applies_bias_grid: true` |
| `stac-item` | `stac.storm_item_document`, `StormItem`, `ExportFile`, `write_storm_item`, `file_checksum`, `storm_collection_id` | `catalog_stac` (the `build-catalog` `catalog/stac` tree) | `event_index` |
| `volume-hydrograph` (alone, no catalog) | `apply.hydrograph.write_volume_event`, `apply.secondaries` (every decided secondary); `dss.write_flow_series`, `flow_series_window`; `hms_gage.GageRecord`, `write_gage_file`; `hms_met.rewrite_control` with a control specification | `hydrograph_patterns`; with secondaries `secondary_patterns` (copula-linked) and `record` (seasonal); optional `control_specification` | `event_index`, `gage_modified_time`; with secondaries `secondary_gages`, and `record_table` for seasonal ones |
| `chain-gages` (alone, no catalog) | `apply.chains.gather_chain`; `dss.write_gage_series` (precipitation, temperature), `write_flow_series` (flow); `hms_gage.write_gage_file`; `hms_met.rewrite_control` with a control specification | `record`; optional `control_specification` | `event_index`, `chain_gage_series`, `record_table`; `gage_modified_time` with a flow series |

Inputs that neither the recipe, the catalog nor a declared data source carries are attributes: the basin path
template, the Grid Manager name, the DSS area name (stormhub passes the catalog identifier, which the blob does not
record), and the `.grid` modified time (`grid_modified_time`, required so the `.grid` is byte-stable,
cc-standards STD-DET-008). The sub-basin hyetographs have no producer in the plugin chain yet; the input is a CSV the
plugin defines (a header of sub-basin names, one row of depths per interval).

## HEC-HMS clock, DSS source and `.grid` time

- **HEC-HMS clock.** `control_start_rule: storm-start` is the default: the `.control` starts at the catalog storm's
  own historical date and the `.met` time shift is zero. The recipe's month anchor stays in `storms.csv`
  (`storm_date`) as provenance. `event-start` and `unchanged` remain explicit options.
- **DSS source.** `build-catalog` publishes its AORC chunk cache once (`catalog/aorc_cache`, with the catalog
  storms' temperature chunks when `include_temperature_chunks`); `export-event` reads it as the `aorc_cache` input
  (`aorc_chunk_source: cache-input`, the default). `aorc_chunk_source: archive` re-fetches the event's chunks as a
  fallback.
- **`.grid` time.** `grid_modified_time` is required with `hms-grid`; no writer reads the clock.

## Isopercentile normalization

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
- The normal grid must cover the transposition domain and every cell a placement moves a storm's footprint to.
  `prepare` and `export-event` read it with `read_normal_grid(..., margin_cells=N)`: the
  catalog grid widened by N cells on every side, `normal_grid_margin_cells` when given, else the storms' reach (the
  largest row or column move `storm_displacement` gives any valid placement of the bound watershed and domain;
  both actions derive it from the same binding, so the record's normal-grid fingerprint agrees). The engine refuses
  (`normalization_outside_grid: refuse`, the default) only cells moved off the normal grid, so a
  catalog whose grid is its storms' covering grid runs under `refuse`, provided the raster covers the widened grid
  (`read_normal_grid` refuses gaps, exit 3). `payloads/isopercentile.payload.json` normalizes the covering-grid
  catalog `shg-storms.pyhcatlg` this way and every event of its recipe exports; `shg-storms-wide.pyhcatlg` (a
  catalog grid two cells wider, margin 0) is the other way to reach the same cells. `unit_ratio` leaves moved-off
  cells unscaled.
- Refused (exit 2): normalizing a catalog that already carries a climatology adjustment; a run whose
  `hms_applies_bias_grid` would apply the ratio twice or never (`require_single_application`); `hms-bias-grid` for
  a record applied by Stochastics; a DSS export of a normalized catalog without its record; a storm cell moved off
  the catalog grid unless `normalization_outside_grid: unit_ratio`. A record, normal grid or source catalog that is
  not the one the record names is an input error (exit 3).

The scaling is the engine's `normalized_shg_grids` (the grid-level twin of `normalized_storm_block`, bit-equal to it
on every cell with data; tested), and the cache and catalog routes are bit-identical. How HEC-HMS is told to apply a bias
grid in an SST run is not yet documented by HEC; `hms_applies_bias_grid` records the run's setting until the
`.met` key is known.

## SLAM transposition domains

`build-domain` with `domain_method: slam` draws SLAM transposition domains with `stochastics.domain` (derived from
SLAM-SIGSIM and slam-plugin, both MIT; their licence texts ship in `stochastics/domain/LICENSES/`), in
`stochastics_plugin.actions._slam`:

- the watershed GeoJSON (`watershed`, longitude and latitude) is read with `read_watershed`;
- the record is every day of each year's season (`record_first_year` to `record_last_year`, `season_start` and
  `season_end`, MMDD) over SLAM's search window (`search_window`: the watershed's bounding box widened by
  `search_buffer_degrees`, default 1) on the store's own coordinates. The AORC chunks come through the plugin's
  existing routes, never a new fetcher: `aorc_chunk_source: archive` (the default; `StoreFetcher` with the public
  bucket, `archive_base_url`, or the signed mirror of `aorc_source: signed-mirror`, after the budget and
  `confirm_archive_download`), or `cache-input` (the `aorc_cache` input). The chunk keys are the engine's
  `scan_chunk_keys` of each season;
- the days are written as a RainyDay archive in the work directory (`export_rainyday_archive`) and read back one at a
  time, optionally coarsened (`coarsen_to_kilometres`, `coarsen_reducer`: `coarsening_factor`, `coarsen`);
- `build_transposition_domains` runs PP2WAP, AMC, LMC and CLMPV with `storm_duration_hours` (D), `domain_mode`
  (`SIM`, `SIG` or `none`), `domain_values`, `domain_composite`, `bootstrap_trials` and `compatibility`
  (`corrected`, the default, or `slam-compatible`);
- outputs: `domain/transposition_domains`, the GeoJSON FeatureCollection `write_domain_geojson` writes (format
  `stochastics.domain.transposition-domain` 1.0, one feature per drawn domain, the run metadata as its `metadata`
  member), and optionally `domain/run_metadata` (format `stochastics.plugin.domain-run` 1.0: the run metadata, the
  record, the search-window grid, the coarsening factor, the watershed area and the gap fills).

A scan-geometry `build-domain` builds on one SLAM domain: when its
`transposition_domain` input is a SLAM file, `transposition_domain_selection` names the domain, with no default:
`similarity[:mean|median]:<size multiplier>` or `significance[:mean|median]:<level>` (for example
`similarity:mean:2`, `significance:0.05`; the composite, when given, must be the file's, and the number the
feature's `area_mult` or `GSL`). A missing, malformed or unknown selection exits 2 and lists the file's domains in
that form; a plain GeoJSON takes no selection. The chosen feature is written as a one-feature FeatureCollection named
after its identity (`transposition-domain.similarity-mean-2.geojson`) and handed to `stochastics archive geometry`
and `sampling-map`, so the geometry's own provenance (`geometry.json` `domain`: name and SHA-256) and the sampling
map's name the chosen domain; the optional `domain/domain_selection` output (format
`stochastics.plugin.domain-selection` 1.0) records the selection, the identity, the feature's properties, the SLAM
file's SHA-256 and metadata, and the chosen file's SHA-256. `payloads/build-domain-from-slam.payload.json` is the
example.

The corrected bootstrap draws from `domain_bootstrap_seed`, a run-level attribute (the stream
`TranspositionDomain:Bootstrap`; a seed past 31 bits folds its high bits into the name): build-domain runs once per
study, so the seed is not a per-event seed. `slam-compatible` uses SLAM's fixed seed 42 and refuses a seed.

Refused (exit 2): a seed missing (corrected) or given (slam-compatible), `domain_values` missing (SIM, SIG) or given
(`none`), a season that ends before it starts or holds no day, `record_last_year` before `record_first_year`, the
scan-geometry attributes (`geometry_name`, `build_sampling_map`) with `slam` and the SLAM attributes with
`scan-geometry`, an unconfirmed download, a download setting (`aorc_source: signed-mirror`, `archive_base_url`,
`confirm_archive_download: true`) with `aorc_chunk_source: cache-input`, a search window that misses the grid, every
engine refusal. A cache that
lacks a needed chunk or store is an input error (exit 3); a record year without a store, or a record day of which
no store holds a stamp (the 1979 store starts on 1979-02-01), is refused as one before any precipitation chunk is
fetched.

## Per-event seeding (Stochastics contracts revision 37)

`seed_source: seeds-json` is served by `sample-events` (both families) and `resample-catalog`: one CC event is one
recipe row (layout `cc-per-event`). The plugin reads the event's entry of `seeds.json` (`read_seed_set`; `block_seed`
required), hands it to `stochastics.random.CloudComputeSeeds.from_seed_set`, places the event with the offset
formula of the Mode 2 contract (`offset = event_number - first_event_number`, `realization_index = offset // E`,
`event_index = offset mod E`; E = strata x `events_per_stratum`, or bins x `events_per_magnitude_bin`;
`resample-catalog` takes `events_per_realization`) and calls the generator with `cc_seeds` and
`CloudComputeEvent(event_index, E, realization_index, realization_count, run_seed)` (`resample-catalog`:
`cc_knowledge_draws`). `run_seed` is a payload attribute, one value for the whole run. The recipe key carries the
event number: `recipes/<run>/events/{ENV::CC_EVENT_NUMBER}/`. `export-event` exports that one-row recipe with
`event_index` the CC event number and `first_event_number` (required) the run's: its `storms.csv` row carries the
CC event number, `first_event_number + realization_index x event_count + event_index` from the recipe's `cc_event`,
which is the `EventNumber` hms-runner matches. A whole-run recipe exported per CC event numbers its rows
`event_index + event_number_offset`, the offset defaulting to `first_event_number` when that is given (else 1), so
the row of recipe event e is CC event e + `first_event_number`.

seed-generator-plugin (bedc5f7, `seed-generator-model.go:29`) gives event n the realization seed of
`floor(n / events_per_realization)`, counted from the CC event number. Wherever the recipe reads the realization
seed (`FullUncertainty` with `catalog_uncertainty` or Mode 2, `resample-catalog`) a misaligned run is refused (exit 2) for every one of its events, at
the precheck before any input is fetched: number the CC events from 0 (`first_event_number: 0`) with
seed-generator's `events_per_realization` equal to E (`seed_generator_events_per_realization` declares it when it
differs). Elsewhere the alignment is recorded in the summary. The check models seed-generator's `RealizationModel`
(the `realization-seed-generation` action), the supported model; its `BlockModel` actions number events from 1 and
size realizations by Poisson block counts, so their `seeds.json` serves only runs that read no realization seed.

Refused (exit 2): `Predictive` with `seeds-json` (whole-run only), `realization_count` other than 1 outside
`FullUncertainty`, an event outside `[0, R x E)`, `run_seed` without `seeds-json`, a Latin hypercube with consumers
and no `run_seed` (the engine's `cc-seeds`). A seeds entry without `block_seed` is an input error (exit 3).

The fan-in is this plugin's `assemble-frequency` action over `stochastics.postprocess`
([docs/design/assemble-frequency-input-contract.md](design/assemble-frequency-input-contract.md)). Its run side is
`stochastics_plugin.cc_runs`: `cc_event_numbers` and `event_key` enumerate the run's keys from a template (no
listing), `gather_cc_events` reads each event's recipe and responses, takes the failed events from the job
statuses, and refuses (exit 3, listing the event numbers) absent events whose weights depend on their own draws
(anything but `weight-is-final` rows assembled self-normalized, e.g. `importance_weighted` Mode 2 bins); its
`table()` is `stochastics.postprocess.cc_events.event_table_from_cc_events`. `assemble-frequency` uses it for a
`cc-per-event` run, and `local-loop/fan_in.py` on the loop's per-event runs.

## Rainfall frequency, Mode 2

`recipe_design_family: rainfall-frequency` implements `docs/design/mode2-input-contract.md` in
`stochastics_plugin.actions._mode2`:

- inputs: `frequency_curve` (dispatched on its `contract`: `stochastics.frequency.curve`,
  `stochastics.frequency.tabular`, `stochastics.recipe.stored-point-mean`, `stochastics.recipe.stored-point-table`,
  each 1.0; another record exit 3), and `storm_patterns` (the `stochastics.patterns` archive) or `pattern_summary`
  with `forcing_units`; optional `random_slots` and `level_grids` (whole-run `FullUncertainty` only);
- attributes: `magnitude_stratification`, `events_per_magnitude_bin`, `seasonality_month_weights`,
  `seasonality_uncertainty`, `areal_reduction_source` (`none`, `nureg-cr7271-table` with `drainage_area` and
  `hydrologic_unit_region`, `supplied` with `areal_reduction_factor`), `areal_reduction_uncertainty`, `pattern_scaling_mode`,
  `epistemic_scheme`, `model_configuration_hash`; the grid comes from the pattern documents, and payload grid
  attributes (`time_step_hours`, `window_steps`, `critical_duration_hours`, `anchor_year`, `anchor_day_of_month`,
  `unit_system`) must equal it;
- exit codes (contract §4): storm-transposition attributes or inputs set, `Predictive` with `seeds-json`, an
  `event_manifest` output, inconsistent areal-reduction attributes, a stratification `from_dict` refuses, an event
  outside the run, grid mismatch, every generator refusal: 2; unreadable or unknown records: 3; an unrepresentable
  quantile or scale (the generator's bare `RuntimeError`, a gap of the contract): 6; a recipe that does not bind to its documents
  (`check_recipe`): 1.

`payloads/rainfall-frequency.payload.json` (whole run) and `payloads/rainfall-frequency-seeds.payload.json` (one CC
event of a three-realization `FullUncertainty` run with the Latin hypercube from `run_seed`) run on
`tests/fixtures/mode2`. The materialization and HEC-HMS hand-off of a Mode 2 event are gaps of the contract (section 9).

## STAC metadata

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

## Signed AORC mirror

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
  multiset rate would read it once Stochastics accepts it.
- STAC fields left out: `aorc:transform` (the statistics table carries no placement shift),
  `aorc:max_precip_location` (Stochastics does not compute it; stormhub finds it on the native AORC grid) and the
  storm thumbnails (`stochastics.exports.thumbnails` needs each storm's native-grid accumulation and the `plots`
  extra, which the image does not install). The items list no `thumbnail` asset, so no link dangles.
- The valid transposition region of the STAC tree is polygonized by the plugin (`_stac.valid_transposition_region`):
  stormhub's union of the kernel footprints at the valid stride-4 placements, which the engine's `statistics_grid`
  builds but does not return; a test checks the polygon's all-touched mask equals the engine's statistics region.
- `build-domain` `scan-geometry` has no `aorc_source` (the `slam` method has one): its probe download runs
  `stochastics archive geometry`, whose `--source s3` reads only the process environment (the job-role route
  needs a source object the command cannot take).
- The materialization adapter (`stochastics.forcing.materialized` 1.0, split design §7.6) is planned in
  Stochastics; `export-event` will gain its profiles when it exists.
