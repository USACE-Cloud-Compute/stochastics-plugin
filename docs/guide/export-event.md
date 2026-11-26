# Runner inputs: `export-event`

Flow exports use `stochastics.exports.dss.write_gage_series(variable="flow")`, which delegates to the
established dedicated flow writer. Volume hydrographs retain `INST-VAL` step-start stamps; inflow chains
retain their explicit type or the `PER-AVER` step-mean default. Flow units remain cubic feet per second or
cubic metres per second without conversion. An engine without shared-API flow support is refused. Precipitation and
temperature keep their existing writer behavior.

`export-event` turns a recipe into the files a runner reads: for one event, one realization or the whole catalog.
Every file is written by a Stochastics writer (`stochastics.exports`, `stochastics.archive`); the plugin routes the
recipe, the catalog and the declared inputs into them. The writers and their required inputs are listed in
[stubs](../stubs.md), "How export-event calls the export writers".

| `export_formats` entry | Scope | Writes |
|---|---|---|
| `event-manifest` | a realization | the event-manifest view (`pyhydrologics.forcing.event-manifest` 1.0) |
| `event-manifest-row` | an event | the manifest row of `event_index` |
| `storms-csv` | a realization | `storms.csv` (hms-runner's seven columns), `storms.weights.csv` (event number, weight, multiplier), `storms.crs.json` |
| `hms-grid` | the catalog | the HEC-HMS Grid Manager file `<output_stem>.grid` of every catalog storm |
| `hms-met` | an event | the event's mutated `.met` and `.control` |
| `dss-precipitation` | an event | the event storm's SHG grids as HEC-DSS (with its 2-m temperature grids when `dss_include_temperature`) and optional sub-basin gage series |
| `netcdf` | an event or a day range | the RainyDay daily NetCDF archive |
| `hms-bias-grid` | the catalog | the normal grid, unchanged, for HEC-HMS to apply as its bias grid |
| `stac-item` | an event, written last | the event storm's STAC item listing every file of this export with its checksum |
| `chain-gages` | a chain recipe's event | the chain-gathered record series as DSS gage series |
| `volume-hydrograph` | | not yet available (a [stub](../stubs.md)) |

The files of one event agree with each other: a storm's DSS file is named
`<YYYYMMDD>_<D>hr_st1_r<rank>.dss`, its grid in the `.grid` and the `Precip Grid Name` of the `.met` are that name
without `.dss`, and the `.met` storm centre is the event's `storms.csv` row. HEC-HMS runs the event at its storm's
own historical date with no time shift (`control_start_rule: storm-start`, the default); the recipe's month anchor
stays in `storms.csv` as provenance.

## Inputs

| Data source | Needed by |
|---|---|
| `recipe` (directory) or `recipe_slices` (exactly one), `catalog` | every storm-transposition format |
| `watershed` | `storms-csv`, `hms-met` (the anchor of the storm centres); normalized catalogs |
| `meteorologic_model`, `control_specification` | `hms-met`: the study's `.met` and `.control` |
| `domain` (`geometry`, `sampling_map`) | `dss-precipitation`, `netcdf` |
| `aorc_cache` (directory) | `dss-precipitation`, `netcdf` with `aorc_chunk_source: cache-input` (the default): the cache `build-catalog` published |
| `sub_basin_hyetographs` | optional gage series of `dss-precipitation` |
| `normalization_record`, `normal_grid`, `transposition_domain`, `source_catalog` | an event of a normalized catalog |
| `catalog_stac` (directory) | `stac-item` |
| `record` | `chain-gages` |

Key attributes: `event_index` (the CC event number, usually `{ENV::CC_EVENT_NUMBER}`; with `recipe` the exported
row is `event_index - first_event_number`, `first_event_number` defaulting to 1 as in `sample-events`, with `recipe_slices` the event job of that number), `realization`, `output_stem`, `basin_path_template` (with
`storms-csv`, unless the `basin_file_index` input gives the basin paths), `grid_manager_name`, `dss_area_name` and
`grid_modified_time` (required with `hms-grid`; the time keeps the `.grid` byte-stable), `storm_center_unit`
(required with `storms-csv`, `hms-grid` and `hms-met`: there is no default), `control_start_rule`, `dss_grid_source`,
`dss_layout`, `hms_applies_bias_grid` (required with a normalization record), `storm_naming`, `numbering` and
`grid_scope` (below).

## A planned cloud-compute run

A cloud-compute run decides once: its planner (`sample-events` with the `recipe_slices` output) writes the whole
recipe and its slices. Each CC event's `export-event` declares `recipe_slices` with two paths, `recipe` (the
planner's recipe directory, of which only the manifest and side tables are fetched) and `slices` (its slice
directory, of which only `index.json` and the one slice holding the job are fetched), and exports the job of event
number `event_index` (`stochastics.recipe.slices.read_job`). The job's rows are the whole run's rows bit for bit,
so every format writes what the whole recipe would. A job of several rows (`rows_per_job`, or several chains)
writes each row's files below `row-<event_index>/`. A row the recipe does not route writes a not-routed notice
instead of its per-event files.

