# Mode 2 input contract for `sample-events`

This is the contract `sample-events` implements for `recipe_design_family: rainfall-frequency`
(`stochastics_plugin.actions._mode2`): which records carry the Mode 2 generator's inputs, which attributes
configure it, how a request is validated, and what each job writes. Section 10 records the design choices
behind it, each with its reason.

References:

- Stochastics, for the Mode 2 generator, its inputs and the recipe slices of a cloud-compute (CC) run.
- The Stochastics data contracts (`docs/contracts.md` of Stochastics), Sections 30 to 33 and 41.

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

These are its keyword inputs:

| Keyword | Type | Required |
|---|---|---|
| `curve` | `FrequencyCurve`, `TabularFrequencyCurve`, `StoredPointMean` or `StoredPointMedian` | always |
| `magnitude` | `MagnitudeStratification` | always |
| `grid` | `GridDeclaration` (antecedent offset 0) | always |
| `patterns` | `PatternSummaryTable` (storm rows) | always |
| `units` | `ForcingUnitTable` (sub-basin rows) | always |
| `events_per_bin` | int | always |
| `seasonality` | twelve month weights | always |
| `master_seed` | integer in [0, 2^31) | always |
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
| `stochastics.frequency.curve` 1.0 (contracts section 26) | `stochastics.frequency.curve.FrequencyCurve.from_json` | a certain curve, or an uncertain curve with its estimate (`results.parameter_sets`) or its imported ensemble | certain: all modes; estimated uncertain: `Predictive`, `FullUncertainty` |
| `stochastics.numerics.parameter-ensemble` 1.0 (section 25) | read inside the section 26 record (`imported_ensemble`, checked against `ensemble_digest`) | an imported parameter ensemble | only embedded in a curve record (question 2) |
| `stochastics.frequency.tabular` 1.0 (section 26.1) | `stochastics.frequency.tabular.TabularFrequencyCurve.from_json` | a supplied uncertain magnitude table; its percentiles are the `FrequencyCurve` epistemic consumer | `Predictive`, `FullUncertainty` |
| `stochastics.recipe.stored-point-mean` 1.0 (section 30.9) | `stochastics.recipe.rainfall.StoredPointMean.from_document` | the stored expected-probability curve of an uncertain source | `PointEstimate` |
| `stochastics.recipe.stored-point-table` 1.0 (section 30.9) | `stochastics.recipe.point_table.StoredPointMedian.from_document` | the co-monotonic median nodes of an uncertain table | `PointEstimate` |

The Atlas 14 directory (`stochastics.frequency.atlas14-curve` 1.0, section 19.1) holds its curve as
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

The pattern summary is the `stochastics.pattern-summary` 1.0 table (Stochastics contracts Section 32). It carries:

- `weight` and `eligible_months`, which feed the month pools;
- `peak_value` and `peak_start_step`, which give the scale factor.

The grid of the generator comes from these documents (question 6). The payload's grid attributes are optional
for Mode 2. When they are given, they must equal the documents' grid.

### 2.3 Magnitude stratification (attribute `magnitude_stratification`)

This is a JSON object in the form `MagnitudeStratification.to_dict` writes:

- `type` = `MagnitudeStratification`;
- `min_aep`, `max_aep`, `number_of_bins`, `scale`, `rule`;
- `skip_event_aep` (null to disable skipping).

The plugin reads it with `stochastics.sampling.stratify.MagnitudeStratification.from_dict`. The recipe
records the same object as `configuration.magnitude`.

No versioned record exists for it (section 9). An attribute is enough: the `transposition_design`
attribute already carries the SST design the same way.

### 2.4 Areal reduction (attribute `areal_reduction_source`)

This is one of three choices:

| `areal_reduction_source` | Extra attributes | Stochastics call | Valid for |
|---|---|---|---|
| `none` | none | (no factor) | basin-average curves only (the generator refuses a factor for them) |
| `nureg-cr7271-table` | `drainage_area` (mi² or km², following `unit_system`), `hydrologic_unit_region` (`01` to `18`, a number, or the region name) | `stochastics.frequency.arf_table.estimate_areal_reduction(drainage_area, region, unit_system)`. It reads the bundled `stochastics.frequency.arf-table` 1.0 (section 27). Its warnings go into the job summary. | point curves |
| `supplied` | `areal_reduction_factor`: the `ArealReductionFactor.to_dict` object (`fixed_factor`, `durations_hours`, `factors`, `extrapolation`) | `stochastics.frequency.arf_table.ArealReductionFactor.from_dict` | point curves |

