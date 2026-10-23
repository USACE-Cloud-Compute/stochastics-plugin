# Mode 2 input contract for `sample-events` (HYDRO-4004): design proposal

Status: proposal for the owner's review. Nothing here is implemented. Until the owner accepts it,
`sample-events` keeps refusing `recipe_design_family: rainfall-frequency` with the HYDRO-4004 stub
(`docs/stubs.md`).

References:

- Stochastics `main` 3fd72fb, for the Mode 2 generator and its inputs.
- Stochastics branch `s4/w5-cc-per-event` at b8a8902, for the cloud-compute (CC) per-event API. This
  branch is not merged into `main` (HYDRO-1334).
- The Hydrologics split design `docs/superpowers/specs/2026-10-17-stochastics-split-design.md`,
  sections 5, 6, 9.3 and 9.4.
- This plugin's `main` 50d3db4.

## 1. What the generator needs

`stochastics.recipe.rainfall.generate_rainfall_frequency` is the Mode 2 generator. It decides each
event's:

- magnitude bin, non-exceedance probability, weight and skip status;
- month and storm pattern;
- areal factor, target depth and scale factor;
- model-slot values.

It does no routing and no science of its own. Every value comes from an existing engine function:
the stratified sampler, the Numerics quantile, the areal-reduction interpolation, the
month and pattern pools, and `compute_scale_factor`.

These are its keyword inputs (3fd72fb; `cc_seeds` and `cc_event` exist only on the
`s4/w5-cc-per-event` branch):

| Keyword | Type | Required |
|---|---|---|
| `curve` | `FrequencyCurve`, `TabularFrequencyCurve`, `StoredPointMean` or `StoredPointMedian` | always |
| `magnitude` | `MagnitudeStratification` | always |
| `grid` | `GridDeclaration` (antecedent offset 0) | always |
| `patterns` | `PatternSummaryTable` (storm rows) | always |
| `units` | `ForcingUnitTable` (sub-basin rows) | always |
| `events_per_bin` | int | always |
| `seasonality` | twelve month weights | always |
| `master_seed` | signed int32 | engine layouts |
| `areal_reduction` | `ArealReductionFactor` | point-depth curves; must be absent for basin-average curves |
| `slots` | `RandomSlotTable` or `RandomSlotsDocument` | optional |
| `scaling_mode` | `entire_pattern` or `peak_duration_window` | default `entire_pattern` |
| `mode` | `PointEstimate`, `Predictive` or `FullUncertainty` | default `PointEstimate` |
| `realizations` | int | `FullUncertainty` |
| `epistemic_scheme` | `LatinHypercube` or `MonteCarlo` | knowledge modes |
| `areal_reduction_uncertainty` | `ArealReductionSource` | optional, knowledge modes, point curves |
| `seasonality_uncertainty` | `SeasonalitySource` | optional, knowledge modes |
| `per_event_seam` | bool | optional; usually taken from the slots document |
| `level_grids` | sequence of `{"target", "levels"}` | optional, `FullUncertainty` |
| `model_configuration_hash` | SHA-256 | optional |
| `cc_seeds`, `cc_event` | `CloudComputeSeeds`, `CloudComputeEvent` | `cc-per-event` layout (branch only) |

Some inputs are not needed for Mode 2: the catalog, the watershed and transposition-domain polygons,
the prepared kernels and the transposition design. These are the SST inputs, and Mode 2 reads none of
them.

## 2. Data sources: which persisted records carry the inputs

Every input below is either a persisted record that already has a contract identifier and a reader,
or a small configuration object for which no record exists. The second kind is listed as a gap in
section 9. Contract identifiers and versions are quoted byte for byte.

### 2.1 Frequency curve (data source `frequency_curve`, one JSON file)

The plugin reads the file's `contract` field and dispatches on it. A file with another identifier is
an input error (exit 3).