The realization formats (`event-manifest`, `event-manifest-row`, whose annual exceedance reads the whole
realization, and `storms-csv`) read every row of a realization: export them from the whole `recipe`, once per
realization, not per event job. `manifests/export-event-slices.json` exports one event job of a planned run.

## Worked payload

`payloads/hec-exports.payload.json` samples a recipe and exports every HEC file of event 2 (the export action,
abridged; the sample's fixed `.grid` time is replaced here by a placeholder):

```json
{"name": "export-event", "type": "export-event",
 "attributes": {
   "export_formats": "[\"storms-csv\", \"hms-grid\", \"hms-met\", \"dss-precipitation\", \"netcdf\"]",
   "event_index": "2", "output_stem": "shg",
   "basin_path_template": "basins/{storm_date:%Y-%m-%d}_Upper_calibration1",
   "grid_manager_name": "shg-storms", "grid_modified_time": "2024-06-01T09:00:00",
   "dss_area_name": "shg storms", "dss_include_temperature": "true",
   "polygon_coordinate_reference_system": "EPSG:5070"},
 "inputs": ["recipe", "catalog", "watershed", "meteorologic_model", "control_specification", "domain", "aorc_cache"]}
```

`payloads/export-event.payload.json` writes the event-manifest view of one event; `payloads/isopercentile.payload.json`
exports events of a normalized catalog.

## Outputs

`event_products` (directory): one subdirectory per format (`storms-csv/`, `hms-grid/`, `hms-met/`,
`dss-precipitation/`, `netcdf/`, `hms-bias-grid/`, `stac-item/`, ...), with the `.files.json` index.

Every run that writes a file HEC-HMS reads records a `qualification` in its run report:

- `"hms-runner-confirmed"`: `storms-csv`, `hms-grid`, `hms-met` and `dss-precipitation` under
  `storm_naming: hms-runner` with `storm_center_unit: metre`, the DSS only with its temperature
  (`dss_include_temperature`, or `temperature_source: event-lapse`). A live run confirmed these files: hms-runner 6ebfd39 with HEC-HMS 4.13 on the Duwamish
  model, 25 November 2026. Every sub-basin's precipitation equalled the storm moved by the recorded shift, and the
  reversed shift missed by inches. The run confirmed the storm-centre keys in metres, the shift convention,
  `NORMALIZE` on the temperature block, the basin and control names, the grid file's line 1 (`hms-4.13`) and the
  per-event storm DSS with its own temperature.
- `"provisional-hms-contract"`: everything else that HEC-HMS reads. That covers the storm-cloud naming, `hms-bias-grid`
  (the bias-grid rule was confirmed live, but HEC-HMS needs the normal grid as a GeoTIFF, which this format does not
  write) and `hms-gage-dss`. It also covers `chain-gages` or `volume-hydrograph` whenever they write a `.gage` file.
  The run report lists the formats as `provisional_formats`, and every `hms-gage-dss` `delivery.json` records the same
  qualification.

## Refusals

- Missing required attributes for a format (`basin_path_template`, the `.grid` names and time, `dss_area_name`):
  exit 2 (schema).
- A normalized catalog exported to DSS without its record; `hms_applies_bias_grid` that would apply the ratio
  twice or never; `hms-bias-grid` for a record applied by Stochastics; a storm cell moved off the catalog grid
  unless `normalization_outside_grid: unit_ratio`: exit 2.
- An `event_index` the recipe does not hold, or that precedes `first_event_number`; a recipe without storm indices
  (the HEC formats need a storm-transposition recipe): exit 2.
- A rainfall-frequency recipe with `storms-csv`, `hms-grid`, `hms-met`, `hms-bias-grid` or `dss-precipitation`
  (hms-runner's storms-table route, which carries storm-transposition events only): exit 2. Its precipitation is
  exported with `hms-gage-dss`; `assemble-frequency` likewise refuses hms-runner peak tables for such a recipe.
- With `recipe_slices`: both or neither of `recipe` and `recipe_slices`, no `event_index`, an event number outside the
  planned run, a `first_event_number` that is not the slice index's, a realization format: exit 2. A slice that is
  missing or whose digest, rows or recipe do not match the index, and a recipe of the retired per-event layout:
  exit 3.
- An input a requested format needs but the payload does not declare; a storm outside the catalog; a sampling map
  built for another scan geometry; a source catalog, record or normal grid that is not the one the normalization
  record names: exit 3.
- `aorc_chunk_source: archive` without `confirm_archive_download`: exit 2.
- `volume-hydrograph`, and `chain-gages` with a flow series: unsupported requests (exit 2, [stubs](../stubs.md)).

## For hms-runner: one storm per event

hms-runner 6ebfd39 takes each storm's name from `storms.csv`'s `storm_path`. It upper-cases every `st` in its copy
of the storm's DSS file and in its grid filter, but not in the `.met`, so a storm-cloud name
(`<YYYYMMDD>_<D>hr_st1_r<rank>`) loses its grids. It also overwrites lines 0 and 1 of the grid file with the Grid
Manager name. For hms-runner, set:

- `storm_naming: hms-runner`: each event is its own storm, `e<NNNNNN>_<YYYYMMDD>` (the event number, then the
  catalog storm's date, from `stochastics.exports.dss.event_storm_name`). The name is used by the `storms.csv`
  `storm_path`, the DSS file, the `.grid` blocks and the `.met` grids alike. `storm_date` is then the catalog
  storm's date.
- `grid_scope: event` with `grid_schema: hms-4.13`: the `.grid` holds the event's own precipitation and temperature
  grids (with `dss_include_temperature: true`; the runner's met needs one temperature block per storm). The
  optional `model_grid` input adds the HEC-HMS project's other grids, such as the snow states.
- the `basin_file_index` input (the index `sample-events` decided the recipe's `basin_file` column on): each row's
  `basin_path` is its event's indexed basin file. hms-runner reads `<basin_path>.basin` and the control named
  before the first `_` of its last part. `basin_path_template`'s `{storm_date}` is the recipe's month anchor, not
  the storm's date, so it cannot pick a dated basin file; use the index.
- `numbering: exported` numbers the routed events 1, 2, ..., the numbering of the FFRD files; the default
  `event-index` is `event_index + event_number_offset`.

Refused:

- a storm-centre format without `storm_center_unit`;
- `hms-grid` under `storm_naming: hms-runner` without `grid_scope: event`, `grid_schema: hms-4.13` or the storm's
  temperature;
- `grid_scope: event` under the storm-cloud naming;
- `basin_path_template` together with `basin_file_index`;
- `numbering: exported` with an `event_number_offset`, or in a `recipe_slices` run (one job's slice cannot rank the
  run's routed events).

## From a study bundle: storms scaled per event, and the v2 temperature

A recipe composed from a study bundle (`sample-events` with `transposition_generator: study-recipe`) is exported
from that bundle. Give it as the `study_bundle` input (kind `study-bundle`, the arm's folder with its bundle index).
It replaces `catalog`, `normalization_record`, `normal_grid`, `source_catalog`, `watershed` and
`transposition_domain`, and each of those is refused beside it.

- **The bundle must be the recipe's.** Its files' SHA-256 must equal those the recipe's `study_recipe` record lists,
  and its catalog (`study_catalog`) must be the catalog the recipe was decided on.
- **Each event's precipitation** is its catalog storm scaled cell by cell for its own move, by the isopercentile
  ratio of the bundle's normal grid (`normalized_shg_grids`). The storm comes from the AORC chunks
  (`dss_grid_source: aorc-cache`) or from the bundle's unadjusted source catalog (`catalog`: the `catalog/*.catalog`
  file whose fingerprint the normalization record names). The package applies the ratio, so HEC-HMS gets no bias
  grid: set `hms_applies_bias_grid: false`, and `hms-bias-grid` is refused. A storm that moves cells off the normal
  grid is refused unless `normalization_outside_grid: unit_ratio` leaves them unscaled.
- **The storm centres** of `storms.csv` are measured from the bundle's placement region (its anchor cell).
- **`temperature_source`** chooses the temperature in each event's DSS:
  - `catalog-storm` (the default; SOP v1): with `dss_include_temperature`, the storm's AORC temperature.
  - `event-lapse` (SOP v2): the event's own daily temperature, moved to its placement and, when the study adjusted
    it, lapse-adjusted by the bundle's elevation grid and lapse rate (`stochastics.exports.dss.export_event`). The
    records follow the precipitation in the event's DSS, F part `EVENT<event_index>`, and the event grid's
    temperature block names them. It needs the study bundle and `storm_naming: hms-runner`, and refuses
    `dss_include_temperature`.

- **SOP v2+** (a study under the parametric design, `sop-v2plus`): the recipe is decided on the parametric fit's
  catalog (the bundle's catalog at its law, re-rated to the parent's arrival rate), which is the catalog checked.
  `event-lapse` serves SOP v2 and SOP v2+.

Every storm-transposition event that carries a `multiplier` (a parametric or enumerated-depth design scales the whole
pattern; the SOP v2+ arm's parametric magnitudes) has its DSS storm multiplied by it, after the isopercentile ratio,
in binary64 and cast to binary32 once on write. The temperature is never scaled. An event of multiplier 1 is written
unchanged.

The live Duwamish run confirmed this route: one scaled DSS per event, no bias grid, and a v2 event's own temperature
read by HEC-HMS. A run of it records `"qualification": "hms-runner-confirmed"`.

## Files other FFRD plugins read

Stochastics replaces the seed generator and the fragility sampler, but not their readers. These three formats write
the replaced plugins' files over every routed event of the whole recipe (refused in a `recipe_slices` job). They
number events as `numbering` numbers `storms.csv`; with `event-index` the run must be numbered from 1.

- `ffrd-blocks`: `ffrd-blocks/blocks.json`, one block per synthetic year of each realization (empty years included),
  which consequences-runner reads.
- `ffrd-seeds`: `ffrd-seeds/seeds.json`, each plugin of `ffrd_plugins` with its event, block and realization
  seeds, derived from the recipe's master seed (not the Go generator's values).
- `failure-elevations`: `failure-elevations/system-response/failure_elevations.csv`, one
  `event-data/<n>/system-response/failure_elevations.json` per event (ras-runner and ressim-runner read these), and
  the no-failure sidecar. The recipe must carry the fragility capacities `sample-events` decided.
  - `fragility_locations` maps each structure's content token to the model's location name; ras-runner matches the
    HEC-RAS connection name exactly.
  - A year in which a structure cannot fail writes its highest curve load (`no_failure: highest-load`), or a value per
    structure (`no_failure_values`), or is refused (`no_failure: refuse`).

## Next: hms-runner

### Mode 2 precipitation gages

Request `export_formats: ["hms-gage-dss"]` alone with a rainfall-frequency
`recipe` or `recipe_slices`, its original `rainfall_patterns` archive, a
`meteorologic_model` using Specified Average precipitation, and a
`control_specification`. Set `event_index`, `gage_modified_time`, and
`rainfall_gages`, an exact mapping from each recipe unit ID to its precipitation
gage name. The meteorologic model must assign those names to the corresponding
subbasins and declare the recipe's unit system. Stale patterns, missing or
duplicate mappings, unsupported intervals and incompatible inputs are refused.
Depth overrides must be disabled so HMS cannot rescale the decided rainfall.

`export_formats: ["hms-specified-hyetograph"]` delivers the same files without a `meteorologic_model` input: the
plugin writes the Specified-Hyetograph model itself (`specified_hyetograph_met`), binding every recipe sub-basin to
its `rainfall_gages` gage in the recipe's unit system with depth overrides off, as `<hms_met_name>.met`
(`hms_met_name` required; `hms_basin_models` optional, its `Use Basin Model` lines). Its files sit under
`hms-specified-hyetograph/`. A supplied `meteorologic_model` is refused with it.

The action materializes the decided pattern and scale, then writes a DSS file,
`<output_stem>.gage`, the unchanged `.met`, a rewritten `.control` and
`delivery.json` under `hms-gage-dss/`. A non-routed row writes a notice only.
The delivery record preserves recipe, sampling-plan, materialized and event
identities. Optional `hms_forced_start` is an explicit naive whole-hour wall-clock
date: it shifts the delivery timestamps and control together, retaining the
original recipe start in the record. No rainfall value is interpolated or filled.
The control starts at the beginning of the first interval. Gage timestamps mark
interval ends, so the first gage stamp is one interval after control initialization.

Install the DSS under `gage_dss_directory` relative to the HMS project, the gage
file under its registered project filename, and the `.met` and `.control` under
their existing project references. Invoke the runner's explicit
`compute_simulation` action with the chosen project and run name. This route has
no storm grid or centre and does not create a `storms.csv` row. The caller retains
the unchanged project, basin and run definitions and collects the selected run's
output DSS. Native/runner output agreement establishes integration fidelity;
scientific hydrologic validation and cloud deployment require separate evidence.

`hms-runner` reads the data source `storms` (`storms.csv`: `event_number, storm_path, x, y, storm_type,
storm_date, basin_path`) with the event's `.grid`, `.met`, `.control` and DSS files, routes the event in HEC-HMS,
and writes one peak table per exported duration (the largest D-step moving mean of each output series). hms-runner
keeps only rows of exactly seven columns, so the event weight and multiplier travel in `storms.weights.csv`. Those
peak tables are the `peaks` / `event_peaks` inputs of [`assemble-frequency`](assemble-frequency.md). hms-runner
uses this table for storm-transposition events. Mode 2 uses the explicit
gage-based `compute_simulation` route above.
