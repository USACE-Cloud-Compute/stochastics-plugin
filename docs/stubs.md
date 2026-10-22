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
| `export-event` | `dss-precipitation` with `dss_include_temperature: true` (gridded AORC temperature in the storm's DSS file) | A gridded AORC temperature extractor (a `StormExtractor` twin over `TMP_2maboveground`, branch `o3/temperature-grids`); `stochastics.exports.dss.export_storm` already writes temperature `ShgGrids` | HYDRO-2361 | the extractor lands and the plugin passes its grids as `temperature` |
| `export-event` | any HEC format on a Stochastics build without `stochastics.exports` (or without one of the public functions the plugin calls) | the module or function, named in the message | HYDRO-2361 to HYDRO-2364 by format | a build from commit `6c5691d` or later |
| `build-domain` | `domain_method: slam` | `stochastics.domain` (SLAM-SIGSIM vendored) | HYDRO-2368 | the module exists and the action calls it |

## How export-event calls the export writers

There is no common entry point: `export-event` calls each module's public functions (the scaffold's guessed
`export_event(...)` is gone). `ENGINE_EXPORTERS` in `src/stochastics_plugin/actions/export_event.py` lists, per
format, the module, the functions it calls and the HYDRO issue; a build without them is the stub of the last row
above.

| Format | Functions | Inputs beyond the recipe and catalog | Required attributes |
|---|---|---|---|
| `storms-csv` | `storms_csv.storms_rows_from_recipe`, `crs_sidecar`, `write_storms_csv` (7 columns, `storms.weights.csv`, `storms.crs.json`) | none | `basin_path_template` |
| `hms-grid` | `hms_grid.GridRecord`, `storm_file_name`, `write_grid_file` (`hms-4.11` default); `dss.grid_pathname` | none | `grid_manager_name`, `dss_area_name` |
| `hms-met` | `hms_met.rewrite_met`, `rewrite_control`, `read_control_start`, `time_shift_minutes` | `meteorologic_model`, `control_specification` | `event_index` |
| `dss-precipitation` | `dss.grids_from_extracted_storm`, `export_storm` (storm-cloud layout default), `write_gage_series`; `archive.mirror.extract.StormExtractor` | `domain/sampling_map` and AORC chunks (`domain/geometry` for the archive fetch, or `aorc_cache`); optional `sub_basin_hyetographs` | `event_index`, `dss_area_name` |
| `netcdf` | `rainyday.export_rainyday_archive` | `domain/geometry` and AORC chunks | `event_index`, or `rainyday_first_day` and `rainyday_last_day` |

Inputs that neither the recipe, the catalog nor a declared data source carries are attributes: the basin path
template, the Grid Manager name, the DSS area name (stormhub passes the catalog identifier, which the blob does not
record), and the `.grid` modified time (`grid_modified_time`, else the job's start time). The sub-basin hyetographs
have no producer in the plugin chain yet; the input is a CSV the plugin defines (a header of sub-basin names, one row
of depths per interval).

## Not stubs, but not wired

- Arrival-rate calibration (`stochastics.transposition.rate.ArrivalRateCalibrator`) needs observed annual-maximum
  anchors from the archive products; `prepare` reports the catalog's operative rate and the design's stratum
  masses but does not calibrate. A `calibrate-rate` option needs an input contract first.
- The `stormhub-tree` DSS layout (`export_storm(layout="stormhub-tree")`) needs each storm's STAC statistics and
  centroid, which the catalog blob does not carry; `dss_layout` offers `storm-cloud` and `flat`.
- `dss_grid_source: catalog` wraps the catalog block with no missing values in observed cells (the blob records no
  per-storm missing count); a catalog built with missing observed values writes 0 mm where stormhub writes the DSS
  undefined value. `aorc-cache` (the default) re-extracts and refuses such storms.
- The materialization adapter (`stochastics.forcing.materialized` 1.0, split design §7.6) is planned in
  Stochastics (G5); `export-event` will gain its profiles when it exists.