| Contract and version | Stochastics reader | Carries | Modes it may serve |
|---|---|---|---|
| `hydroforcing.frequency.curve` 1.0 (contracts section 26) | `stochastics.frequency.curve.FrequencyCurve.from_json` | a certain curve, or an uncertain curve with its estimate (`results.parameter_sets`) or its imported ensemble | certain: all modes; estimated uncertain: `Predictive`, `FullUncertainty` |
| `hydroforcing.numerics.parameter-ensemble` 1.0 (section 25) | read inside the section 26 record (`imported_ensemble`, checked against `ensemble_digest`) | an imported parameter ensemble | only embedded in a curve record (Q2) |
| `hydroforcing.frequency.tabular` 1.0 (section 26.1) | `stochastics.frequency.tabular.TabularFrequencyCurve.from_json` | a supplied uncertain magnitude table; its percentiles are the `FrequencyCurve` epistemic consumer | `Predictive`, `FullUncertainty` |
| `stochastics.recipe.stored-point-mean` 1.0 (section 30.9) | `stochastics.recipe.rainfall.StoredPointMean.from_document` | the stored expected-probability curve of an uncertain source | `PointEstimate` |
| `stochastics.recipe.stored-point-table` 1.0 (section 30.9) | `stochastics.recipe.point_table.StoredPointMedian.from_document` | the co-monotonic median nodes of an uncertain table | `PointEstimate` |

The Atlas 14 directory (`pyhydrologics.frequency.atlas14-curve` 1.0, section 19.1) holds its curve as
`frequency-curve.json`. That file is a section 26 record, so the data source points at it directly.
The plugin never reads the Atlas 14 provenance record.

An uncertain section 26 curve must already be estimated. The generator refuses one that is not (exit
2). The plugin never estimates a curve: estimation is a whole-study step, it is expensive, and it
would be repeated in every CC event.

### 2.2 Storm patterns and forcing units (one data source, in one of two forms)

| Form | Data sources | Contract and version | Stochastics reader | Gives the generator |
|---|---|---|---|---|
| Full archive (recommended when `export-event` runs in the same study) | `storm_patterns` (file) | `stochastics.patterns` 1.0 (section 33) | `stochastics.contracts.PatternsArchive.read` (recomputes the summary from `prepared.npy`), then `.prepared` | `grid` = `prepared.grid`, `units` = `prepared.units`, `patterns` = `prepared.summary` |
| Summary only (light; enough for `sample-events`) | `pattern_summary` (directory) and `forcing_units` (directory) | `stochastics.pattern-summary` 1.0 (section 32.2) and `stochastics.forcing-units` 1.0 (section 32.1) | `ForcingUnitsDocument.read`, `PatternSummaryDocument.read(..., units=...)`, `PatternSummaryDocument.check_units` | the `grid` both documents name, the units table, the summary table |

The pattern summary is the split design's section 5.3 table. It carries:

- `weight` and `eligible_months`, which feed the month pools;
- `peak_value` and `peak_start_step`, which give the scale factor.

The grid of the generator comes from these documents (Q6). The payload's grid attributes are optional
for Mode 2. When they are given, they must equal the documents' grid.

### 2.3 Magnitude stratification (attribute `magnitude_stratification`)

This is a JSON object in the form `MagnitudeStratification.to_dict` writes:

- `type` = `MagnitudeStratification`;
- `min_aep`, `max_aep`, `number_of_bins`, `scale`, `rule`;
- `skip_event_aep` (null to disable skipping).

The plugin reads it with `stochastics.sampling.stratify.MagnitudeStratification.from_dict`. The recipe
records the same object as `configuration.magnitude`.

No versioned record exists for it (gap G4). An attribute is enough: the `transposition_design`
attribute already carries the SST design the same way.

### 2.4 Areal reduction (attribute `areal_reduction_source`)

This is one of three choices:

| `areal_reduction_source` | Extra attributes | Stochastics call | Valid for |
|---|---|---|---|
| `none` | none | (no factor) | basin-average curves only (the generator refuses a factor for them) |
| `nureg-cr7271-table` | `drainage_area` (mi² or km², following `unit_system`), `huc2_region` (`01` to `18`, a number, or the region name) | `stochastics.frequency.arf_table.estimate_areal_reduction(drainage_area, region, unit_system)`. It reads the bundled `hydroforcing.frequency.arf-table` 1.0 (section 27). Its warnings go into the job summary. | point curves |
| `supplied` | `areal_reduction_factor`: the `ArealReductionFactor.to_dict` object (`fixed_factor`, `durations_hours`, `factors`, `extrapolation`) | `stochastics.frequency.arf_table.ArealReductionFactor.from_dict` | point curves |

