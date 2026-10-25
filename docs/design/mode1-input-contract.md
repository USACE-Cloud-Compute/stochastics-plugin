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
stratified measure. `export-event` writes an event's inflow for HEC-HMS (section 6).

Scientific validation of the recipes is out of scope: the tests compare every recipe with the direct Stochastics
calls (`tests/test_mode1.py`), which reproduce the Hydrologics driver's draws.

## 6. Export of an event's inflow (`export-event`, `volume-hydrograph`)

`export_formats: ["volume-hydrograph"]` (alone, no catalog) exports recipe row `event_index - first_event_number`
of a `volume-frequency` recipe (another design is an input error, exit 3) into `event_products/volume-hydrograph/`:

| File | Content |
|---|---|
| `<output_stem>-event-<row>.dss` | The scaled inflow hydrograph of the recipe's primary source, materialized by `stochastics.apply.hydrograph.write_volume_event` from `hydrograph_patterns` (the document the recipe was decided on, prepared again on the recipe's own grid; another document is refused by its pattern table, exit 2), written by `stochastics.exports.dss.write_flow_series` as one `INST-VAL` `FLOW` series in `CFS` or `M3/S` (the grid's unit system) at the grid's step: value `t` at `event_start + t * step`, the flow at the step's start, which is how HEC-HMS's own flow gages and prepared hydrographs define it. Pathname `/<gage_basin_name>/<gage_location>/FLOW//<E>/<gage_version>/`. Beside it, one series per secondary source the recipe decides, at its `secondary_gages` location, stamped alike (the engine binds every source on the same step): a copula-linked secondary's own pattern scaled by its recorded factor (`stochastics.apply.secondaries.write_copula_secondary_event`, the pattern from `secondary_patterns`, prepared as sample-events prepared it: on the recipe's grid at the secondary's own `critical_duration_hours`), and a seasonal secondary's series of the `record` input gathered at its chain through any record variant (`write_seasonal_secondary_event`; `record_table` reads the record as sample-events read `secondary_record`, and its chain fingerprint must equal the recipe's) |
| `<output_stem>-event-<row>.gage` | The HEC-HMS 4.13 gage file of that series (`stochastics.exports.hms_gage.write_gage_file`): one `Flow` gage per source, named by its location, `External DSS`, `Filename` `<gage_dss_directory>\<dss file>`, one variant from the first to the last stamp (`flow_series_window`), modified `gage_modified_time` (required) |
| the `control_specification` file name | With a `control_specification` input: its start and end rewritten to that window (`stochastics.exports.hms_met.rewrite_control`); its time interval is left as given and must suit the grid's step |

| Attribute | Content |
|---|---|
| `event_index`, `first_event_number` | The row exported |
| `gage_location` | The primary's B part and gage name (the recipe's primary source name when absent) |
| `secondary_gages` | `{token: {location, series?, scaling_mode?}}` for every secondary the recipe decides (exactly those): the location, a seasonal secondary's series of the record (its only series when absent), and a copula-linked secondary's pattern-set scaling mode (`entire_pattern`, the engine's default for a pattern set, or `peak_duration_window`) |
| `record_table` | With seasonal secondaries: the spec of the `record` input |
| `gage_basin_name`, `gage_version` | The A and F parts |
| `gage_modified_time` (required) | The `.gage` modified time, ISO 8601 (byte-stable output) |
| `gage_manager_name`, `gage_dss_directory` | The gage manager name (`output_stem` by default) and the DSS directory of `Filename` (`data` by default) |

The HEC-HMS basin model's source element reads the gage through `Flow Method: GAGE_FLOW` and `Flow Gage:
<gage_location>` (each secondary's source element through its own location); the basin model stays the modeller's.
An event the recipe does not route (status other than 0) writes
`<output_stem>-event-<row>.not-routed.json` instead. Refusals (exit 2): another format beside it, a missing
`event_index`, `hydrograph_patterns` or `gage_modified_time`, a modified time that is not ISO 8601, a `catalog`
input, a `record` input without seasonal secondaries, `secondary_gages` that do not name exactly the decided
secondaries or repeat a location, a series the record lacks or in another unit than the grid's, seasonal
secondaries without `record_table`, and a record or secondary patterns other than the recipe's; a Stochastics build without the flow-series or gage-file writer is the stub of `docs/stubs.md`.
The tests (`tests/test_flow_export.py`) compare the series bit for bit with `write_volume_event` and the secondary
kernels called directly, and the `.gage` and `.control` byte for byte with the Stochastics writers; the Stochastics
writers are themselves tested against HEC-HMS 4.13's own records and gage files, and the secondary kernels against
the engine's per-source inflows. HEC-HMS was not run on these files, and no scientific validation
is claimed.
