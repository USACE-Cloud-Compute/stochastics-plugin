# Mode 1 input contract for `sample-events`

`recipe_design_family: volume-frequency` decides a flow-based stochastic run (Mode 1): for every event the
stratified non-exceedance probability and weight, the frequent-event skip, the month and its calendar anchor, the
inflow hydrograph pattern, the target mean flow over the critical duration and the factor that scales the pattern
to it. The generator is `stochastics.recipe.volume.generate_volume_frequency`; the plugin reads the inputs and
routes them (`stochastics_plugin.actions._mode1`). Secondary sources join the recipe as the
[secondaries contract](secondaries-input-contract.md) states.

## 1. Data sources

| Data source | Content |
|---|---|
| `frequency_curve` (file, required) | One `stochastics.frequency.curve` 1.0 record (`FrequencyCurve.from_json`) of the maximum **average flow** (cfs or cubic metres per second) or **volume** (acre-feet or cubic metres) over the critical duration, in the grid's unit system, at the grid's critical duration. Certain, or uncertain with an estimated or imported ensemble. A tabular curve or a stored point table is refused (exit 2). |
| `hydrograph_patterns` (file) | The inflow hydrographs, `stochastics-plugin.hydrograph-patterns` 1.0 (section 2), prepared on the payload's grid for `primary_source` by `stochastics.hydrograph_preparation.prepare_hydrograph_patterns` and `HydrographPreparation.to_prepared` with `primary_source_units` |
| `pattern_summary` + `forcing_units` (directories) | In place of `hydrograph_patterns`: the pattern-summary (kind `hydrograph`) and forcing-units (one `source` row) documents a pattern holder exported (`stochastics.pattern-summary` 1.0, `stochastics.forcing-units` 1.0); their grid is the generator's, and payload grid attributes must equal it |
| `random_slots` (directory, optional) | The model's random slots (`stochastics.random-slots` 1.0): event-cadence uniform and seed slots, and realization-cadence percentile and row slots in the knowledge-uncertainty modes |

`storm_patterns` (storm patterns) is refused. Give the hydrographs once: the document, or the two documents.

## 2. The hydrograph patterns document

```json
{"contract": "stochastics-plugin.hydrograph-patterns", "version": "1.0",
 "base_record": {"start": "2001-01-01T00:00:00", "step_hours": 24.0, "values": [300.0, 310.0]},
 "patterns": [
   {"name": "spring_flood", "series": {"start": "2001-03-01T00:00:00", "step_hours": 24.0,
                                       "values": [100.0, 400.0, 900.0]},
    "weight": 1.0, "eligible_months": [false, false, true, true, true, true, false, false, false, false, false, false]},
   {"name": "base_window", "window": ["2001-01-10T00:00:00", "2001-01-22T00:00:00"]}]}
```

- A pattern is a direct regular flow series (`series`) or a date window over `base_record` (`window`: the samples
  at or after its start and at or before its end), each a `HydrographEntry`; `weight` defaults to 1 and
  `eligible_months` (twelve flags, January first) to every month.
- Timestamps are naive ISO 8601, the start of the first sample; flows are in the grid's flow unit (cfs for
  `USCustomary`, cubic metres per second for `Metric`).
- Preparation resamples each pattern onto the grid by linear interpolation (its first sample is step 0, values
  after its last sample hold it, missing values read as zero) and finds its peak critical-duration window (ties to
  the earliest), the engine's `HydrographPatternSet.Prepare`. A zero-weight pattern cannot be summarized: leave it
  out.

## 3. Attributes

| Attribute | Content |
|---|---|
| `magnitude_stratification`, `events_per_magnitude_bin`, `seasonality_month_weights` (required) | As in Mode 2: `MagnitudeStratification.to_dict`, the events per bin, twelve month weights |
| `time_step_hours`, `window_steps`, `critical_duration_hours` | The routing grid (zero antecedent offset): required with `hydrograph_patterns`; with the documents optional and checked against them |
| `anchor_year`, `anchor_day_of_month`, `unit_system` | The grid's calendar anchor and unit system |
| `primary_source` | The model's name of the primary source (default `Inflow`; `hydrograph_patterns` only) |
| `pattern_scaling_mode` | `entire_pattern` (default) or `peak_duration_window` (where the holder applies the factor) |
| `uncertainty_mode`, `realization_count` | `PointEstimate` (default), `Predictive` or `FullUncertainty` with its realizations |
| `seasonality_uncertainty`, `epistemic_scheme` | The knowledge-uncertainty modes: a `SeasonalitySource` (`WilsonScore` or `Dirichlet`) and the epistemic design |
| `model_configuration_hash` | The holder's configuration SHA-256, recorded in the recipe; must equal the `random_slots` document's |
| `master_seed` | The engine master seed; `seed_source` must be `master-seed` |

## 4. Refusals and exit codes

| Request | Exit |
|---|---|
| `seed_source: seeds-json` (the generator has no cloud-compute layout); a storm-transposition or rainfall-frequency-only attribute (`areal_reduction_*`, `drainage_area`, `hydrologic_unit_region`, the transposition attributes); a chain attribute | 2, before any input is fetched |
| a tabular curve or stored point table; `storm_patterns`; both pattern forms; `hydrograph_patterns` without the grid attributes; `primary_source` with the documents; an `event_manifest` output; a transposition or `level_grids` input; any refusal of `generate_volume_frequency` (units, duration, grid, seasonality, slots, modes) | 2 |
| an unreadable curve record, document or table; a hydrograph document of another contract or whose entries the engine refuses | 3 |
| an unrepresentable quantile or scale factor (the generator's `RuntimeError`) | 6 |
| a recipe that does not bind to its documents (`check_recipe`) | 1 |

## 5. Outputs and downstream

The recipe (`stochastics.recipe` 1.0, design `volume-frequency`, `write_recipe`) is the `recipe` output; its
events carry `nonexceedance`, `weight`, `stratum_id`, `month`, `event_start`, `magnitude`, `target`, `pattern_id`
and `scale_factor`. The model that holds the hydrographs applies them (`stochastics.apply.hydrograph.write_volume_event`
for a holder that keeps the prepared flows). `assemble-frequency` assembles the routed responses under the
stratified measure. `export-event` has no HEC-HMS hydrograph writer: the `volume-hydrograph` format is the stub of
the missing flow gage series (`docs/stubs.md`).

Scientific validation of the recipes is out of scope: the tests compare every recipe with the direct Stochastics
calls (`tests/test_mode1.py`), which reproduce the Hydrologics driver's draws.