Optional attribute `areal_reduction_uncertainty` (knowledge modes, point curves): the
`ArealReductionSource.to_dict` object (`type`, `extrapolation`, `curve`), read by
`ArealReductionSource.from_dict`. It is the epistemic consumer `ArealReduction`.

No versioned record exists for either object (gap G2). The recipe records the factor as
`configuration.areal_reduction` and the source as `configuration.knowledge.areal_reduction_uncertainty`.

### 2.5 Seasonality (attributes)

- `seasonality_month_weights`: twelve finite, non-negative month weights, January first. The
  generator normalizes them in declared order. No Stochastics function derives them from data, so
  the study author supplies them. The recipe records them as `configuration.seasonality`.
- `seasonality_uncertainty` (optional, knowledge modes): either
  `{"type": "WilsonScore", "month_counts": [12], "confidence_level": c}` or
  `{"type": "Dirichlet", "alpha": [12]}`. This is exactly the form the recipe records in
  `configuration.knowledge.seasonality_uncertainty`. The plugin builds it with the constructor
  `stochastics.knowledge.sources.SeasonalitySource(type, month_counts=..., confidence_level=..., alpha=...)`.
  No `from_dict` and no record exist for it (gap G3).

### 2.6 Model slots (data source `random_slots`, optional directory)

This is `stochastics.random-slots` 1.0 (section 32.3), read by
`stochastics.contracts.RandomSlotsDocument.read`. It is passed whole, which carries `per_event_seam`.

An HEC-HMS run declares no slots, so the data source is normally absent. Hydrologics replay declares
them.

### 2.7 Level grids (data source `level_grids`, optional JSON file)

This is used only by whole-run `FullUncertainty` recipes whose holder auto-ranges its grids: a list of
`{"target", "levels"}`. Per-event runs do not pass it (section 5.3).

### 2.8 Seeds (existing data source `seeds`)

This is the seed-generator-plugin's `seeds.json`, read by this plugin's `read_seed_set`, then turned
into the engine's seeds by `stochastics.random.CloudComputeSeeds.from_seed_set` (branch).
`block_seed` is required there.

## 3. Payload attributes

### 3.1 Existing attributes Mode 2 reuses

- `recipe_design_family` = `rainfall-frequency`
- `uncertainty_mode`
- `realization_count`
- `seed_source`
- `master_seed`
- `seeds_plugin_name`
- `event_number`
- `first_event_number`
- `unit_system`
- `worker_count`
- `memory_per_worker_megabytes`

For the `rainfall-frequency` family, the schema's `required` list changes to
`magnitude_stratification`, `events_per_magnitude_bin` and `seasonality_month_weights`. The SST
inputs and the SST-only attributes are not used:

- `transposition_design`, `events_per_stratum`, `catalog_uncertainty`, `knowledge_group_count`;
- `minimum_basin_depth`, `basin_hit_probability`, `realizations_per_chunk`;
- `polygon_coordinate_reference_system`, `coverage_tolerance`, `restrict_domain_to_observed_cells`.

If any of them is set, the request is refused (exit 2), so that a payload never silently means two
things.

### 3.2 New attributes