Optional attribute `areal_reduction_uncertainty` (knowledge modes, point curves): the
`ArealReductionSource.to_dict` object (`type`, `extrapolation`, `curve`), read by
`ArealReductionSource.from_dict`. It is the epistemic consumer `ArealReduction`.

No versioned record exists for either object (section 9). The recipe records the factor as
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
  No `from_dict` and no record exist for it (section 9).

### 2.6 Model slots (data source `random_slots`, optional directory)

This is `stochastics.random-slots` 1.0 (section 32.3), read by
`stochastics.contracts.RandomSlotsDocument.read`. It is passed whole, which carries `per_event_seam`.

An HEC-HMS run declares no slots, so the data source is normally absent. A replay in the reference engine declares
them.

### 2.7 Level grids (data source `level_grids`, optional JSON file)

This is used only by `FullUncertainty` recipes whose holder auto-ranges its grids: a list of
`{"target", "levels"}`.

### 2.8 Seeds

The run's one seed is the `master_seed` attribute. A cloud-compute run decides once at that seed (section 5), so
no job reads seed-generator-plugin's `seeds.json` (its per-plugin `event_seed` and `realization_seed`, which the
plugin refuses); seed-generator-plugin may still write it for the other plugins of the compute. The only
`seeds.json` an action reads is the opt-in versioned job-assignments file of a fixed sampling plan (section 5.3),
whose values the planner stored.

Secondary sources (`secondaries`, seasonal block or kNN over the `secondary_record` table) join a rainfall-frequency
recipe after the generator: [secondaries contract](secondaries-input-contract.md).

## 3. Payload attributes

### 3.1 Existing attributes Mode 2 reuses

