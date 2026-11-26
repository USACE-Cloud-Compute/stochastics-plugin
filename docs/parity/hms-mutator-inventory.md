# hms-mutator parity inventory

What `hms-mutator-plugin` does, what `hms-runner` consumes from it, and where the Stochastics
package (and the split design's materialization profiles) stands against each capability. The
plugin that replaces it is `stochastics-plugin` (this repository). This page is read-only analysis;
no behaviour here is a commitment. Stochastics is the seed authority (split design §9.1): nothing in
the sampling sections below is reproduced unless the owner decides so.

## Sources and citation keys

Every claim cites `file:line` at the commit below. Paths are relative to the repository root.

| Key | Repository | Commit |
|---|---|---|
| M | `hms-mutator-plugin` (Go) | bfd7459 |
| R | `hms-runner` (Java) | 6ebfd39 |
| SG | `seed-generator-plugin` (Go) | bedc5f7 |
| SC | `storm-cloud-plugin` | d754419 |
| S | Stochastics (`USACE-RMC/Stochastics`, package `src/stochastics`) | dacd4ba |
| SD | Hydrologics `docs/superpowers/specs/2026-10-17-stochastics-split-design.md` | 31d16e35 |
| PP | Hydrologics `docs/plans/2026-10-13-four-repo-program-plan.md` | 31d16e35 |
| CS | `cc-standards` `standards.md` | cc50e8b |
| P | this plugin (`stochastics-plugin`), row R10 only | the commit that adds `assemble-frequency` |

Format behaviour marked "(probe)" was confirmed by running M's `hms/{met,grid,control,mca}.go`
(standard library only) unchanged in a throwaway `golang:1.23-alpine` container on synthetic inputs;
the probe outputs are quoted in the format specification.

## Status on 25 November 2026

This section replaces the **Status** column of the capability tables below, which records 22 October 2026, for
every row it names. A row not named here is unchanged. Each row is now checked in one of three ways:

- **confirmed live**: a run of hms-runner 6ebfd39 with HEC-HMS 4.13-beta.6 on the Duwamish model (25 November 2026)
  used the file, and its outputs were checked. In every event, every sub-basin's precipitation equalled the storm
  moved by the recorded shift, to within 1e-14 in, and the reversed shift missed by 1.4 to 4.4 in.
- **layout-verified**: a test writes the file and checks its bytes or its decoded structure against the reader's
  layout.
- **read from source**: read from the cited code only.

The run reports of `export-event` record the same distinction: `"qualification": "hms-runner-confirmed"` for
`storms-csv`, `hms-grid`, `hms-met` and `dss-precipitation` under `storm_naming: hms-runner` with metre centres
(the DSS with its temperature), and
`provisional-hms-contract` for every other HEC-HMS export ([export-event](../guide/export-event.md)).

| # | Now | Status | Checked |
|---|---|---|---|
| A1 | the actions `build-domain`, `build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog` and `assemble-frequency` | equal | layout-verified |
| A2 | inputs named exactly, refused when absent (exit 3) | exceeds | layout-verified |
| A3 | a store that is not connected S3 is refused (`SdkObjectStore`, exit 2); S3 operations retry transient failures | exceeds | layout-verified (`tests/test_storage.py`) |
| A4, A5 | `export-event` `ffrd-seeds` writes the seed generator's `seeds.json` from the recipe's master seed. `sample-events` draws every event from the recipe's own streams and does not read that file | equal (layout and cadence; the values are Stochastics') | layout-verified ([seed-generator parity](seed-generator-parity.md)) |
| A6 | `export-event` `ffrd-blocks` writes `blocks.json`, one block per synthetic year | equal | layout-verified |
| A7, A8 | the exit-code registry 0 to 7 (`exit_codes.classify`), and the run report as the terminal record | exceeds | layout-verified |
| B1 | `hms-met`: the precipitation and temperature grid names, the storm centre in the unit given (`storm_center_unit` has no default), and `Time Shift Method: NORMALIZE` on the precipitation block. hms-runner forces `NORMALIZE` on the temperature block itself | equal | confirmed live (metres; HEC-HMS accepts the runner's rewrite of the centre keys and the forced `NORMALIZE`) |
| B2 | `hms-grid` with `grid_scope: event` and `grid_schema: hms-4.13`: the event's own precipitation and temperature blocks, then the model grid's other blocks (snow states, `-Normal`) | equal | confirmed live (line 1 survives the runner's rewrite of lines 0 and 1) |
| B3 | `dss-precipitation`: one DSS per event named `e<NNNNNN>_<YYYYMMDD>`, with no "st", so the runner's upper-cased copy and grid filter find it | equal | confirmed live |
| B4 | temperature: the storm's AORC temperature in the storm DSS (v1), or the event's own temperature (v2) | equal | confirmed live (v2: HEC-HMS's air temperature correlates 0.957 with the event's file) |
| B5 | controls: not written; the runner takes `<basin_path before "_">.control` from the basin-file pairs, start and end on lines 6 and 8 | equal (no writer needed) | confirmed live |
| B7 | the shift: `storms.csv` x, y minus the grid block's storm centre, +x east, +y north | equal | confirmed live |
| B8 | basin files: `basin_file_index` turns the recipe's `basin_file` column into `basin_path`; the parameter set is the recipe's own draw | equal | layout-verified (the pairs' names confirmed live) |
| C3 | storm centres in the catalog's CRS and the unit given; metres for SHG models | equal | confirmed live (Duwamish, metres) |
| C9 | the antecedent state and parameter set, as recipe columns (`parameter_set`, `basin_file`) | exceeds | layout-verified |
| R1 | `storms-csv`: exactly seven columns, no quoting | equal | confirmed live |
| R2 | events picked by storm name (`CC_EVENT_IDENTIFIER`); one storm per event | equal | confirmed live |
| R3 | `storm_path` `e<NNNNNN>_<YYYYMMDD>.dss` | equal | confirmed live |
| R4 | the grid filter keeps the event's blocks and every `-Normal` block | equal | confirmed live |
| R5 | `NORMALIZE` forced on the temperature block | equal | confirmed live |
| R6 | basin `<basin-prefix>/<basin_path>.basin`, control `<control-prefix>/<date>.control` | equal | confirmed live |
| R8 | the normalization ratio. On `applied_by: stochastics` the package scales each event's storm and no bias grid is written. On `hec_hms`, HEC-HMS applies depth(dest) = depth(src) x bias(dest) / bias(src) from a `Precipitation-Normal` GeoTIFF block | equal (`stochastics`); partial (`hec_hms`: `hms-bias-grid` stages the normal-grid input unchanged, so that input must already be a GeoTIFF) | confirmed live (both rules) |
| R9 | outputs keyed by the event number | equal | confirmed live |
| R10 | `assemble-frequency` reads the merged peak table | equal | confirmed live |

hms-runner exports excess precipitation for the first 72 hours only (it rewrites the control end), while the
simulation, its flows and the peak tables cover the whole window (confirmed live on a 143-hour storm group).

## Licences

| Repository | Licence fact |
|---|---|
| M | MIT, "Copyright (c) 2022 Will Lehman" (M `LICENSE:1-3`) |
| R | MIT, "Copyright (c) 2022 Will Lehman" (R `LICENSE:1-3`) |
| SG | MIT, "Copyright (c) 2020 USACE" (SG `LICENSE:1-3`) |
| S | 0BSD (S `pyproject.toml:11-12`) |
| This plugin | 0BSD (`LICENSE`) |

Nothing from M or R is copied into this repository; the format specification below describes
observable file behaviour. If code is ever ported, the MIT notice must travel with it.

## What hms-mutator is

A Go cloud-compute plugin (`cc-go-sdk`, GDAL via `dewberry/gdal`, TileDB store registered at start;
M `main.go:13-30`, M `go.mod:5-11`) with seven action types dispatched by `a.Type`
(M `main.go:38-337`):

| Action type | What it does | Evidence |
|---|---|---|
| `select_random_basin` | picks basin/control file pair `<n>.<ext>` uniformly from `event_seed`, optionally shifts the control start | M `main.go:40-62`, M `actions/select_random_basin.go:35-107` |
| `single_stochastic_transposition` | picks one storm from the `.grid`, samples a storm centre, writes mutated `.met`, single-storm `.grid` and copies the storm's DSS as `Storm.dss` | M `main.go:64-158`, M `actions/single_stochastic_transposition.go:38-80` |
| `stratified_locations` | uniform candidate points in the transposition polygon; per-storm grid files | M `main.go:159-208`, M `actions/stratifiedlocations.go:66-82` |
| `valid_stratified_locations` | per-storm "fishnet" CSVs of candidate points where the shifted watershed stays inside the domain | M `main.go:209-264`, M `actions/stratifiedlocations.go:176-302` |
| `storm_typed_normal_density_locations` | kernel-scatter points around historical centres per storm type | M `main.go:265-296`, M `actions/stratifiedlocations.go:303-346` |
| `normal_density_locations` | the same, all storms pooled | M `main.go:297-328`, M `actions/stratifiedlocations.go:347-378` |
| `full_simulation_sst` | one row per event of a realization: storm, fishnet x/y, sampled storm date, antecedent basin path; CSV (`storms.csv`) or TileDB | M `main.go:330-336`, M `actions/full_simulation_sst.go:98-410` |

The current FFRD chain is `full_simulation_sst` -> `storms.csv` -> `hms-runner`
`compute_simulation_all_placements_given_storm`, which does its own `.met`/`.grid`/`.control`/`.basin`
mutation (R `HmsRunner.java:56-65`, R `actions/ComputeSimulationAllPlacementsAction.java:42-628`).
The `single_stochastic_transposition` outputs (`.met`, `.grid`, `Storm.dss`) pair with the runner's
plain `compute_simulation` (R `actions/ComputeSimulationAction.java:13-31`).

## Capability table

Status is the Stochastics stack (package plus this plugin as of 2026-10-22) against the hms-mutator
behaviour: **exceeds**, **equal**, **partial**, **gap**. Size: S (days, formatting or plumbing),
M (a module with tests and goldens), L (new data path or cross-repository contract).

### A. Plugin plumbing, seeds, exit behaviour

| # | hms-mutator behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| A1 | Action dispatch by `a.Type`, seven types (M `main.go:38-337`) | none yet; actions `build-domain`, `build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog` planned (`CLAUDE.md`) | gap | M, six action shells over existing package calls | HYDRO-2369, HYDRO-4001..4006 |
| A2 | Input lookup by substring of the data source name ("HMS Model", "seeds", "TranspositionRegion", "WatershedBoundary", "DSS Grid Cache"); for an extension, the last path whose value contains it wins (M `main.go:348-374`) | none (plugin) | gap | S, the plugin names inputs exactly instead | HYDRO-4005 |
| A3 | Store access is S3 only; a non-S3 store returns empty bytes with a nil error (M `utils/shim.go:12-28`, `18-21`) | none (plugin; `cc-py-sdk` stores) | gap | S, must fail with exit 3 instead (CS `standards.md:232-246`) | HYDRO-4007 |
| A4 | Seeds, form 1: input whose name contains `seeds`, one JSON object `{"seeds": {"hms-mutator": {"event_seed", "block_seed", "realization_seed"}}}`, missing key is an error (M `main.go:387-415`, M `utils/seeds.go:77-84`); this is what SG's per-event action writes (SG `internal/actions/realization-seed-generation-action.go:47-65`, SG `internal/compute/seed-generator-model.go:9-33`, `91-107`) | `random.split_cc_seed` (S `random.py:384-403`); recipe manifest `cc_seeds` and `stream_layout = "cc-per-event"` validated (S `recipe/model.py:318-321`, S `recipe/schema.py:68`); SD §9.3 defines the layout | partial | M, no generator emits `cc-per-event` rows yet; the folded name `{name}#{high}` is "nothing composes the name yet" (S `streams.py:196`) | HYDRO-4004 |
| A5 | Seeds, form 2: JSON array of the same objects, one per event in event order, or a TileDB dense array with metadata `seed_columns` (M `utils/seeds.go:24-74`, `101-116`, `139-179`); written by SG's block action (SG `internal/compute/seed-generator-model.go:55-89`, SG `internal/actions/block-all-seed-generation-action.go:178-188`) | none | gap | S, batched `sample-events` per block reads the array form; TileDB form only if HEC requires it | HYDRO-4004 |
| A6 | Blocks: `blocks.json` array `{realization_index, block_index, block_event_count, block_event_start, block_event_end}` (inclusive), or TileDB recordset (M `utils/blocks.go:18-24`, `31-81`) | recipe `block_id` column (SD §6.2) | partial | S, reader plus mapping to `realization_id`/`block_id` | HYDRO-4004 |
| A7 | Exit behaviour: every error path logs and `return`s from `main`, so the process exits 0 on failure (M `main.go:41-62`, `122-158`, `339-345`); Go panics (index out of range, `Int31n(0)`) exit 2; `Get*OrFail` behaviour lives in `cc-go-sdk` (not in the reference set) | none (plugin) | gap | S, the plugin maps failures to the registry 0-7 (CS `standards.md:232-246`) | HYDRO-4007 |
| A8 | "complete 100 percent" logged as the success marker (M `main.go:343-345`) | none (plugin) | gap | S, structured log plus terminal record (CS `standards.md` STD-PLG-012) | HYDRO-4007 |

### B. HEC-HMS file handling

| # | hms-mutator behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| B1 | Reads the `.met` (CRLF only), rewrites precip grid name, storm centre X/Y, time shift and method; regroups blocks (M `hms/met.go:31-267`); format in §F1 | none (SD §7.6 `hms-grid-dss` profile names "the mutated `.met`") | gap | M, byte-identical writer plus HMS acceptance test | HYDRO-2363 |
| B2 | Reads the `.grid`, keeps the header and all non-precipitation grids, emits exactly one precipitation grid (the selected storm) with `DSS File Name: data/Storm.dss` (M `hms/grid.go:42-259`); format in §F2 | none | gap | M, writer for the single-storm grid and for the catalog grid (see storm-cloud page) | HYDRO-2362 |
| B3 | `Storm.dss`: byte copy of the selected storm's catalog DSS (path = "DSS Grid Cache" root + that grid's original `DSS File Name`, `\` -> `/`) to output "Storm DSS File" (M `main.go:126-148`, M `hms/grid.go:201-208`) | no DSS writer (contracts §11.1 specified, S `docs/contracts.md:930-948`); `catalog.readers.read_stormhub_catalog` reads such DSS (S `catalog/readers.py:478-527`) | partial | S for the copy (no DSS parsing needed); the Stochastics-written DSS is the storm-cloud page's gap | HYDRO-2361, HYDRO-2362 |
| B4 | Temperature grids: intended to be detected and rewritten to `data/Storm.dss` (M `hms/grid.go:89-93`, `220-229`) but never detected (cutset bug, §F2.3), so every catalog temperature grid is written verbatim with its original DSS file name (probe) | none | gap | S, decide the intended behaviour first (decision candidate C9) | HYDRO-2362, HYDRO-2371 |
| B5 | `.control` read, `24:00` normalised to next day `00:00`, optional start shift by N hours, rewrite (M `hms/control.go:20-114`, M `actions/select_random_basin.go:83-106`) | none | gap | S, only needed if `select_random_basin` behaviour is kept; the runner chooses controls by storm date (R `actions/ComputeSimulationAllPlacementsAction.java:338-361`) | needs new issue |
| B6 | `.mca` (Monte Carlo seed/realizations) reader/writer (M `hms/mca.go:20-77`); never called (no call sites outside tests) | none | gap (unused upstream) | S, no action unless HMS uncertainty analysis is in scope | none needed |
| B7 | Time shift `round(-(control_start - grid_start) minutes) + start_time_offset`, HMS sign "negative is forward" (M `hms/met.go:19`, `141-176`); `control_start` defaults to `time.Now()` unless `select_random_basin` ran earlier in the same payload (M `main.go:37`, `58`) | recipe `event_start` is a month anchor, not a storm date (S `recipe/sst.py:619`) | gap | S, part of the `.met` writer; the wall-clock default must not be reproduced | HYDRO-2363 |
| B8 | Basin selection: `Int31n(maxBasinId)` from `event_seed`, copy `<root>/<id>.<basinExtension>` to `<root>/<targetBasinFileName>.<basinExtension>` and the same for the control (M `actions/select_random_basin.go:35-107`) | model-held `row__<slot>` columns (SD §6.3), random-slot documents (S `contracts/random_slots.py:71`) | partial | S, a declared row slot drawn by Stochastics; copy done by the plugin | HYDRO-4004, HYDRO-4005 |

### C. Sampling (informative; Stochastics is the seed authority)

| # | hms-mutator behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| C1 | Storm selection, single SST: `nvrng = rand(event_seed)`, `stormSeed = nvrng.Int63()`, storm = `rand(stormSeed).Int31n(n)` uniform over grid events (M `transposition/compute.go:31-34`, M `hms/grid.go:184-196`) | `UniformTranspositionDesign.sample_storm`: exposure-weighted (`a_i = 1/exposure_years`) within K depth strata (S `transposition/designs.py:462-652`, S `transposition/selection.py:59`) | exceeds | S, uniform storms are the K=1, uniform-exposure case | HYDRO-4004 |
| C2 | Placement, single SST: `transpositionSeed = nvrng.Int63()`; rejection loop drawing x, y uniform over the transposition layer's envelope, each from a fresh `rand(r.Int63())`; accept when the point is inside the first feature and the watershed shifted by `-(x - centre_x, y - centre_y)` is GDAL-`Contains`ed (M `transposition/transposition.go:30-65`, `66-147`); continuous coordinates, no data-coverage check, unbounded loop | `geometry.placements.valid_placements` (per-cell cover rule, cell-quantized) composed with each storm's footprint coverage, uniform over the composed set (S `geometry/placements.py:1-30`, `131`; S `transposition/kernels.py:1-14`; S `transposition/designs.py:652`) | exceeds | S, plus decision C2/C3 below | HYDRO-4003 |
| C3 | Storm-centre coordinates are written in whatever CRS the GeoPackages carry; the docs require the grid file's CRS (M `actions/stratifiedlocations.md:82-83`); the fishnet path assumes EPSG:5070 for grid storm centres (M `actions/stratifiedlocations.go:203-204`, `222-228`) | grid CRS token is opaque, the package never transforms (S `geometry/grid.py:1-8`) | partial | M, placement -> storm-centre conversion and the feet/metre question (storm-cloud writes US survey feet) | HYDRO-2362, HYDRO-2371 |
| C4 | Catalog bootstrap (single SST, `bootstrap_catalog`): storms resampled with replacement by `rand(rand(realization_seed).Int63())` (M `transposition/compute.go:35-44`, M `hms/grid.go:170-183`); with `bootstrap_catalog_length < n` the tail of the list stays zero-valued and can be selected, failing the date parse (M `hms/grid.go:173-176`, M `actions/single_stochastic_transposition.go:61-65`) | `catalog.bootstrap.StormCatalogSource`: year-block bootstrap, storms travel with their calendar year, drawn from `Catalog.Uncertainty` (S `catalog/bootstrap.py:1-24`, `60`) | exceeds | S, different resampling unit (decision C6) | HYDRO-4006 |
| C5 | Full-simulation catalog samplers `best_estimate` / `bootstrap` / `jackknife`, refreshed per `block` / `realization` / `event` (M `actions/full_simulation_sst.go:126-148`, `241-269`; M `utils/sampler.go:82-283`) | year-block bootstrap only (S `catalog/bootstrap.py:60`); jackknife exists for results, not catalogs (S `uncertainty/jackknife.py:282`) | partial | M, a water-year leave-k-out catalog source if the owner wants it (C8) | HYDRO-4006 |
| C6 | Per-event draws from `rand(seeds[en-1].event_seed)` in this order: storm `Int31n(pool)`, calibration event `Intn`, fishnet point `Intn`, day of year `Float64` -> empirical CDF, year `Intn(yearCount+1)` rejection (M `actions/full_simulation_sst.go:258-337`) | `Storms`, `Placements`, `Multipliers` streams through `derive_seed` + MT19937 (S `random.py:1-17`; SD §9.2-9.3) | exceeds | S, no reproduction (decision C1) | HYDRO-4004 |
| C7 | Seasonality: per storm type, a discrete empirical day-of-year CDF read from `<type>.csv` (`bin_start,cumulative_probability`, CRLF, header skipped), sampled as the first bin with cumulative >= u, no within-bin interpolation (M `utils/discrete_empirical.go:22-58`, `59-110`) | none for SST (recipe month anchor only, S `recipe/sst.py:619`); `chains.season` serves chains (S `chains/season.py:83`, `111`) | gap | M, a storm-date resampler if adopted; source of the distributions is a HEC question | HYDRO-2371; needs new issue if adopted |
| C8 | Storm typing: field 3 of `yyyymmdd_xxhr_<type>_<rank>`; every `st` substring replaced by `ST` for fishnet lookup (M `actions/full_simulation_sst.go:274`, `281-287`) | none | gap | S, a catalog attribute if adopted | HYDRO-2371 |
| C9 | Antecedent conditions: calibration event uniform from `calibration_event_names`; basin path `<basin_root>/<yyyy-mm-dd>_<basin_name>_<calibration_event>` from the sampled date (M `actions/full_simulation_sst.go:276`, `340-348`) | model-held row slot (SD §6.3) | partial | S, a declared slot plus the path composer in `export-event` | HYDRO-4004, HYDRO-4005 |
| C10 | Fishnet placement: uniform pick from the storm's (or type's, or a named) fishnet CSV (M `actions/full_simulation_sst.go:283-294`, M `utils/coordinates.go:52-189`) | per-storm composed placement set (S `transposition/kernels.py:1-14`) | exceeds | S, the composed set is the exact, cell-resolution fishnet | HYDRO-4003 |
| C11 | Events beyond `len(seeds)` silently skipped (M `actions/full_simulation_sst.go:262`) | recipe refuses gaps (status codes, SD §6.2) | exceeds | S | HYDRO-4004 |
| C12 | No event weights, no arrival rate: a fixed count of events per block | Poisson `lambda_basin`, weights and scopes (S `transposition/rate.py:1-14`; contracts §10, §28, S `docs/contracts.md:887-926`, `1712-1751`) | exceeds | M on the HMS side: `storms.csv` has no `weight`/`multiplier` columns (PP §8 E4, PP §11 Q2) | HYDRO-2362, HYDRO-2371 |

### D. Fishnets and locations

| # | hms-mutator behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| D1 | Uniform candidate lattice: `xSteps = floor(width/s)`, `ySteps = floor(height/s)`; first point at `(MinX + 1.5 s, MaxY + 0.5 s)` (x is incremented before first use, the first row lies above the envelope), points kept when inside layer feature FID 1 (M `actions/stratifiedlocations.go:384-438`) | placements on the catalog grid lattice (S `geometry/placements.py:131`) | exceeds | S | HYDRO-4003 |
| D2 | Valid locations: candidate kept when the watershed, shifted by `-(candidate - storm_centre)`, is `Contains`ed by the transposition polygon; seven goroutines; per-storm CSV `<ValidLocations root>/<storm name>.csv` (M `actions/stratifiedlocations.go:176-302`); `AllStormsAllLocations.csv` keeps only the last candidate per storm (`allStormsAllLocations[num]` is overwritten, M `actions/stratifiedlocations.go:271`) and its header has no line break (M `main.go:248-263`); rows shuffled with fixed seed 945631 (M `main.go:252-260`) | composed valid placements (S `transposition/kernels.py:1-14`) | exceeds | S, fishnet CSV export only if a consumer still needs it | HYDRO-4003 |
| D3 | Depth-acceptance validation against a COG per storm date (unused path; the dispatcher calls the "Quickly" variant) (M `actions/stratifiedlocations.go:83-172`, M `main.go:242`) | storm footprint coverage exclusion (S `geometry/placements.py:10-12`) | exceeds | S | HYDRO-4003 |
| D4 | Normal-density kernel locations: `radius`, `alpha`, `count`, `seed`, `stormTypes` (M `actions/stratifiedlocations.go:303-378`, M `utils/coordinates.go:218-261`) | none | gap | S, see defects in decision C11; probably drop | needs new issue (only if kept) |
| D5 | Per-storm grid files `<name>GridFile.grid` written as `<dir>/<name>GridFile.grid.grid` (M `actions/stratifiedlocations.go:444-457`, M `main.go:199-208`); produced only for precipitation grids with a matching temperature grid, which is never found (§F2.3), so nothing is written | none | gap (dead upstream) | S | none needed |
| D6 | Fishnet CSV format `x,y\r\n` then `%v,%v\r\n` per point (M `utils/coordinates.go:36-51`) | none | gap | S, only with D2 | HYDRO-4003 |

### E. Outputs written to the store

| Action | Output data source, path key and key pattern | Evidence |
|---|---|---|
| `single_stochastic_transposition` | "Storm DSS File" `default`; "Grid File" `default`; "Met File" `default` | M `main.go:144-158`, `375-385` |
| `select_random_basin` | "Output_Basin_Directory" `default` + `/<targetBasinFileName>.<basinExtension>` and `/<targetControlFileName>.<controlExtension>` (input `Input_Basin_Directory` `/<id>.<ext>`) | M `main.go:46-56`, M `actions/select_random_basin.go:59-72`, `99-104` |
| `stratified_locations` | "Locations" `default` (CSV of D6); "GridFile" `dirname(default)/<name>GridFile.grid.grid` | M `main.go:193-208` |
| `valid_stratified_locations` | "ValidLocations" `default` + `/<storm name>.csv` per storm and `/AllStormsAllLocations.csv` | M `actions/stratifiedlocations.go:178-182`, `275-280`; M `main.go:237-264` |
| `*_normal_density_locations` | "Locations" `default` + `/<type>.csv` or `/all_normal_scramble.csv` | M `actions/stratifiedlocations.go:304-308`, `338-339`, `375-376` |
| `full_simulation_sst` | data source named by attribute `output_data_source`; TileDB recordset when its store name is `store`, else CSV (§F4) via `Put`, or `os.WriteFile(<root>/<path>, 0600)` for an FS store | M `actions/full_simulation_sst.go:113-117`, `202-207`, `358-410` |

Payload attributes, with defaults: `bootstrap_catalog` ("false"), `bootstrap_catalog_length` (event
count), `normalize` ("true"), `start_time_offset` (0) (M `main.go:103-121`); `maxBasinId`,
`basinExtension`, `targetBasinFileName`, `controlExtension`, `targetControlFileName`,
`updateStartDateAndTime`, `startDateAndTimeOffset` (0) (M `actions/select_random_basin.go:37-47`);
`spacing` and `acceptance_threshold`, both required for every location action although the docs list
only `spacing` (M `actions/stratifiedlocations.go:62-63`, M `actions/stratifiedlocations.md:61-64`);
`radius`, `alpha`, `count`, `seed`, `stormTypes` (M `actions/stratifiedlocations.go:312-316`);
the `full_simulation_sst` set (M `actions/full_simulation_sst.go:44-59`, `102-197`).

### R. What hms-runner consumes

| # | Runner behaviour (evidence) | Stochastics equivalent | Status | Size, reason | Issue |
|---|---|---|---|---|---|
| R1 | `storms.csv` parse: split on `\n`, header skipped, a row is used only with exactly 7 comma fields (no quoting), `Integer.parseInt(event_number)`, `Double.parseDouble(x, y)`; a short row leaves a null that later throws (R `model/SSTTable.java:11-38`, `42-54`) | §10 event manifest Parquet/CSV (S `archive/manifest.py:296`), recipe | gap | S, writer per §F4 | HYDRO-2362 |
| R2 | Event selection by `CC_EVENT_IDENTIFIER`: integer -> that event; otherwise a storm name matched by substring of `storm_path` (R `actions/ComputeSimulationAllPlacementsAction.java:43-51`, `152-187`) | recipe `event_index` (SD §6.2) | partial | S, `export-event` keys rows by event number | HYDRO-4009 |
| R3 | Storm file: `storm_path` minus its last 4 characters (`.dss`), `st` -> `ST`, copied from "storm-catalog" to `/model/<model>/data/<NAME>.dss` (R `...AllPlacementsAction.java:155-165`, `189-200`) | none | gap | S, `storm_path` must keep the `.dss` suffix and the lowercase `st` (decision C10) | HYDRO-2362, HYDRO-4009 |
| R4 | Grid: keeps all non-precipitation, non-temperature blocks, then the precipitation block(s) and temperature block(s) whose `Grid: ` line contains the upper-cased storm name; `-Normal` precipitation types stay with "everything else"; lines 0 and 1 overwritten with `Grid Manager: <model>` (R `model/GridFileManager.java:13-111`, R `...AllPlacementsAction.java:257-293`) | none | gap | S, informative: the runner does its own grid filtering | HYDRO-4009 |
| R5 | Met: requires exactly one gridded precipitation block with `NORMALIZE` and one `Air Temperature Method Parameters: Grid...` block with `NONE` or `NORMALIZE`, else a null-pointer failure; X/Y lines rebuilt as `"     " + concat(split(" "))` with the last token replaced by Java `Double.toString` (so `     StormCenterX-coordinate:361986.0`), precip and temperature grid names set to `storm_path` without `.dss` (lowercase), temperature method forced to `NORMALIZE` (R `model/MetFileManager.java:16-157`) | none | gap | S, informative; whether HMS accepts the de-spaced key is a HEC question | HYDRO-2371 |
| R6 | Control and basin: control `<control-prefix>/<first "_" field of basin file name>.control` (the `yyyy-mm-dd` of `basin_path`), line 0 set to `Control: <name>`; basin `<basin-prefix>/<basin_path>.basin`, `.sqlite` name replaced, line 0 `Basin: <name>`; after the run the control end is set to start + 72 h for the excess-precip export (R `...AllPlacementsAction.java:338-384`, `420-440`) | none | gap | S, `basin_path` encodes the storm date the control is keyed on | HYDRO-4009 |
| R7 | `storm_date` and `storm_type` columns are parsed but never used (R `model/SSTTable.java:28-29`; no other reference) | n/a | n/a | n/a | none |
| R8 | Normalization grid: `hms-data` `normalization-file` (`trinity_72hr_100yr_in.tif`) is only staged into `data/` (R `...AllPlacementsAction.java:235-256`, R `actions/ComputeSimulationAllPlacementsAction.md:174-180`); any bias is applied inside HMS | `StormCatalog.climatology_adjustment` dense grid (S `catalog/catalog.py:265`, `327-356`, `439`); no isopercentile producer | partial | M, PP §8 E3; which side applies the bias is a HEC question (PP §11 Q1) | HYDRO-2360, HYDRO-2371 |
| R9 | Outputs keyed by `$<eventnumber>` and `{ENV::CC_EVENT_IDENTIFIER}` (R `...AllPlacementsAction.java:709-740`, R `actions/ComputeSimulationAllPlacementsAction.md:211-243`) | none | gap | S | HYDRO-4009 |
| R10 | Peak tables: one CSV per exported duration D (model time steps), header `eventNumber,<DSS pathname>,...`, one row per computed event `<n>,<value>,...,` (trailing comma, Java `Double.toString`), the value the largest D-step moving mean; a failed event writes no row; per event `{D}h_peaks_{ENV::CC_EVENT_IDENTIFIER}.csv` or one file upserted by event number (R `...AllPlacementsAction.java:505-588`, `652-700`; R `actions/ComputeSimulationAllPlacementsAction.md:45-46`, `226-233`) | `assemble-frequency` reads them as `stochastics.responses` 1.0 (`peaks` merged or `event_peaks` per event; target `B/C@D`; an absent row is a failed event) and fans the run in through `stochastics.postprocess` (P `src/stochastics_plugin/actions/_peaks.py`, `src/stochastics_plugin/actions/assemble_frequency.py`) | equal | S | HYDRO-4010 |

## F. Format specification (byte level)

Enough to write a byte-identical writer. Strings are shown as Go `%q` literals. "Contains" is a
substring test. Indentation is spaces only.

### F1. `.met` (M `hms/met.go`)

Keywords (M `hms/met.go:11-20`): `Precip Method Parameters:`, `End:`,
`Air Temperature Method Parameters:`, `"     Precip Grid Name: "`,
`"     Storm Center X-coordinate: "`, `"     Storm Center Y-coordinate: "`, `"     Time Shift: "`,
`"     Time Shift Method: "` (five leading spaces in the line keys).

**F1.1 Parse** (M `hms/met.go:31-106`).

1. Split the input on `"\r\n"` exactly (M `hms/met.go:34`). An LF-only file is one line: the probe
   on an LF file returned only the appended keys
   (`"\r\n     Storm Center X-coordinate: ...\r\n     Time Shift Method: NORMALIZE\r\nEnd:\r\n"`),
   so LF input is destroyed. A writer must refuse or convert LF input.
2. A line containing `Precip Method Parameters:` opens the precipitation block; a line containing
   `Air Temperature Method Parameters:` opens the temperature block (M `hms/met.go:48-55`).
3. Lines outside both blocks are "other" lines, kept in input order (M `hms/met.go:56-63`;
   the branch at `64-72` is unreachable). The other-line string starts empty and each line is joined
   with `"\r\n"`, so leading empty lines are dropped until the first non-empty one.
4. Inside the precipitation block: a `"     Time Shift Method: "` line containing `NORMALIZE` marks the
   block valid; the first line containing `End:` closes it and is not kept; if no `NORMALIZE` was
   seen the read fails with `Did not find Normalize as timeshift method.` (M `hms/met.go:74-88`).
5. Inside the temperature block: lines up to the first line containing `End:` are kept, the
   `End:` line is not (M `hms/met.go:89-98`).
6. Lines after a closed block go back to the "other" lines. Consequence: any block that follows the
   precipitation block in the input (temperature excepted) moves in front of it on output.

**F1.2 Edits**, in the order the transposition applies them
(M `transposition/compute.go:60-66`, M `actions/single_stochastic_transposition.go:67`):

| Edit | Rule | Evidence |
|---|---|---|
| precip grid name | every precip-block line containing `"     Precip Grid Name: "` becomes that prefix + grid name; nothing is appended if absent; the temperature grid name is not changed | M `hms/met.go:128-140` |
| storm centre | every precip-block line containing the X (Y) key becomes key + value; if absent, X then Y are appended at the end of the block | M `hms/met.go:107-127` |
| centre value | `fmt.Sprintf("%f", v)`: fixed point, exactly 6 decimals, `-` for negatives, no exponent, no grouping (`1234567.891` -> `"1234567.891000"`, probe) | M `transposition/compute.go:65` |
| time shift | `shift = int(math.Round(-(control_start - grid_start).Minutes())) + start_time_offset`; an existing `"     Time Shift: "` line is replaced by key + `%v` of `shift` (decimal integer) whatever `normalize` is; a missing one is appended only when `normalize` is false | M `hms/met.go:141-166` |
| time shift method | an existing method line becomes `NORMALIZE` (normalize true) or `SPECIFIED`; a missing one is appended | M `hms/met.go:150-174` |
| grid start | `grid_start` = D part of the selected grid's `DSS Pathname`, parsed `02Jan2006:1504` (month case-insensitive), with the first `2400` replaced by `2359` | M `hms/grid.go:153-161`, M `actions/single_stochastic_transposition.go:61` |
| temperature block | never edited (`UpdateTempTimeShift` has no caller) | M `hms/met.go:177-206` |

**F1.3 Write** (M `hms/met.go:251-267`):

```
out = join("\r\n", other_lines)
for line in precip_lines:  out += "\r\n" + line
out += "\r\nEnd:\r\n"
if len(temp_lines) > 2:
    for line in temp_lines: out += "\r\n" + line
    out += "\r\nEnd:\r\n"
```

A temperature block of two lines or fewer is dropped. The file always ends `"End:\r\n"`.

Probe, input (CRLF) `Meteorology` header + blank + precip block + blank + temperature block + blank +
`Evapotranspiration Method Parameters` block, final CRLF; output:

```
"Meteorology: SST\r\n ...\r\nEnd:\r\n\r\n\r\n\r\nEvapotranspiration Method Parameters: Monthly Average\r\n     Mystery: 1\r\nEnd:\r\n\r\nPrecip Method Parameters: Gridded Precipitation\r\n     Last Modified Date: 1 January 2024\r\n     Precip Grid Name: 19790101_72hr_st1_r001\r\n     Time Shift Method: NORMALIZE\r\n     Storm Center X-coordinate: 1234567.891000\r\n     Storm Center Y-coordinate: -2016990.500000\r\nEnd:\r\n\r\nAir Temperature Method Parameters: Gridded Temperature\r\n     Temperature Grid Name: old\r\n     Time Shift Method: NORMALIZE\r\nEnd:\r\n"
```

With a pre-existing `Time Shift: 15` and `normalize` true, control 2017-09-17T01:00 and grid
`01JAN1979:0000`, the line became `"     Time Shift: -20360220"` (probe).

### F2. `.grid` (M `hms/grid.go`)

Keywords (M `hms/grid.go:11-20`): `"Grid: "`, `End:`, `"     Grid Type: "`, `Precipitation`,
`Temperature`, `"       DSS Pathname: "` and `"       DSS File Name: "` (seven spaces),
`"     Storm Center X: "`, `"     Storm Center Y: "`.

**F2.1 Parse** (M `hms/grid.go:42-169`).

1. Split on `"\n"`, delete every `"\r"`, skip empty lines (M `hms/grid.go:46`, `60-64`). CRLF and LF
   inputs give identical output (probe).
2. A line containing `"Grid: "` starts a grid; its name is `strings.TrimLeft(line, "Grid: ")`, which
   strips a leading run of the characters `G r i d : space`, not the prefix (M `hms/grid.go:65-79`);
   `"Grid: dec_2013 storm"` gives `"ec_2013 storm"` (probe). FFRD names start with a digit and survive.
3. A `"     Grid Type: "` line is typed by the same cutset trim (M `hms/grid.go:80-94`).
   `Precipitation` survives; `Temperature` becomes `mperature` (`T` and `e` are in the cutset; probe),
   so no temperature grid is ever recognised.
4. Inside a precipitation grid, the storm-centre lines are parsed as float64 after the cutset trim
   (M `hms/grid.go:97-116`). All lines of a precipitation grid, its `Grid:` line and `End:` included,
   are kept as the event's lines; the `Grid:` line is popped from the general lines
   (M `hms/grid.go:82-88`, `117`).
5. Every other line (header, non-precipitation grids, temperature grids) is a general line, in input
   order (M `hms/grid.go:120-126`).
6. A line containing `End:` closes the grid. A precipitation grid without both parsable centres is
   discarded entirely: it is in neither the events nor the general lines (M `hms/grid.go:128-151`;
   the probe's `Grid: NoCenter` vanished).
7. A line containing the DSS Pathname key sets the start time from the fifth `/` field (the D part)
   (M `hms/grid.go:153-161`).
8. No precipitation grid with centres is an error (M `hms/grid.go:165-167`).

**F2.2 Write** (M `hms/grid.go:230-259`, `210-219`):

```
for line in general_lines:
    out += line
    if line == "End:": out += "\r\n"      # exact match: one blank line after each closed block
    out += "\r\n"
for line in selected_precip_event_lines:   # DSS File Name rewritten first
    out += line + "\r\n"
# temperature event lines would follow; the temperature event is always empty
```

The selected precipitation grid's every line containing `"       DSS File Name: "` becomes
`"       DSS File Name: data/Storm.dss"` (M `hms/grid.go:210-219`,
M `actions/single_stochastic_transposition.go:58-59`). Its `DSS Pathname` and storm-centre lines are
copied unchanged (the original text, not re-formatted numbers). All other precipitation grids are
removed. Output is CRLF; the selected grid's `End:` is followed by one `"\r\n"` and no blank line.

Probe output (LF or CRLF input, three grids: precip with centres, temperature, precip with centres,
plus a precip grid without centres):

```
"Grid Manager: cat\r\n     Version: 4.11\r\n     Filepath Separator: \\\r\nEnd:\r\n\r\nGrid: 19790101_72hr_st1_r001\r\n     Grid Type: Temperature\r\n     Data Source Type: External DSS\r\n     Variant: Variant-1\r\n       DSS File Name: data/19790101_72hr_st1_r001.dss\r\n       DSS Pathname: /SHG4K/TRINITY/TEMPERATURE/01JAN1979:0100//AORC/\r\n     End Variant: Variant-1\r\nEnd:\r\n\r\nGrid: 19790101_72hr_st1_r001\r\n     Grid Type: Precipitation\r\n ...\r\n       DSS File Name: data/Storm.dss\r\n       DSS Pathname: /SHG4K/TRINITY/PRECIPITATION/01JAN1979:0000/01JAN1979:0100/AORC/\r\n     End Variant: Variant-1\r\n     Use Lookup Table: No\r\n     Storm Center X: 100.5\r\n     Storm Center Y: 200.25\r\nEnd:\r\n"
```

**F2.3 Consequences of the cutset trim.** Every temperature grid of the catalog (one per storm in a
storm-cloud catalog, SC `src/actions/create_grid_file.py:263-272`) stays in the output with its
original `DSS File Name`, so a mutated grid lists the selected storm's precipitation plus all
temperature grids, and only `Storm.dss` is staged. Whether HMS needs those other DSS files depends on
the `.met` temperature method; this is decision candidate C9.

### F3. `Storm.dss`

No DSS content is read or written by M. The selected precipitation grid's original
`DSS File Name` value (text after the key, M `hms/grid.go:201-208`), with `\` replaced by `/`, is
appended to the "DSS Grid Cache" `default` path with no separator, fetched from that store, and put
unchanged to "Storm DSS File" `default` (M `main.go:126-148`). The `.grid` then points to
`data/Storm.dss` with the original pathname, so the copied file must hold the records the pathname
names. A Stochastics writer of `Storm.dss` therefore needs either the catalog DSS (copy) or a DSS
with the same pathname parts (contracts §11.1 parts, S `docs/contracts.md:930-948`).

### F4. `storms.csv` (M `actions/full_simulation_sst.go:377-410`)

- Header `event_number,storm_path,x,y,storm_type,storm_date,basin_path`, no trailing line break;
  each row is `"\n"` + fields, so the file has no final line break. LF only (the runner splits on
  `\n` and the last field would keep a `\r`, R `model/SSTTable.java:16`, R `...AllPlacementsAction.java:149`).
- Fields with Go `%v`, no quoting: `event_number` decimal int64 (1-based, M
  `actions/full_simulation_sst.go:76`, `263`); `storm_path` the storm file name as listed, with the
  `.dss` suffix (M `utils/io.go:29-39`, `62-65`; the runner strips 4 characters, R
  `...AllPlacementsAction.java:155`); `x`, `y` float64 `%v`: the shortest round-trip digits, in
  exponent form `d.ddde+XX` when `|v| >= 1e6` or `0 < |v| < 1e-4`, else plain
  (`361986` -> `361986`, `1234567` -> `1.234567e+06`, `2016990` -> `2.01699e+06`, probe); Python's
  `repr` gives the same digits but switches to exponent form only at `1e16`, so a writer must format
  explicitly; `storm_type` string; `storm_date` `YYYYMMDD`; `basin_path`
  `<basin_root>/<yyyy-mm-dd>_<basin_name>_<calibration_event>` (M `actions/full_simulation_sst.go:340-348`).
- The x, y of a row are the fishnet point as read from CSV (M `utils/coordinates.go:52-81`), i.e. the
  storm-centre coordinate the runner writes into the `.met` (R `model/MetFileManager.java:113-134`).

### F5. `seeds.json`

Per event (SG realization action): `{"seeds": {"<plugin>": {"event_seed": int64, "block_seed": int64, "realization_seed": int64}}}`.
Per block run (SG block action, JSON form): a JSON array of those objects in event order
(SG `internal/compute/seed-generator-model.go:9-19`, `55-89`). Seeds are signed 63-bit values from Go
`math/rand` `Int63` (non-negative). Stochastics `split_cc_seed` takes any int (S `random.py:384-403`).

## Numerical and sampling behaviours that differ from Stochastics' SST designs

Informative only. Stochastics is the seed authority (SD §9.1, §9.4); each item is a decision
candidate for the owner, not a defect list for Stochastics.

| # | hms-mutator behaviour | Stochastics design | Decision candidate |
|---|---|---|---|
| C1 | Go `math/rand` (`rand.NewSource`, the lagged-Fibonacci source) seeded directly with `event_seed`, with nested `Int63` sub-seeds (M `transposition/compute.go:32-34`, M `transposition/transposition.go:67`, `100-101`) | `derive_seed` + MT19937 or PCG64 (S `random.py:1-17`), `cc-per-event` folding (SD §9.3) | Confirm no draw-for-draw reproduction of hms-mutator. |
| C2 | Continuous storm centres (any real x, y) | cell-quantized placements (S `geometry/placements.py:8-10`) | Accept cell quantization for HMS: the met centre becomes `grid_centre - offset_cells * cell_size` (exact multiples). Needs the HMS sign convention confirmed (shift = met centre - grid centre, implied by M `transposition/transposition.go:113-138`). |
| C3 | Vector containment of the shifted watershed (GDAL `Contains`), no data-coverage test in the single-SST path | per-cell cover rule (tolerance 1e-12) plus storm footprint coverage (S `geometry/placements.py:1-12`) | Keep the Stochastics rule; note that boundary placements differ. |
| C4 | Storms uniform over the catalog | exposure-weighted, K strata | Keep; storms.csv consumers need weights (PP §11 Q2). |
| C5 | Placement points from a lattice with origin `(MinX + 1.5 s, MaxY + 0.5 s)` at user spacing | catalog-grid lattice | Keep; drop fishnet files unless HEC needs them. |
| C6 | SST bootstrap resamples storms with replacement; tail bug when `bootstrap_catalog_length < n` | calendar-year block bootstrap per knowledge realization | Keep the year-block design. |
| C7 | Full-simulation bootstrap: water years (a storm on or after the POR start's day-of-year counts toward the next year, leap-day shift ignored), years drawn uniformly over `[minYear, maxYear]` with `minYear` initialised to the POR start year, years appended until N storms (last year truncated); seeded by `seeds[event]` where `event` is the 1-based block-start or event number, i.e. the next event's seed, so it reuses that event's stream, and at the last event of the seeds array the `event` level indexes out of range (M `utils/sampler.go:82-119`, `148-171`; M `actions/full_simulation_sst.go:244`, `252`, `262-268`) | year multiset from `Catalog.Uncertainty` | Decide water-year vs calendar-year blocks; never reproduce the seed reuse. |
| C8 | Jackknife leaves out a 5-water-year window rotated by realization; the window starts at `minYear + (r mod delta) - 1`, so realization 0 omits only four real years; panics when the span is 5 years or less (M `utils/sampler.go:217-241`) | no catalog jackknife | Decide whether a catalog leave-k-out source is wanted. |
| C9 | Temperature grids never recognised; only precipitation transposed; temperature time shift never updated | n/a (no HMS writer yet) | Decide: transpose temperature with precipitation, keep it fixed, or omit it (affects `hms-grid-dss`). |
| C10 | Storm names `yyyymmdd_xxhr_st<k>_r<rank>` with lowercase `st` from storm-cloud (SC `src/actions/__init__.py:48-56`) and `st`->`ST` normalisation in M and R | catalog storm index and date | Decide the canonical storm name and case for `storm_path`, grid names and DSS file names. |
| C11 | Normal-density locations: angle drawn uniform on [1, 360] but used as radians in `cos`/`sin`; radius `InvCDF(0.5 + 0.9 u)` leaves (0, 1) for `u > 5/9`; points are offsets around (0, 0), the storm centre is never added; storms of other types contribute (0, 0) centres (M `utils/coordinates.go:218-246`, M `actions/stratifiedlocations.go:322-334`) | none | Drop; do not port. |
| C12 | Storm date resampled from a storm-type seasonal CDF and a uniform POR year; first and last POR years bounded by day of year, interior years unbounded; date built in `time.Local` at 01:01:01 (M `actions/full_simulation_sst.go:296-337`) | storm keeps its catalog date; recipe month anchor | Decide whether storm-date resampling (and the antecedent basin it selects) enters Stochastics. |
| C13 | Calibration-event (antecedent) choice uniform per event | model-held slot | Decide slot name and cadence (event). |
| C14 | Time shift from wall clock when no control was read (M `main.go:37`) | n/a | Never reproduce; the plugin always reads the control. |
| C15 | Fixed events per block, no weights, no multiplier | weights, scopes, parametric multiplier | `storms.csv` gains `multiplier` and `weight` (PP §8 E4) only with HEC agreement. |