| Attribute | Type | Required | Generator keyword |
|---|---|---|---|
| `magnitude_stratification` | object (section 2.3) | yes | `magnitude` |
| `events_per_magnitude_bin` | integer ≥ 1 | yes | `events_per_bin` |
| `seasonality_month_weights` | array of 12 numbers ≥ 0 | yes | `seasonality` |
| `seasonality_uncertainty` | object (section 2.5) | no | `seasonality_uncertainty` |
| `areal_reduction_source` | `none`, `nureg-cr7271-table`, `supplied` | yes | `areal_reduction` |
| `drainage_area`, `huc2_region` | number, string | with `nureg-cr7271-table` | (to `estimate_areal_reduction`) |
| `areal_reduction_factor` | object (section 2.4) | with `supplied` | `areal_reduction` |
| `areal_reduction_uncertainty` | object (section 2.4) | no | `areal_reduction_uncertainty` |
| `pattern_scaling_mode` | `entire_pattern`, `peak_duration_window` | no (default `entire_pattern`) | `scaling_mode` |
| `epistemic_scheme` | `LatinHypercube`, `MonteCarlo` | no (default `LatinHypercube`) | `epistemic_scheme` |
| `model_configuration_hash` | 64 lower-case hex | no | `model_configuration_hash` |
| `run_seed` | signed 64-bit integer | with `seeds-json` and a Latin hypercube that has consumers | `cc_event.run_seed` |
| `anchor_year`, `anchor_day_of_month` | integers | no; checked against the documents' grid when given | (grid) |

The grid attributes `time_step_hours`, `window_steps` and `critical_duration_hours` become optional
for this family. When they are given, they are checked against the documents' grid.

## 4. Validation and exit codes

Exit codes follow the registry (`exit_codes.py`). `precheck(attributes)` runs before any input is
fetched. The engine refusals keep their stable codes (`RecipeValidationError.code`).