- `recipe_design_family` = `rainfall-frequency`
- `uncertainty_mode`
- `realization_count`
- `seed_source`
- `master_seed`
- `first_event_number` (the slice index's first job number)
- `events_per_slice`, `rows_per_job` (with the `recipe_slices` output)
- `strata_per_chunk`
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
| `drainage_area`, `hydrologic_unit_region` | number, string | with `nureg-cr7271-table` | (to `estimate_areal_reduction`) |
| `areal_reduction_factor` | object (section 2.4) | with `supplied` | `areal_reduction` |
| `areal_reduction_uncertainty` | object (section 2.4) | no | `areal_reduction_uncertainty` |
| `pattern_scaling_mode` | `entire_pattern`, `peak_duration_window` | no (default `entire_pattern`) | `scaling_mode` |
| `epistemic_scheme` | `LatinHypercube`, `MonteCarlo` | no (default `LatinHypercube`) | `epistemic_scheme` |
| `model_configuration_hash` | 64 lower-case hex | no | `model_configuration_hash` |
| `anchor_year`, `anchor_day_of_month` | integers | no; checked against the documents' grid when given | (grid) |

The grid attributes `time_step_hours`, `window_steps` and `critical_duration_hours` become optional
for this family. When they are given, they are checked against the documents' grid.

## 4. Validation and exit codes

Exit codes follow the registry (`exit_codes.py`). `precheck(attributes)` runs before any input is
fetched. The engine refusals keep their stable codes (`RecipeValidationError.code`).

| When | Check | Raised by | Exit |
|---|---|---|---|
| precheck | Schema: types, enums, required attributes for the family; SST-only attributes refused | payload validation | 2 |
| precheck | `realization_count` ≠ 1 outside `FullUncertainty` | plugin (mirrors the engine) | 2 |
| precheck | `areal_reduction_source` and its companion attributes are consistent | plugin | 2 |
| configuration | `event_manifest` output declared (no section 10 view of a Mode 2 recipe: `MANIFEST_VIEW_DESIGNS` is SST only); refused when the action starts, after its inputs are fetched and before any is read | plugin | 2 |
| precheck | `magnitude_stratification` parses (`from_dict`) | `MagnitudeStratification.from_dict` under `refusals` | 2 |
| input | Curve file is not JSON, or its contract or version is unknown; its digest, provenance or content hash does not reproduce | the readers in section 2.1 under `reading_input` | 3 |
| input | Pattern or units document fails its reader (`contract`, `manifest`, `member-missing`, `member-digest`, `fingerprint`, `grid`, `unit-table`, `pattern-table`, `pattern-hash`, `pattern-peak`, `pattern-kind`, `source`) | `PatternsArchive.read`, `PatternSummaryDocument.read`, `ForcingUnitsDocument.read` under `reading_input` | 3 |
| input | Summary and units name different grids or unit tables (`binding`) | `PatternSummaryDocument.check_units` under `reading_input` | 3 |
| input | Slots document fails its reader (`slot-table`, `slot-group`, ...) | `RandomSlotsDocument.read` under `reading_input` | 3 |
| configuration | Payload grid attributes differ from the documents' grid | plugin | 2 |
| configuration | The slots' `model_configuration_hash` differs from the attribute | plugin, before generation | 2 |
| generation | Curve quantity, units or duration differ from the grid; curve invalid; uncertain curve not estimated; uncertain curve in `PointEstimate`; stored point table in a knowledge mode; areal factor missing for a point curve or present for a basin-average curve | `generate_rainfall_frequency` under `refusals` | 2 |
| generation | Patterns: non-storm rows, wrong depth unit, peak window outside the grid; a positive-weight month with no eligible pattern | `generate_rainfall_frequency` under `refusals` | 2 |
| generation | `cadence-seam` (`Predictive` realization-cadence slots without `per_event_seam`) | the same | 2 |
| generation | `KnowledgeError` (for example `pool-dual-use`) | `draw_knowledge` | 2 |
| generation | A quantile or scale factor that cannot be represented (the engine's `UnrepresentableQuantileError`, a `ValueError`, or the generator's bare `RuntimeError`) | the generator; the plugin wraps the call (section 9) | 6 |
| post-condition | The written recipe binds to its inputs | `PatternSummaryDocument.check_recipe`, `ForcingUnitsDocument.check_recipe`, `RandomSlotsDocument.check_recipe` | 1 (a defect) |
| store | Read or write failures, throttling, termination | existing classification | 3 or 4 |

The retired `seed_source: seeds-json` is refused by the schema (exit 2).

## 5. The run: decide once, fan out

### 5.1 The planner (`sample-events`)

One `sample-events` job decides the whole run. The plugin calls `generate_rainfall_frequency(...,
master_seed=..., mode=..., realizations=R)` and gets an engine-layout recipe:

- `PointEstimate` and `Predictive` use `stochastics-single-pass-v1`;
- `FullUncertainty` uses `stochastics-full-uncertainty-v1`.

The recipe holds R × bins × M rows (M = `events_per_magnitude_bin`). It equals the reference engine's
`RainfallFrequencySimulation`'s decisions at that master seed.

The job belongs in a setup compute that runs once, like `build-catalog` and `prepare` (question 9). Every mode is
served, `Predictive` included.

### 5.2 The event jobs (`export-event`) and the fan-in

With the `recipe_slices` output the planner also cuts the recipe into slices for a cloud-compute run (Stochastics
contracts Section 30.10, `stochastics.recipe.slices.write_slices`): `slice-<s>.parquet` files of
`events_per_slice` rows (1,000 by default) and the slice index `index.json`, which numbers the jobs from
`first_event_number` (one row each, or `rows_per_job` rows). The slices are bit for bit the recipe's rows.

Each CC event's job reads the plan's side tables and the one slice holding its job, never the whole recipe, and
materializes its rows with the same calls a whole-recipe job makes: the job of event number n holds rows
`[(n − first_event_number) × rows_per_job, ...)`, which the index names. No job draws, and no plugin code computes
a realization, a stratum or a weight: they are the recipe's columns. The fan-in (section 7) joins the jobs'
responses with the planner's recipe, so a planned run is the whole run bit for bit, and it replays in the reference engine
as the whole run does.

### 5.3 Versioned seeds.json assignments

For the opt-in fixed sampling plan, declare planner outputs `recipe`,
`recipe_slices` and `seeds_json` (a file named `seeds.json`). Use one row per
job and positive `first_event_number`. The Stochastics `JobAssignments` adapter
copies stored plan values and binds the assignment file to the recipe and slice
index; the plugin does not derive a stream. The file contract is
`stochastics.sampling.job-assignments` 1.0 (Stochastics contracts section 42.1).

An event job declares `recipe_slices` and `seeds_json` inputs and sets
`event_index` to its CC event number. Starting at 1, 2 or any other positive
number is valid; the external number does not determine the realization.
Reordered jobs and retries retain the same sample, uniforms, seeds and weights.
The job summary records assignment and sample identities. A missing declared
file, a foreign recipe/plan/index, an out-of-range event number, or the legacy
Go `event_seed`/`realization_seed` format fails rather than silently falling back.

The planner still uses `seed_source: master-seed`; this versioned companion is
not the retired per-event generator. Existing unplanned and multirow slice
interfaces remain supported without the companion. This is an engineering
transport contract, not new scientific or cloud-deployment acceptance.

## 6. What each job writes

| Job | Output (data source: key below `<output root>/`) | Content |
|---|---|---|
| `sample-events`, whole run | `recipe`: `recipes/<run>/` | `recipe.json` with its Parquet members (`stochastics.recipe` 1.0), through `stochastics.recipe.parquet.write_recipe`. The embedded `patterns.parquet`, `units.parquet` and `slots.parquet` are the inputs' tables. |
| `sample-events`, optional | `recipe_slices`: `recipes/<run>/slices/` | `index.json` (`stochastics.recipe.slice-index` 1.0) and `slice-<s>.parquet`, through `stochastics.recipe.slices.write_slices`. |
| `sample-events` | the job summary (checkpoint marker and log) | `recipe_design`, `uncertainty_mode`, `recipe_fingerprint`, the input fingerprints (`frequency_curve_content_hash`, `frequency_ensemble_sha256` when present, `grid_fingerprint`, `unit_table_fingerprint`, `pattern_table_sha256`, `slot_table_sha256`), the areal-reduction warnings, and with slices their job layout (`recipe_slices`). |
| `sample-events` | no `event_manifest` | refused (section 4) |

The next job, outside this contract, materializes a Mode 2 event with:

- `stochastics.recipe.parquet.read_recipe`;
- `stochastics.contracts.PatternsArchive.read`;
- `stochastics.apply.write_rainfall_event(recipe, event_index, archive.prepared, buffer)`.

It writes per-sub-basin hyetographs, for example with `stochastics.exports.dss.write_gage_series`.
Handing that forcing to HEC-HMS is not possible yet (section 9).

## 7. How the post-processor fan-in receives it

The fan-in is this plugin's `assemble-frequency` action over `stochastics.postprocess`
([assemble-frequency-input-contract.md](assemble-frequency-input-contract.md)).

**Whole run.** The post-processor reads the recipe and the routed responses
(`stochastics.responses` 1.0, `stochastics.responses.parquet.read_responses`), then calls:

- `stochastics.responses.join`;
- `stochastics.postprocess.assemble(table, StratifiedAnnual(...))`.

This is the ordinary path. Failed events are the responses' status 2 (the missing channel).

**Per event job.** The post-processor runs as one job after the event compute. It reads the planner's recipe and
every job's responses from a key template naming `{event_number}`, for every job number `first_event_number …
first_event_number + realization_count × events_per_realization − 1` (no prefix listing; the product is the slice
index's `jobs`, which the optional `slice_index` input checks). A job whose responses are absent, or whose job
status is a failed status, leaves its rows' responses missing: they keep their planned weights and are read under
the measure's `missing_event_policy`, for every within-bin rule.

## 8. Every Stochastics function the plugin calls

| Step | Function |
|---|---|
| Curve | `FrequencyCurve.from_json`, `TabularFrequencyCurve.from_json`, `StoredPointMean.from_document`, `StoredPointMedian.from_document` |
| Stratification | `MagnitudeStratification.from_dict` |
| Areal reduction | `estimate_areal_reduction`, `ArealReductionFactor.from_dict`, `ArealReductionSource.from_dict` |
| Seasonality | `SeasonalitySource(...)` (constructor) |
| Patterns and units | `PatternsArchive.read` (`.prepared`), `ForcingUnitsDocument.read`, `PatternSummaryDocument.read`, `PatternSummaryDocument.check_units` |
| Slots | `RandomSlotsDocument.read` |
| Generation | `generate_rainfall_frequency` |
| Post-conditions | `PatternSummaryDocument.check_recipe`, `ForcingUnitsDocument.check_recipe`, `RandomSlotsDocument.check_recipe` |
| Writing | `stochastics.recipe.parquet.write_recipe`, `stochastics.recipe.slices.write_slices` |
| Export (downstream) | `read_recipe`, `stochastics.recipe.slices.read_job`, `stochastics.apply.write_rainfall_event`, `stochastics.exports.dss.write_gage_series` |
| Fan-in (post-processor) | `responses.parquet.read_responses`, `responses.join`, `postprocess.assemble` |

## 9. Gaps

| Gap | Effect |
|---|---|
| Areal-reduction records: `ArealReductionFactor` and `ArealReductionSource` have `to_dict`/`from_dict`, but no contract identifier or version. | Carried as attributes. A versioned record (`stochastics.frequency.areal-reduction` 1.0, say) would let a study author publish them as files. |
| Seasonality record: `SeasonalitySource` has no `to_dict`/`from_dict`; the fixed month weights have no record. | The plugin builds the source from the recipe's recorded form with the constructor. |
| Stratification record: the `MagnitudeStratification` dictionary has a `type` but no contract or version. | Attribute only (like `transposition_design`). |
| Pattern producers: nothing in the plugin chain produces `stochastics.patterns`, `stochastics.pattern-summary` or `stochastics.forcing-units`. Stochastics has `pattern_preparation.patterns_archive_from_templates` (section 24 templates to section 33), and the reference engine's bindings export them from it. The HEC-HMS DSS import is not implemented. | The study author supplies the documents. A later `prepare-patterns` action could call `patterns_archive_from_templates`. |
| Curve producer: nothing in the plugin produces the frequency-curve record (`stochastics.frequency.atlas14`'s curve needs the Atlas 14 service). | The study author supplies `frequency-curve.json`. |
| HEC-HMS hand-off of a Mode 2 event: `write_rainfall_event` and `dss.write_gage_series` exist, but no Stochastics function writes a `.met` for gage or specified-hyetograph precipitation, and `storms.csv` / `hms-runner` are SST only (`storm_path`, `x`, `y`). | Mode 2 recipes can be produced but not routed by `hms-runner`. |
| Chunking: `generate_rainfall_frequency` takes no `realizations_per_chunk` (the SST generator does). | A large whole-run `FullUncertainty` recipe is one chunk. |
| Unrepresentable values: the generator raises a bare `RuntimeError` when a quantile or scale is not representable. | It would exit 1 (internal). The plugin wraps the generator call to exit 6. Stochastics now names the quantile case (`UnrepresentableQuantileError`, exit 6 by name, never a refusal); the wrapper stays for the scale case. |
| Responses: `assemble-frequency` reads hms-runner's peak tables as `stochastics.responses` 1.0 (`stochastics_plugin.actions._peaks`), but hms-runner routes storm-transposition events only. | A Mode 2 event's responses come from a model that routes it, as `stochastics.responses` 1.0. |

## 10. Design choices (each question with its answer and the reason)

1. **Which curve forms are accepted, and how are they told apart?**
   Answer: the four records of section 2.1, dispatched on the file's `contract`. Uncertain
   section 26 curves must already be estimated; the plugin never estimates.

2. **Should a standalone section 25 parameter ensemble be a separate input** (the plugin would call
   `FrequencyCurve.estimate_ensemble`)?
   Answer: no. It enters only embedded as `imported_ensemble` in a section 26 record, so the
   ensemble digest and the curve's content hash are fixed before any CC event runs.

3. **Should stratification, areal reduction and seasonality be attributes now or versioned records?**
   Answer: attributes now (small, and recorded verbatim in the recipe's `configuration`).
   Records later (section 9), at which point data sources replace the attributes with no change to the
   recipe.

4. **Should the plugin compute the factor from the NUREG/CR-7271 table?**
   Answer: yes, as `areal_reduction_source: nureg-cr7271-table` through `estimate_areal_reduction`
   (the engine's `ArealReduction.Estimate`). Its warnings go into the summary and do not fail the job.

5. **Full patterns archive or summary plus units?**
   Answer: accept both. `sample-events` can run from the summary and units documents
   (smaller). `export-event` needs the archive.

6. **Where does the grid come from?**
   Answer: from the pattern documents (`grid` with its `grid_fingerprint`). Payload grid
   attributes are optional and must match. This prevents two declarations of one grid.

7. **Where does the run's seed come from?**
   Answer: the one `master_seed` attribute, in [0, 2^31) so the recipe replays in the reference engine. The planner decides
   every stream from it, the Latin hypercube over the run's realizations included, so no other seed exists.

8. **How does a CC event number map to the rows it exports?**
   Answer: through the slice index: the job is `event_number − first_event_number` (the index's
   `first_job_number`) and its rows are the index's `job_rows`. No plugin code computes a realization or a stratum;
   they are the rows' columns.

9. **Where does the planner run?**
   Answer: in a setup compute that runs once (like `prepare`). The event jobs declare its recipe and slices as
   inputs.

10. **What happens to absent or failed events?**
    Answer: their rows' responses are missing; the rows keep their planned weights and enter the missing-event
    channel under every rule, `importance_weighted` included, because the weights are the planner's. Nothing is
    re-run.

11. **Does `Predictive` run in cloud compute?**
    Answer: yes: the planner decides it like every mode and its jobs read their rows.

12. **Should the post-processor enumerate per-job keys or list the prefix?**
    Answer: enumerate from `realization_count × events_per_realization` (the slice index's `jobs`) and
    `first_event_number` with a key template, keeping the rule that no action lists a store prefix.

13. **Should a Mode 2 run offer the `event_manifest` output?**
    Answer: no. The section 10 event manifest is a storm-transposition view (storm, placement,
    multiplier), so the recipe itself is the event record.

14. **Where do `level_grids` go?**
    Answer: to the planner, which records them in the recipe's `assembly` block; the event jobs never need them.
