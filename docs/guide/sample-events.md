# Sampling decisions: `sample-events`

`sample-events` makes every sampling decision of a run before anything is routed and writes it as an event
recipe (contract `stochastics.recipe` 1.0): one row per event with its stratum, weight, status, month and window
start, and the decisions of its design. A consumer applies the recipe without drawing a random number. The
action is a thin call into one Stochastics generator, chosen by `recipe_design_family`.

| `recipe_design_family` | Generator | Input contract |
|---|---|---|
| `storm-transposition` (default) | `stochastics.recipe.sst`: `generate_sst_fixed_quota`, `generate_sst_iid`, `generate_sst_annual_maxima`, `generate_sst_parent_events` (by `transposition_generator`) | [storm transposition](../design/storm-transposition-input-contract.md) |
| `rainfall-frequency` (Mode 2) | `stochastics.recipe.rainfall.generate_rainfall_frequency` | [Mode 2](../design/mode2-input-contract.md) |
| `volume-frequency` (Mode 1) | `stochastics.recipe.volume.generate_volume_frequency` (with `prepare_hydrograph_patterns`) | [Mode 1](../design/mode1-input-contract.md) |
| `chain-continuous`, `chain-inflow-events` | `generate_continuous_met`, `generate_inflow_record_events` (date-index chains over a record) | [date-index chains](../design/chain-input-contract.md) |

`secondaries` adds secondary sources to a rainfall- or volume-frequency recipe through
`stochastics.recipe.secondaries.add_secondaries` ([secondary sources](../design/secondaries-input-contract.md)).
The mathematics of every family is on the Stochastics technical reference pages.

## Storm transposition

| `transposition_generator` | Design | Weight scope | Modes |
|---|---|---|---|
| `fixed-quota` (default) | `transposition_design`: `UniformTranspositionDesign` (`strata_count`; 1 is plain SST), `EnumeratedDepthDesign` (`strata_count`, `shallow_tail_mass`, `deep_tail_mass`) or `ParametricTranspositionDesign` (a parent law, band ends, optional parent strata); `events_per_stratum` per stratum | `fixed-quota-event` | `PointEstimate`, `FullUncertainty` (optionally `catalog_uncertainty: year-block-bootstrap`), `Predictive` (whole run, `knowledge_group_count`) |
| `iid-events` | `event_sampler`: IID storm occurrences over Poisson synthetic years (`synthetic_years`) or a fixed `event_count` | `iid-event` | `PointEstimate` |
| `annual-maxima` | `event_sampler`: one annual draw per synthetic year (`below_threshold` required) | `annual-maximum` | `PointEstimate` |
| `parent-events` | `event_sampler` with `parent_strata`: parent-first stratified magnitudes | the strata's scope | `PointEstimate` |

Inputs: `catalog`, `watershed`, `transposition_domain`, optional `prepared` (the `prepare` cache; without it the
kernels are prepared in the job) and `seeds`. Grid attributes: `time_step_hours` (every storm's step must equal
it), `window_steps`, `critical_duration_hours` (an integral multiple of the step), `antecedent_offset_steps`,
`unit_system`. `basin_hit_probability` gives the annualizing rate `lambda_basin = p * operative arrival rate`;
events below `minimum_basin_depth` are sampled non-exceeding draws (status 2).

`payloads/sample-events.payload.json` (abridged): a two-stratum uniform design, five events per stratum.

```json
{
  "inputs": [
    {"name": "catalog", "paths": {"default": "{ATTR::scenario}/data/catalog/synthetic-six-storm.pyhcatlg"}, "store_name": "FFRD"},
    {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed.geojson"}, "store_name": "FFRD"},
    {"name": "transposition_domain", "paths": {"default": "{ATTR::scenario}/data/geometry/transposition-domain.geojson"}, "store_name": "FFRD"},
    {"name": "prepared", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/prepare/six-storm.prepared.npz"}, "store_name": "FFRD"}
  ],
  "outputs": [
    {"name": "recipe", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/point-estimate"}, "store_name": "FFRD"},
    {"name": "event_manifest", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/point-estimate-manifests"}, "store_name": "FFRD"}
  ],
  "actions": [
    {"name": "sample-events", "type": "sample-events", "attributes": {
      "transposition_design": "{\"type\": \"UniformTranspositionDesign\", \"strata_count\": 2}",
      "events_per_stratum": "5", "master_seed": "12345", "time_step_hours": "1", "window_steps": "5",
      "critical_duration_hours": "1", "unit_system": "Metric", "polygon_coordinate_reference_system": "TEST"}}
  ]
}
```

`payloads/sample-events-iid.payload.json` runs the IID event sampler; `payloads/sample-events-seeds.payload.json`
runs one CC event from `seeds.json`.

## Rainfall frequency (Mode 2)

A precipitation-frequency curve, a magnitude stratification and prepared storm patterns. Each event draws a
stratified depth, an areal reduction factor, a month from the seasonality weights, a pattern eligible in that
month, and the factor that scales the pattern's critical-duration peak to the depth.