| When | Check | Raised by | Exit |
|---|---|---|---|
| precheck | Schema: types, enums, required attributes for the family; SST-only attributes refused | payload validation | 2 |
| precheck | `uncertainty_mode: Predictive` with `seed_source: seeds-json` | plugin (mirrors the engine's `cc-seeds` refusal) | 2 |
| precheck | `realization_count` ≠ 1 outside `FullUncertainty` | plugin (mirrors the engine) | 2 |
| precheck | `areal_reduction_source` and its companion attributes are consistent | plugin | 2 |
| precheck | `event_manifest` output declared (no section 10 view of a Mode 2 recipe: `MANIFEST_VIEW_DESIGNS` is SST only) | plugin | 2 |
| precheck | `magnitude_stratification` parses (`from_dict`) | `MagnitudeStratification.from_dict` under `refusals` | 2 |
| precheck | With `seeds-json`: offset = `event_number − first_event_number` lies in `[0, realization_count × number_of_bins × events_per_magnitude_bin)` | plugin | 2 |
| input | `seeds.json` unreadable, the event is outside the array, no entry for the plugin, a seed is not 64-bit, `block_seed` is absent | `read_seed_set`, `CloudComputeSeeds.from_seed_set` under `reading_input` | 3 |
| input | Curve file is not JSON, or its contract or version is unknown; its digest, provenance or content hash does not reproduce | the readers in section 2.1 under `reading_input` | 3 |
| input | Pattern or units document fails its reader (`contract`, `manifest`, `member-missing`, `member-digest`, `fingerprint`, `grid`, `unit-table`, `pattern-table`, `pattern-hash`, `pattern-peak`, `pattern-kind`, `source`) | `PatternsArchive.read`, `PatternSummaryDocument.read`, `ForcingUnitsDocument.read` under `reading_input` | 3 |
| input | Summary and units name different grids or unit tables (`binding`) | `PatternSummaryDocument.check_units` under `reading_input` | 3 |
| input | Slots document fails its reader (`slot-table`, `slot-group`, ...) | `RandomSlotsDocument.read` under `reading_input` | 3 |
| configuration | Payload grid attributes differ from the documents' grid | plugin | 2 |
| configuration | The slots' `model_configuration_hash` differs from the attribute | plugin, before generation | 2 |
| generation | Curve quantity, units or duration differ from the grid; curve invalid; uncertain curve not estimated; uncertain curve in `PointEstimate`; stored point table in a knowledge mode; areal factor missing for a point curve or present for a basin-average curve | `generate_rainfall_frequency` under `refusals` | 2 |
| generation | Patterns: non-storm rows, wrong depth unit, peak window outside the grid; a positive-weight month with no eligible pattern | `generate_rainfall_frequency` under `refusals` | 2 |
| generation | `cc-seeds`: `event_count` ≠ bins × events per bin, a Latin hypercube with consumers and no `run_seed`, a mode the layout refuses | `generate_rainfall_frequency` (`RecipeValidationError`) | 2 |
| generation | `cadence-seam` (`Predictive` realization-cadence slots without `per_event_seam`) | the same | 2 |
| generation | `KnowledgeError` (for example `pool-dual-use`) | `draw_knowledge` | 2 |
| generation | A quantile or scale factor that cannot be represented (the generator raises a bare `RuntimeError`) | the generator; the plugin wraps the call (gap G10) | 6 |
| post-condition | The written recipe binds to its inputs | `PatternSummaryDocument.check_recipe`, `ForcingUnitsDocument.check_recipe`, `RandomSlotsDocument.check_recipe` | 1 (a defect) |
| store | Read or write failures, throttling, termination | existing classification | 3 or 4 |

The stub changes as follows:

- **Before the CC branch merges:** `rainfall-frequency` with `master-seed` lights up once the plugin
  implements this contract. With `seeds-json` it keeps the HYDRO-1334 stub (`require_cc_per_event_generator`).
- **After the CC branch merges and the plugin's Stochastics pin moves to that release:** both seed
  sources light up.

## 5. Per-event and whole-run modes

### 5.1 Whole-run mode (`seed_source: master-seed`)

One `sample-events` job decides the whole run. The plugin calls `generate_rainfall_frequency(...,
master_seed=..., mode=..., realizations=R)` and gets an engine-layout recipe:

- `PointEstimate` and `Predictive` use `engine-single-pass`;
- `FullUncertainty` uses `engine-full-uncertainty`.

The recipe holds R × bins × M rows (M = `events_per_magnitude_bin`). It equals the Hydrologics
`RainfallFrequencySimulation`'s decisions at that master seed.

The job belongs in a setup compute that runs once, like `build-catalog` and `prepare` (Q9). Each CC
event's `export-event` declares the recipe as an input and materializes row
`event_index = event_number − first_event_number`.

This is the only mode that serves `Predictive`.

### 5.2 Per-event mode (`seed_source: seeds-json`, the `cc-per-event` layout, split design section 9.3)

Every CC event runs its own `sample-events` job. That job writes the one-row recipe of its storm
occurrence. Let:

- E = `number_of_bins × events_per_magnitude_bin` (events per realization);
- offset = `event_number − first_event_number`;
- `realization_index` = offset // E;
- `event_index` = offset mod E (the row within its realization).

The plugin calls the following (all `cc-per-event` names are on the branch):

```python
seeds = CloudComputeSeeds.from_seed_set(entry)              # event_seed, realization_seed, block (recorded only)
event = CloudComputeEvent(event_index, E, realization_index, R, run_seed)
recipe = generate_rainfall_frequency(curve=..., magnitude=..., grid=..., patterns=..., units=...,
                                     events_per_bin=M, seasonality=..., mode=mode,  # PointEstimate | FullUncertainty
                                     realizations=1, cc_seeds=seeds, cc_event=event, ...)
```

How the work splits across events and realizations:

- **Aleatory values.** The bin is `event_index // M`. The `Magnitude`, `Seasonality`, `Patterns` and
  event-cadence slot values are the first draw of `cc_stream_seed(event_seed, name)`. Every event is
  independent, so no job reads another job's output.
- **Knowledge values.** These are `cc_knowledge_draws(config, seeds, event)`. Every stream except the
  Latin hypercube derives from `realization_seed`, so all events of one realization agree. That holds
  only if seed-generator gives them the same `realization_seed` (Q8).
- **The Latin hypercube.** It is a joint design over the run's R realizations. Each job draws it from
  `run_seed` (`cc_stream_seed(run_seed, "Epistemic")`) and reads row `realization_index`. So
  `run_seed` must be identical in every event's payload. The fan-in refuses events whose
  `configuration.cc_event.run_seed` differ.
- **Weights.** For `midpoint`, `uniform_in_probability` and `uniform_in_variate`, the row's weight is
  final: bin weight / M, `within_stratum_weights = weight-is-final`. For `importance_weighted`, the
  row records `raw_weight` = dp/dv, and the fan-in normalizes over the bin
  (`raw-times-mass-share`). The recipe declares `normalization = unnormalized`, `counts = (1, 1, 1, 1)`,
  and `configuration.cc_event`.

## 6. What each job writes

| Job | Output (data source: key below `<output root>/`) | Content |
|---|---|---|
| `sample-events`, whole run | `recipe`: `recipes/<run>/` | `recipe.json` with its Parquet members (`stochastics.recipe` 1.0), through `stochastics.recipe.parquet.write_recipe`. The embedded `patterns.parquet`, `units.parquet` and `slots.parquet` are the inputs' tables. |
| `sample-events`, per event | `recipe`: `recipes/<run>/events/{ENV::CC_EVENT_NUMBER}/` | The one-row `cc-per-event` recipe. The event number in the key keeps parallel events from writing the same key (STD-OPS-005). |
| both | the job summary (checkpoint marker and log) | `recipe_design`, `uncertainty_mode`, `recipe_fingerprint`, the input fingerprints (`frequency_curve_content_hash`, `frequency_ensemble_sha256` when present, `grid_fingerprint`, `unit_table_fingerprint`, `pattern_table_sha256`, `slot_table_sha256`), the areal-reduction warnings. Per event also: `seeds`, the `cc_event` document, `stratum`, `within_stratum_weights`. |
| `sample-events` | no `event_manifest` | refused (section 4) |

The next job, outside this contract, materializes a Mode 2 event with:

- `stochastics.recipe.parquet.read_recipe`;
- `stochastics.contracts.PatternsArchive.read`;
- `stochastics.apply.write_rainfall_event(recipe, event_index, archive.prepared, buffer)`.

It writes per-sub-basin hyetographs, for example with `stochastics.exports.dss.write_gage_series`.
Handing that forcing to HEC-HMS is gap G7.

## 7. How the post-processor fan-in receives it

**Whole run.** The post-processor reads the recipe and the routed responses
(`stochastics.responses` 1.0, `stochastics.responses.parquet.read_responses`), then calls:

- `stochastics.responses.join`;
- `stochastics.postprocess.assemble(table, StratifiedAnnual(...))`.

This is the ordinary path. Failed events are the responses' status 2 (the missing channel).

**Per event.** The post-processor runs as one job after the event compute. It receives:

- attributes `realization_count`, `events_per_realization` (E), `first_event_number`, and the key
  templates `recipes/<run>/events/{event_number}/` and the responses' template;
- for every event number n in `first_event_number … first_event_number + R × E − 1`:
  - it reads the recipe at its key (no prefix listing, the plugin's existing rule);
  - it reads the responses when present.

It then calls (branch) `stochastics.postprocess.cc_events.event_table_from_cc_events(pairs,
failed_events=...)` and `assemble_cc_events(run, StratifiedAnnual(...))`, or `assemble` on
`run.table`.

- An event with a recipe and no responses is passed with responses `None`. That makes it a missing
  event.
- An event with no recipe is absent. The fan-in rebuilds an absent event only under
  `weight-is-final`. Under `importance_weighted` it refuses, and the absent events must be
  regenerated (Q10).

The fan-in also enforces three things:

- every event is one run: equal configuration, inputs, grid and `run_seed`;
- no event repeats or lies outside the run;
- the rows of one bin agree on its mass, and the rows of one realization agree on its knowledge row.

The curves' `provenance["cloud_compute"]` records the missing and absent events.

## 8. Every Stochastics function the plugin would call

| Step | Function | Where it lives |
|---|---|---|
| Curve | `FrequencyCurve.from_json`, `TabularFrequencyCurve.from_json`, `StoredPointMean.from_document`, `StoredPointMedian.from_document` | `main` |
| Stratification | `MagnitudeStratification.from_dict` | `main` |
| Areal reduction | `estimate_areal_reduction`, `ArealReductionFactor.from_dict`, `ArealReductionSource.from_dict` | `main` |
| Seasonality | `SeasonalitySource(...)` (constructor) | `main` |
| Patterns and units | `PatternsArchive.read` (`.prepared`), `ForcingUnitsDocument.read`, `PatternSummaryDocument.read`, `PatternSummaryDocument.check_units` | `main` |
| Slots | `RandomSlotsDocument.read` | `main` |
| Seeds | `CloudComputeSeeds.from_seed_set`, `CloudComputeEvent` | branch `s4/w5-cc-per-event` (HYDRO-1334) |
| Generation | `generate_rainfall_frequency` (with `cc_seeds`, `cc_event` on the branch) | `main` / branch |
| Post-conditions | `PatternSummaryDocument.check_recipe`, `ForcingUnitsDocument.check_recipe`, `RandomSlotsDocument.check_recipe` | `main` |
| Writing | `stochastics.recipe.parquet.write_recipe` | `main` |
| Export (downstream) | `read_recipe`, `stochastics.apply.write_rainfall_event`, `stochastics.exports.dss.write_gage_series` | `main` |
| Fan-in (post-processor) | `responses.parquet.read_responses`, `responses.join`, `postprocess.assemble`; `postprocess.cc_events.event_table_from_cc_events`, `assemble_cc_events` | `main` / branch |

## 9. Gaps

| # | Gap | Effect | Issue |
|---|---|---|---|
| G1 | The cc-per-event API (`cc_seeds`/`cc_event` in `generate_rainfall_frequency`, `CloudComputeSeeds`, `CloudComputeEvent`, `cc_knowledge_draws`, `postprocess.cc_events`) is on `s4/w5-cc-per-event` b8a8902, not on Stochastics `main` 3fd72fb. | Per-event mode stays a stub until it merges and the plugin's pin moves. | HYDRO-1334 |
| G2 | `ArealReductionFactor` and `ArealReductionSource` have `to_dict`/`from_dict`, but no contract identifier or version. | Carried as attributes. A versioned record (`stochastics.frequency.areal-reduction` 1.0, say) would let a study author publish them as files. | none on record; propose a child of HYDRO-4004 |
| G3 | `SeasonalitySource` has no `to_dict`/`from_dict`; the fixed month weights have no record. | The plugin builds the source from the recipe's recorded form with the constructor. | none on record; propose a child of HYDRO-4004 |
| G4 | The `MagnitudeStratification` dictionary has a `type` but no contract or version. | Attribute only (like `transposition_design`). | none on record; low priority |
| G5 | Nothing in the plugin chain produces `stochastics.patterns`, `stochastics.pattern-summary` or `stochastics.forcing-units`. Stochastics has `pattern_preparation.patterns_archive_from_templates` (section 24 templates to section 33), and pyhydrologics exports them from Hydrologics. The HEC-HMS DSS import is December work. | The study author supplies the documents. A later `prepare-patterns` action could call `patterns_archive_from_templates`. | none on record; propose under Workstream E |
| G6 | Nothing in the plugin produces the frequency-curve record (`stochastics.frequency.atlas14`'s curve needs the Atlas 14 service). | The study author supplies `frequency-curve.json`. | none on record |
| G7 | HEC-HMS hand-off of a Mode 2 event: `write_rainfall_event` and `dss.write_gage_series` exist, but no Stochastics function writes a `.met` for gage or specified-hyetograph precipitation, and `storms.csv` / `hms-runner` are SST only (`storm_path`, `x`, `y`). | Mode 2 recipes can be produced but not routed by `hms-runner`. | HYDRO-2361 / HYDRO-2362 cover the SST formats only; no Mode 2 item on record |
| G8 | `generate_rainfall_frequency` takes no `realizations_per_chunk` (the SST generator does). | A large whole-run `FullUncertainty` recipe is one chunk. | none on record |
| G9 | The fan-in does not check that the events of one realization carry the same `cc_seeds.realization_seed`. It catches a misaligned realization only when the knowledge rows differ. | Proposed check (Q8). | HYDRO-1334 follow-up |
| G10 | The generator raises a bare `RuntimeError` when a quantile or scale is not representable. | It would exit 1 (internal). The plugin wraps the generator call to exit 6. A named Stochastics exception would remove the wrapper. | none on record |
| G11 | Converting `hms-runner` outputs into `stochastics.responses` 1.0 is not in this repository. | The fan-in needs it for either mode. | Workstream C; none on record for Mode 2 |

## 10. Open questions for the owner (each with a recommended answer)

1. **Which curve forms are accepted, and how are they told apart?**
   Recommended: the four records of section 2.1, dispatched on the file's `contract`. Uncertain
   section 26 curves must already be estimated; the plugin never estimates.

2. **Should a standalone section 25 parameter ensemble be a separate input** (the plugin would call
   `FrequencyCurve.estimate_ensemble`)?
   Recommended: no. It enters only embedded as `imported_ensemble` in a section 26 record, so the
   ensemble digest and the curve's content hash are fixed before any CC event runs.

3. **Should stratification, areal reduction and seasonality be attributes now or versioned records?**
   Recommended: attributes now (small, and recorded verbatim in the recipe's `configuration`).
   Records later (G2 to G4), at which point data sources replace the attributes with no change to the
   recipe.

4. **Should the plugin compute the factor from the NUREG/CR-7271 table?**
   Recommended: yes, as `areal_reduction_source: nureg-cr7271-table` through `estimate_areal_reduction`
   (the engine's `ArealReduction.Estimate`). Its warnings go into the summary and do not fail the job.

5. **Full patterns archive or summary plus units?**
   Recommended: accept both. Per-event `sample-events` jobs use the summary and units documents
   (smaller). `export-event` needs the archive.

6. **Where does the grid come from?**
   Recommended: from the pattern documents (`grid` with its `grid_fingerprint`). Payload grid
   attributes are optional and must match. This prevents two declarations of one grid.

7. **Where does `run_seed` come from?**
   Recommended: a payload attribute set once in the compute manifest. It is required only when the
   Latin hypercube has consumers (an areal-reduction source, a tabular curve, or model percentile
   slots). The fan-in already refuses mixed values. Do not reuse the seed generator's
   `initial_realization_seed`, which belongs to its payload, not to `seeds.json`.

8. **How does a CC event number map to `(realization_index, event_index)`, and how does that stay
   aligned with seed-generator?**
   Recommended: offset = `event_number − first_event_number`, `realization_index` = offset // E,
   `event_index` = offset mod E. Require seed-generator's `events_per_realization` = E, with event
   identifiers on the same origin. Its `RealizationModel` uses floor(identifier / E): with 1-based
   identifiers, event E would receive realization 1's seed. Add the realization-seed check of G9 to
   the fan-in.

9. **Where does the whole-run `sample-events` job run?**
   Recommended: in a setup compute that runs once (like `prepare`). Per-event computes declare its
   recipe as an input. Today's sample manifests write one key per run, which only works for a
   one-event compute.

10. **What happens to absent events under `importance_weighted`, which the fan-in cannot rebuild?**
    Recommended: the post-processor fails with exit 3 and lists the absent event numbers. The
    operator re-runs those deterministic `sample-events` jobs. Routing failures stay missing events
    and need no re-run.

11. **Should `Predictive` run under `seeds-json`?**
    Recommended: no. The engine refuses it (`cc-seeds`), and the plugin refuses it at precheck.
    `Predictive` is whole-run only.

12. **Should the post-processor enumerate per-event keys or list the prefix?**
    Recommended: enumerate from `realization_count`, E and `first_event_number` with a key template,
    keeping the rule that no action lists a store prefix.

13. **Should a Mode 2 run offer the `event_manifest` output?**
    Recommended: no. The section 10 event manifest is a storm-transposition view (storm, placement,
    multiplier), so the recipe itself is the event record.

14. **Should `level_grids` be passed per event?**
    Recommended: no. A per-event recipe's `assembly` is outside the fan-in's run identity, so the
    post-processor of a per-event run supplies its own level grids.
