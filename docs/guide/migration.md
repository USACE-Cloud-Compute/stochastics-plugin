# Migrating from the replaced plugins

`stochastics-plugin` replaces five cloud-compute plugins of the FFRD chain (the seed generator, hms-mutator, SLAM,
storm-cloud and the fragility sampler) and takes the frequency-curve aggregation of hydrologic responses, which no
plugin of the chain did. Each section below maps every input, output
and attribute of the replaced plugin, as cc-home's Trinity tutorial (`57b4932`) and the plugin's own source
configure it, to the action, attribute, input or output that replaces it. The parity page linked from each section
holds the evidence, row by row. [The FFRD tutorial](ffrd-tutorial.md) runs the replacement chain on a fixture.

Three rules hold across the chain:

- **Decide once.** Every random decision of a run (the years and their events, storms, placements, dates,
  antecedent states and fragility capacities) is made by one `sample-events` job and recorded with its weight in
  the recipe. The files the replaced plugins passed between each other (blocks, seeds, fishnets, the storms table)
  become `export-event` formats written from that recipe.
- **Fishnets need no export.** hms-mutator's fishnet CSVs listed candidate storm centres, which the full-simulation
  step then drew from. `prepare` and `sample-events` compute each storm's exact valid placements on the catalog
  grid instead, and the recipe records the placement each event drew. No fishnet file exists or is needed.
- **basin-record-gen stays a prerequisite.** Its basin and control files are indexed (the `basin_file_index` input)
  and drawn per event; the plugin writes no basin file.

## The kept runners

hms-runner, ras-runner, ressim-runner and consequences-runner stay, and read the files of the plugin's export
formats. Two attributes keep them consistent:

- `numbering` (`exported`, on `storms-csv`, `ffrd-blocks`, `ffrd-seeds` and `failure-elevations`) numbers the routed
  events 1, 2, ... in every file, so an event number means the same event in `storms.csv`, `blocks.json`,
  `seeds.json`, the `failure_elevations` files and hms-runner's peak tables.
- `storm_naming` (`hms-runner`) names each event's storm `e<NNNNNN>_<YYYYMMDD>`: no "st", which hms-runner's
  upper-casing of `st` in a storm file name would break. The `storms.csv` `storm_path`, the DSS file, the `.grid`
  blocks and the `.met` grids share the name.

| Runner | Reads | Written by |
|---|---|---|
| hms-runner | `storms.csv`; each event's `.grid`, `.met`, `.control` and storm DSS | `export-event`: `storms-csv` (whole recipe); `hms-grid`, `hms-met`, `dss-precipitation` (per event) |
| ras-runner | `failure_elevations.json` per event | `export-event`: `failure-elevations` |
| ressim-runner | `failure_elevations.json` per event | `export-event`: `failure-elevations` |
| consequences-runner | `blocks.json` | `export-event`: `ffrd-blocks` |
| any kept plugin that reads seeds | `seeds.json` | `export-event`: `ffrd-seeds` |

## Seed generator (`seed-generator-plugin`)

Parity: [seed-generator parity](../parity/seed-generator-parity.md). cc-home steps 1 and 2.