| Input | Content |
|---|---|
| `frequency_curve` | the curve record (JSON) |
| `storm_patterns`, or `pattern_summary` with `forcing_units` | the prepared patterns (`stochastics.patterns` 1.0), or their summary (`stochastics.pattern-summary` 1.0) and the forcing-unit table (`stochastics.forcing-units` 1.0) |
| `random_slots` | optional: the model's random-slot declaration (`stochastics.random-slots` 1.0) |
| `level_grids` | optional: the holder's full-uncertainty level grids |

Required attributes: `magnitude_stratification`, `events_per_magnitude_bin`, `seasonality_month_weights`,
`areal_reduction_source` (`none` for a basin-average curve, `nureg-cr7271-table` with `drainage_area` and
`hydrologic_unit_region`, or `supplied` with `areal_reduction_factor`). Optional: `pattern_scaling_mode`
(`entire_pattern` or `peak_duration_window`), `seasonality_uncertainty`, `areal_reduction_uncertainty`,
`epistemic_scheme`, `model_configuration_hash`.

`payloads/rainfall-frequency.payload.json` (the action's attributes):

```json
{"recipe_design_family": "rainfall-frequency", "master_seed": "20261022",
 "magnitude_stratification": "{\"type\": \"MagnitudeStratification\", \"min_aep\": 0.002, \"max_aep\": 0.5, \"number_of_bins\": 2, \"scale\": \"normal\", \"rule\": \"midpoint\", \"skip_event_aep\": null}",
 "events_per_magnitude_bin": "3",
 "seasonality_month_weights": "[1, 1, 1, 2, 3, 4, 5, 5, 4, 3, 2, 1]",
 "areal_reduction_source": "supplied", "areal_reduction_factor": "{\"fixed_factor\": 0.9}"}
```

with the inputs `frequency_curve`, `pattern_summary` and `forcing_units`. The `midpoint` rule of this small
example is a quadrature rule: its curve is exact only at the bin edges. Use `uniform_in_probability` or
`importance_weighted` when the curve is read between them (Stochastics technical reference, "Magnitude
stratification").

## Volume frequency (Mode 1)

An average-flow or volume frequency curve over the critical duration and inflow hydrograph patterns for the
primary source (`primary_source`). Inputs: `frequency_curve`, and `hydrograph_patterns` or `pattern_summary` with
`forcing_units`; for secondary sources `secondary_patterns` and `secondary_record`. Attributes as Mode 2, plus the
grid (`time_step_hours`, `window_steps`, `critical_duration_hours`) when the patterns come as hydrographs.
`payloads/volume-frequency.payload.json` adds a copula-linked and a seasonal kNN secondary.

## Date-index chains

`chain-continuous` draws continuous meteorologic horizons and `chain-inflow-events` inflow event windows or
horizons from a `record` input (a CSV read by `stochastics.records.read_csv_record` under `record_table`). The
chain method is `block` (`block_steps`), `stationary` (`mean_block_steps`) or `knn` (`neighbour_count`,
`chain_features`); `season_window` limits which record steps stand in for a date; `record_uncertainty` adds
year-block record variants. `payloads/chain.payload.json` and `payloads/chain-continuous.payload.json` are worked
examples.

## Modes and seeds

| Attribute | Values |
|---|---|
| `uncertainty_mode` | `PointEstimate` (one realization), `FullUncertainty` (`realization_count` knowledge realizations, one knowledge draw each), `Predictive` (one knowledge draw per event; whole run only) |
| `seed_source` | `master-seed` with `master_seed` (one job, the whole run); `seeds-json` with `event_number` (usually `{ENV::CC_EVENT_NUMBER}`), `first_event_number`, `run_seed`, and the `seeds` input (one job per CC event, one recipe row) |

Under `seeds-json` an event's offset is `event_number - first_event_number`; its realization is `offset // E` and
its row `offset mod E`, with `E` the run's events per realization. A recipe that reads the realization seed
(`FullUncertainty` with catalog uncertainty, or rainfall-frequency `FullUncertainty`) must be numbered from 0, as
seed-generator's realization model numbers events; a misaligned numbering is refused. A Latin-hypercube epistemic
design over the run's realizations needs `run_seed`, shared by every CC event of the run.

## Outputs

| Output | Content |
|---|---|
| `recipe` | the recipe directory (`recipe.json` and its Parquet members); per CC event at a key holding `{ENV::CC_EVENT_NUMBER}` |
| `event_manifest` | optional, fixed-quota storm transposition: the event-manifest view of each realization (`realization-<r>.events.parquet` and `.csv`) |

## Refusals

All before any input is fetched, exit 2 unless noted:

- attributes or inputs of another family or generator (each message names the family they belong to);
- `Predictive` with `seeds-json`; a `PointEstimate` or `Predictive` run with `realization_count` other than 1;
  `seeds-json` attributes with `master-seed`;
- the event-sampler generators with `FullUncertainty`, `Predictive` or `catalog_uncertainty` (a [stub](../stubs.md));
- `event_manifest` with an event-sampler generator (the view lists fixed-quota events only);
- the contract refusals: see each input contract's refusal section. A value the rainfall- or volume-frequency
  generator cannot represent (an unrepresentable quantile or scale factor) exits 6; an unreadable or inconsistent input exits 3.

## Next

`export-event` reads `recipe` (and, for storm transposition, the catalog) to write one event's runner inputs;
`assemble-frequency` reads the recipe with the routed responses.