| seed-generator | stochastics-plugin |
|---|---|
| action `block-generation-fixed-length`, `block-generation` | `sample-events`: a block is one synthetic year (`synthetic_years`), its event count from the recipe's occurrence model |
| `target_total_events`, `blocks_per_realization`, `target_events_per_block` | `sample-events`: `synthetic_years` and the generator's occurrence rate (`transposition_generator` `iid-events`, `annual-maxima`, `parent-events`; `events_per_stratum` for fixed-quota designs) |
| `seed` (block generation) | `sample-events`: `master_seed` |
| output `blocks.json` (`outputdataset_name`, `store_type`) | `export-event`: format `ffrd-blocks`, output `event_products`; `numbering` |
| action `block-all-seed-generation` | `export-event`: format `ffrd-seeds` |
| input `blocks.json` (`block_dataset_name`, `block_store_type`) | `export-event`: input `recipe` (the whole recipe) |
| `initial_event_seed`, `initial_block_seed`, `initial_realization_seed` | `sample-events`: `master_seed` (each plugin's seeds descend from it) |
| `plugins` | `export-event`: `ffrd_plugins` |
| output `seeds.json` (`seed_dataset_name`, `seed_store_type`) | `export-event`: output `event_products` |
| actions `block-event-seed-generation`, `realization-seed-generation` | none: every event's draws come from the recipe; `sample-events` does not read a seeds file of that layout |
| TileDB outputs | none: JSON only (no kept reader needs TileDB) |

## hms-mutator (`hms-mutator-plugin`)

Parity: [hms-mutator inventory](../parity/hms-mutator-inventory.md). cc-home steps 6 and 6b.

| hms-mutator | stochastics-plugin |
|---|---|
| action `valid_stratified_locations` (fishnets) | `prepare`: each storm's exact valid placements (output `prepared`); no fishnet file |
| input `HMS Model` (`grid`: the catalog `.grid`) | `prepare`, `sample-events`: input `catalog` |
| input `TranspositionRegion` | `prepare`, `sample-events`: input `transposition_domain` |
| input `WatershedBoundary` | `prepare`, `sample-events`: input `watershed` |
| input `seeds` | none: `sample-events` draws from `master_seed` |
| `spacing`, `acceptance_threshold` | none: placements are whole catalog-grid cells; `coverage_tolerance` and `restrict_domain_to_observed_cells` set the coverage test |
| output `ValidLocations` | `prepare`: output `prepared` (the placements, depths and strata) |
| action `full_simulation_sst` | `sample-events` (the events), then `export-event` format `storms-csv` (the table) |
| `storms_directory`, `storms_store` | `sample-events`, `export-event`: input `catalog` |
| `fishnet_directory`, `fishnet_store`, `fishnet_type_or_name` | `sample-events`: input `prepared` (or none: the job prepares the placements itself) |
| `storm_type_seasonality_distribution_directory`, `storm_type_seasonality_distribution_store` | none: the recipe anchors each event at its storm's month; no storm-type seasonality is read |
| `basin_root_directory`, `basin_name`, `calibration_event_names` | `sample-events`: input `basin_file_index` (the basin-record-gen files, indexed) and the study's parameter sets; `export-event`: input `basin_file_index`, or `basin_path_template` |
| `por_start_date`, `por_end_date` | the catalog's record (`build-catalog`: `record_years`, `first_window_start`, `last_window_start`) |
| `seed_datasource_key`, `blocks_datasource_key` | none: `sample-events` draws from `master_seed` and its synthetic years |
| `sampling_method` `best_estimate` | `sample-events`: `catalog_uncertainty` `none` (the default) |
| `sampling_method` `bootstrap`, `sampling_level` | `sample-events`: `catalog_uncertainty` `year-block-bootstrap`; or `resample-catalog` (year-block bootstrap catalog realizations) |
| `sampling_method` `jackknife` | none for the catalog; `assemble-frequency`: `uncertainty_method` `jackknife` (experimental) resamples the results |
| `output_data_source` (`storms.csv`) | `export-event`: format `storms-csv`, output `event_products`; `storm_center_unit`, `storm_naming`, `numbering` |
| action `single_stochastic_transposition` (`.met`, `.grid`, `Storm.dss`) | `export-event`: formats `hms-met`, `hms-grid`, `dss-precipitation`, inputs `meteorologic_model`, `control_specification`, `domain`, `aorc_cache` |
| `normalize`, `start_time_offset` | `export-event`: `time_shift_method`, `time_shift_additional_minutes`, `control_start_rule` |
| `bootstrap_catalog`, `bootstrap_catalog_length` | `sample-events`: `catalog_uncertainty`; `resample-catalog` |
| action `select_random_basin` (`maxBasinId`, `basinExtension`, `targetBasinFileName`, `controlExtension`, `targetControlFileName`, `updateStartDateAndTime`, `startDateAndTimeOffset`) | `sample-events`: input `basin_file_index` (one basin and control pair drawn per event); the runner reads the pair named in `storms.csv`; the control start: `export-event` `control_start_rule` |
| actions `stratified_locations`, `storm_typed_normal_density_locations`, `normal_density_locations` (`radius`, `alpha`, `count`, `seed`, `stormTypes`) | none: placements are exact; kernel-scatter locations are not ported |

## SLAM (`slam-plugin`)

Parity: [SLAM parity](../parity/slam-parity.md). The six actions become one, `build-domain` with `domain_method`
`slam`.

| slam-plugin | stochastics-plugin |
|---|---|
| actions `aorc_to_daily_nc`, `geojson_to_shp`, `pp2wap`, `amc`, `lmc`, `clmpv` | `build-domain`: `domain_method` `slam` (every stage in one job) |
| `source` (mirror or public), `aorc_store` | `build-domain`: `aorc_chunk_source` (`cache-input` or `archive`), `aorc_source`, `archive_base_url`; input `aorc_cache` |
| `start_date`, `end_date` | `build-domain`: `record_first_year`, `record_last_year` |
| `buffer_deg` | `build-domain`: `search_buffer_degrees` |
| `resample_km`, `resample_agg` | `build-domain`: `coarsen_to_kilometres`, `coarsen_reducer` |
| `precvar`, `lon_name`, `lat_name`, `tpd`, `output_format`, `precip_prefix`, `precip_suffix`, `precip_key`, `res_key`, `am_key`, `out_key`, `output_key` | none: the stages pass results in memory |
| `shp_name`, `target_crs` | none: `build-domain` reads the watershed GeoJSON (input `watershed`) |
| `storm_duration`, `duration` | `build-domain`: `storm_duration_hours` |
| `season_start`, `season_end` | `build-domain`: `season_start`, `season_end` |
| `domain_mode` (`SIM`, `SIG`), `values` | `build-domain`: `domain_mode`, `domain_values` |
| `comp_method` | `build-domain`: `domain_composite` |
| `huc` | none: the watershed is the `watershed` input |
| the fixed bootstrap seed 42 | `build-domain`: `domain_bootstrap_seed`, `bootstrap_trials`; `compatibility` `slam-compatible` keeps the fixed seed |
| outputs `wap_output`, `am_output`, `lm_output` (intermediate NetCDF) | none: in memory |
| output `td_output` (domain shapefiles) | `build-domain`: output `domain` (`transposition_domains`, GeoJSON, and `run_metadata`) |
| (a later step choosing one domain) | `build-domain` (scan geometry): input `transposition_domain` with `transposition_domain_selection` |

## storm-cloud (`storm-cloud-plugin`)

Parity: [storm-cloud parity](../parity/storm-cloud-parity.md). cc-home step 4. `build-catalog` replaces the scan,
ranking and catalog; `export-event` writes the per-storm files when an event needs them; `run-study` runs a whole
study arm's catalog build in one job.

| storm-cloud | stochastics-plugin |
|---|---|
| actions `download-inputs`, `process-storms`, `upload-outputs` | `build-domain` (the scan geometry and sampling map), then `build-catalog`; or `run-study` |
| input `StormHubInputs` (`watershed`, `transposition`) | `build-domain`, `build-catalog`: inputs `watershed`, `transposition_domain` |
| `catalog_id` | `build-catalog`: `catalog_name`; `export-event`: `dss_area_name`, `grid_manager_name` |
| `catalog_description` | `build-catalog`: `stac_catalog_description` |
| `start_date`, `end_date` | `build-catalog`: `first_window_start`, `last_window_start`, `record_years` |
| `storm_duration` | `build-catalog`: `storm_duration_hours` |
| `min_precip_threshold` | `build-catalog`: `ranking_minimum_mean_inches` |
| `top_n_events` | `build-catalog`: `storm_count` |
| `check_every_n_hours` | `build-catalog`: `check_every_hours` |
| `specific_dates` | `build-catalog`: `forced_dates` with `forced_mode` `replace-candidates` (storm-cloud's behaviour: only the given dates are ranked), or `enter` (the forced storms enter and the ranking fills the rest) |
| `input_path`, `output_path` | the data sources' keys (inputs `watershed`, `transposition_domain`; output `catalog`) |
| the AORC mirror environment (`AORC_S3_BASE_URL`, the `AORC` profile) | `build-catalog`: `aorc_source` `signed-mirror`, `archive_base_url`; the `AORC` credentials profile |
| outputs: the STAC tree | `build-catalog`: output `catalog` (`default`, `reports`, `forced_storms`, `aorc_cache`, `stac`) |
| action `convert-to-dss` (`<YYYYMMDD>_<D>hr_st1_r<rank>.dss`) | `export-event`: format `dss-precipitation` (`dss_layout`, `dss_include_temperature`, `storm_naming`) |
| action `create-grid-file` (`catalog.grid`) | `export-event`: format `hms-grid` (`grid_schema`, `grid_scope`, `grid_manager_name`, `grid_modified_time`) |
| `num_workers` (and `CC_NUM_WORKERS`) | `worker_count` (every action) |

## Fragility sampler (`fragility-curve-plugin`)

Parity: [fragility sampler parity](../parity/fragility-sampler-parity.md). cc-home step 3.

| fragility-curve-plugin | stochastics-plugin |
|---|---|
| actions `all-samples`, `single-sample` | `sample-events`: `fragility` (one capacity per structure and year, recorded in the recipe), then `export-event` format `failure-elevations` |
| input `fragilitycurve` (the curves model) | `sample-events`: input `fragility_curves` (one path key per file), or curves inline in `fragility` |
| input `seeds` (`seeds_format`) | none: the capacities descend from `master_seed`, one stream per structure |
| output `failure_elevations` `default` (the table, `elevations_format`) | `export-event`: format `failure-elevations` (`system-response/failure_elevations.csv`), output `event_products` |
| output `failure_elevations` `event` (one JSON per event) | the same format: `event-data/<n>/system-response/failure_elevations.json`, numbered by `numbering` |
| the curve's location names | `export-event`: `fragility_locations` (structure token to the runner's name) |
| a structure that never fails in a year | `export-event`: `no_failure`, `no_failure_values` |
| TileDB outputs | none: CSV and JSON only |

## Frequency-curve aggregation

Parity: [frequency-curve aggregator parity](../parity/frequency-curve-aggregator-parity.md). The FFRD chain had no
aggregator plugin for hydrologic responses; `assemble-frequency` is new. consequences-runner keeps its own
consequence summaries, reading `blocks.json`.

| Current chain | stochastics-plugin |
|---|---|
| hms-runner's peak tables, one per event job or merged | `assemble-frequency`: inputs `event_peaks` (a key template with `{event_number}`) or `peaks`; `peak_duration_steps`, `peak_units` |
| responses from another model | `assemble-frequency`: inputs `responses`, `event_responses` (`stochastics.responses` 1.0) |
| the event weights and years | `assemble-frequency`: input `recipe` (`measure`, `normalization`) |
| the job numbering | `assemble-frequency`: `first_event_number`, `realization_count`, `events_per_realization`; inputs `slice_index`, `job_statuses` |
| failed or absent events | `assemble-frequency`: `missing_event_policy` |
| the curves | `assemble-frequency`: output `frequency_curves` (`plotting_positions`; Beta limits with `uncertainty_method` `beta-erl`, `erl_years`, `beta_level`) |
