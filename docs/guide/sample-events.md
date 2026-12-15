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
| `rainfall-single-quantile` | `stochastics.recipe.single_quantile.generate_rainfall_single_quantile`: R events at `single_quantile_aep` (R is `events_per_magnitude_bin` in PointEstimate, `realization_count` in FullUncertainty), on the Mode 2 inputs without its sampling design; `assemble-frequency` summarizes it as a response distribution | [Mode 2](../design/mode2-input-contract.md); `_single_quantile` module docstring |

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
| `parametric` | `parametric`: a resolved parent (`user`, `catalog-pooled-gpd` or `regional`) and its `ParametricTranspositionDesign`, see [Parametric storm transposition](#parametric-storm-transposition) | `fixed-quota-annual` (`scope: annual`) or `iid-event` (`scope: poisson`) | `PointEstimate` |

Inputs: `catalog`, `watershed`, `transposition_domain`, optional `prepared` (the `prepare` cache; without it the
kernels are prepared in the job) and `seeds`; the parametric generator also takes `site_maxima`. Grid attributes: `time_step_hours` (every storm's step must equal
it), `window_steps`, `critical_duration_hours` (an integral multiple of the step), `antecedent_offset_steps`,
`unit_system`. Index 0 of the window is the start instant, so the critical duration, and the antecedent offset plus
the longest storm, must each fit in `window_steps - 1` steps. `basin_hit_probability` gives the annualizing rate `lambda_basin = p * operative arrival rate`;
events below `minimum_basin_depth` are sampled non-exceeding draws (status 2).

`payloads/sample-events.payload.json` (abridged): a two-stratum uniform design, five events per stratum.

```json
{
  "inputs": [
    {"name": "catalog", "paths": {"default": "{ATTR::scenario}/data/catalog/synthetic-six-storm.stormcat"}, "store_name": "FFRD"},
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

`payloads/sample-events-iid.payload.json` runs the IID event sampler; `payloads/sample-events-plan.payload.json`
plans a cloud-compute run (the recipe and its slices, section [Cloud compute](#cloud-compute)).

### Parametric storm transposition

`transposition_generator: parametric` keeps the catalog's storms as patterns and takes each synthetic event's
basin-average depth from a parent distribution (Stochastics guide *Parametric storm transposition*). The
`parametric` attribute holds the parent, the design and the layout:

| Key | Content |
|---|---|
| `parent` | the study options' `parent` block (`stochastics.recipe.options.ParentSettings`), resolved by `stochastics.recipe.study.resolve_parent` at `critical_duration_hours`; see the kinds below |
| `scope` | `annual`: strata of the annual non-exceedance, `events_per_stratum` synthetic years in each stratum of `magnitude` (`generate_sst_fixed_quota`, weight scope `fixed-quota-annual`); `poisson`: `synthetic_years` Poisson years of the parent's events, `magnitude` optional (`generate_sst_poisson_years`, weight scope `iid-event`) |
| `depth_units` | `in` or `mm`: the catalog's depth units, the parent's |
| `band_ends`, `scaling_mode`, `pattern_depth_exponent`, `minimum_pattern_depth`, `pattern_pairing`, `pattern_neighbours` | the `ParametricTranspositionDesign` of the parent; `minimum_pattern_depth` defaults to the pooled parent's threshold, else 0; `pattern_pairing` is `knn` by default (each magnitude's pattern comes from the storms nearest it in critical-duration basin depth, at least `pattern_neighbours` of them, default 50, at most the catalog's storms with an eligible pair) or `rank-band` (the alignment bands; the rule of recipes recorded without the option) |
| `rainfall_curves_aeps` | the AEP grid of the optional `rainfall_curves` output |

The parent kinds:

| `parent.kind` | Keys | What it is |
|---|---|---|
| `user` | `user`: `{form: annual, family, parameters}` (a family of `pynumerics.distributions.FAMILIES` with named parameters, KappaFour included) or `{form: pot-gpd, threshold, scale, shape, rate}` | a stated annual law, or a GPD over a threshold at a Poisson rate whose annual law is its Madsen GEV |
| `catalog-pooled-gpd` | `threshold` (a depth, or `score-test` with `threshold_candidates`), `season` (`pooled` or `seasonal`), `change_points` (`[K1, K2]` water-year block days, `seasonal` only) | `fit_basin_parent` on the catalog's pooled (storm, placement) pairs at the critical duration; the seasonal form's annual law is the `CompetingRisks` maximum of its seasons' GEVs |
| `regional` | `regional_family` (`auto`, `GLO`, `GEV`, `GNO`, `PE3` or `KappaFour`), `regional_simulation`, `regional_ratios` (`l_cv`, `t3`, `t4`) or the `site_maxima` input, `basin_index`, `homogeneity_simulations`, `homogeneity_seed`, and `experimental: true` (required) | a homogeneous region's growth curve times the basin index, read on a grown (GROW) region, which is experimental; `auto` chooses the family by Hosking and Wallis's Z on `site_maxima`; the index defaults to the exact SST curve's mean annual maximum; recorded `unqualified` |

Every kind takes `below_threshold`: `empirical` (the default: each year also holds the catalog's own pairs below the
threshold at their catalog rates), `zero-event`, or `scale` (`annual` only). A peaks-over-threshold parent (the pooled
fit, or a stated `pot-gpd`) is bound to the catalog re-rated to its exceedance rate, with the catalog's own storm
rate kept for the `empirical` rule, as the Stochastics guide binds it; the kernels bind the watershed as their one
sub-basin. `site_maxima` is a CSV with a header row naming the years and one row per site, an empty cell for a
year without a positive maximum. The recipes are `PointEstimate` recipes laid over synthetic years (`year_id`), so
they take `minimum_basin_depth`, `recipe_slices` and `fragility`; the event-manifest view is refused.

The optional outputs: `rainfall_curves` (JSON, contract `stochastics-plugin.parametric-rainfall-curves` 1.0) holds
`stochastics.recipe.parametric.parametric_rainfall_curves` on the basin and the watershed at the critical duration
(`scales`, `aeps`, `level_at_aep`, `levels`, `aep_at_level`, `standard_error`, the `scale_factors` by AEP, the
deepest pair's depth and the shares of the parent's rate above it, the `recipe_fingerprint` and the parent's
record), the rainfall check of the recipe before routing; it reads the recipe the run writes and does not change it.
`parent_record` (JSON) holds the resolved parent's record: its definition and below-threshold rule, and the fit with
its threshold selection, or the regional family's selection and index.

`payloads/sample-events-parametric.payload.json` (abridged; the compute manifest
`manifests/compute/sample-events-parametric.json` plans the same run): a stated GPD over 2 mm at 1.5 exceedances a
year in four annual strata of five synthetic years each, with the curves and the parent's record.

```json
{
  "outputs": [
    {"name": "recipe", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/parametric/recipe"}, "store_name": "FFRD"},
    {"name": "recipe_slices", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/parametric/slices"}, "store_name": "FFRD"},
    {"name": "rainfall_curves", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/parametric/rainfall-curves.json"}, "store_name": "FFRD"},
    {"name": "parent_record", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/parametric/parent.json"}, "store_name": "FFRD"}
  ],
  "actions": [
    {"name": "sample-events", "type": "sample-events", "attributes": {
      "transposition_generator": "parametric",
      "parametric": "{\"parent\": {\"kind\": \"user\", \"user\": {\"form\": \"pot-gpd\", \"threshold\": 2.0, \"scale\": 3.0, \"shape\": 0.1, \"rate\": 1.5}}, \"scope\": \"annual\", \"events_per_stratum\": 5, \"depth_units\": \"mm\", \"band_ends\": [0.5, 1.0], \"magnitude\": {\"type\": \"MagnitudeStratification\", \"min_aep\": 0.0001, \"max_aep\": 0.99, \"number_of_bins\": 4, \"scale\": \"normal\", \"rule\": \"uniform_in_probability\", \"skip_event_aep\": null}, \"rainfall_curves_aeps\": [0.5, 0.2, 0.1, 0.04, 0.02, 0.01, 0.002, 0.001]}",
      "master_seed": "4242", "time_step_hours": "1", "window_steps": "5", "critical_duration_hours": "1",
      "unit_system": "Metric", "polygon_coordinate_reference_system": "TEST", "first_event_number": "1",
      "events_per_slice": "4"}}
  ]
}
```

A fitted parent of the catalog's own pairs replaces `parent` with, for example,
`{"kind": "catalog-pooled-gpd", "threshold": "score-test", "threshold_candidates": [1.0, 1.5, 2.0, 2.5],
"season": "seasonal"}` and `scope: poisson` with `synthetic_years`. The fit needs at least ten storms with a pair
above the threshold (per season when seasonal); the six-storm fixture has too few and is refused.

### Study recipes (a finished study arm)

`transposition_generator: study-recipe` takes the bundle the Stochastics study runner writes, one SOP arm's folder, and
composes it into the routed recipe with `stochastics.recipe.study.compose_study_recipe`. The arm (SOP v1, SOP v2, or SOP
v2+: a study under `sampling.design: parametric`, its `parametric.json` restored by the composer, naive layout only), its
rate, its storm law, its temperature and its lapse rate all come from the bundle, so the payload makes no sampling
choice of its own. Two layouts sample the same law, and an importance curve is compared only with its own naive curve:

| `study_layout` | Recipe | Count |
|---|---|---|
| `naive` | the uniform design's events laid over Poisson synthetic years | `synthetic_years` (or `event_count`) |
| `importance` | site-mixture draws weighted by their likelihood ratios, plus `routed_recipe`, the same events under the uniform design's weights, which the holder routes | `event_count` |

| Input | Content |
|---|---|
| `study_bundle` | the study arm's folder, kind `study-bundle`: only its bundle files are fetched (the recipe and catalog records, the normalized and source catalogs, the seasonal weights, the lapse rate and elevation grid, the normal grid, the geometry). Publish a study's folder with `stochastics-plugin index-bundle <folder>`, which writes `.files.json` listing those files alone |
| `basin_file_index` | the HEC-HMS basin-file index (`stochastics.recipe.basin_files`: `date, base, basin_path, control_path`, and `base_order`, the staged order). With `resampled-date` and a study whose `initial_conditions.mode` is `per-year`, its dates must cover complete water years: a daily period-of-record index, not one basin file per storm |
| `state_record` | optional, with `starting_state: none` only: a state-record CSV the composer draws each event's states from |

Each event's basin file, `starting_state`:

- `resampled-date`: the event's date is drawn over the index's dates (`basin_state_record`), in its storm's calendar
  month, one record water year per synthetic year where the dates cover complete water years;
- `storm-date`: the file of the catalog storm's own date (`basin_day_tolerance` days around it);
- `none`: no basin file.

With an index, each event also draws one of the model's calibrated parameter sets, uniformly (`add_parameter_sets`,
stream `ParameterSet.Event`). The sets are `parameter_sets` in the order the model staged them, or the index's own
`base_order`; the two must agree. `add_basin_files` then maps (date, set) to the file. One `master_seed` decides
everything, and the same payload writes the same bytes.

A bundle whose catalog Stochastics normalized (`applied_by: stochastics`, every SOP bundle) reaches HEC-HMS with no
bias grid, unlike the model's own `SST_normalized.met`, because its storms are already scaled for each placement:
every event is its own scaled storm DSS and its own HEC-HMS run (about 35 s per runner invocation, hms-smoke stage 1).

`payloads/duwamish-sop-v1-naive.payload.json`, `-v1-importance`, `-v2-naive`, `-v2-importance` and `-v2plus-naive` are the Duwamish
smoke presets, at 100 synthetic years (1,000 v1 events at 10 a year; 4,081 v2 events at the counted rate 40.81). The
FFRD full size is 2,000 years: about 20,000 v1 events and 81,600 v2 events, roughly 75 hours of HEC-HMS for v2 on six
containers. The v2 window is 144 one-hour steps (143-hour storm groups); v1's is 73.

The v2+ preset composes the study's own parametric events: the pooled-GPD parent's magnitudes on the catalog's storm
patterns, each event a pattern scaled by its `multiplier`. `export-event` routes them from the study bundle:

- the DSS storm it writes is the event's scaled storm times its `multiplier` (the `storms.csv` weights table carries
  the multiplier too);
- the recipe's catalog is the parametric fit's (the study's at its law and rate, without its temperature, re-rated to
  the parent's rate), which `export-event` checks;
- `temperature_source: event-lapse` gives each event its own lapse-adjusted temperature, as for SOP v2.

The parametric checks (`parametric.json` against the bundle and the study file) run in `sample-events`; `prepare`
reads the record and lists its hash.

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

## Fragility capacities

Structures that can fail (dams, levees, breach sites) are declared in the optional `fragility` attribute. After the
generator has written the recipe, `stochastics.recipe.fragility.add_fragility` decides one capacity uniform per
structure and synthetic year and repeats it on every event of the year, so a year fails when any of its events
reaches the year's capacity. The recipe must be a single pass laid over synthetic years (`year_id`), for example
`iid-events` or `parent-events` with `synthetic_years`, or `annual-maxima`; any other recipe is refused (exit 2).

| Key | Content |
|---|---|
| `design` | `independent` (default: one uniform per structure for its failure modes combined by De Morgan's rule), `competing-risks` (one uniform per failure mode), `segment-pick-one` (one breach site of each levee segment per year, at the full segment curve), `segment-downscale` (every site at the downscaled segment curve) |
| `master_seed` | optional; the run's `master_seed` by default |
| `structures` | each with its content `token` (for a reservoir, the reservoir's own content token), and either `curves` (inline `stochastics.fragility.response-curve` 1.0 records) or `source` (a file of the `fragility_curves` input); `segment` and `sites` for the segment designs |

A `source` names the file's `format`, its `path_key` in `fragility_curves` (default `default`) and a `location`:

| `format` | Reader | Keys |
|---|---|---|
| `plugin` | `read_plugin_curves`: the fragility-curve plugin's model JSON or location CSV; the curves of `location` | `load_units` (`ft`, `m` or `percent-height`); optional `modes`, a subset of the location's failure modes |
| `system-response` | `read_system_response`: the mean curves of a System-Response analysis | `modes` (the curve names, for example `systemResponseCurve`); optional `load_units` (read from `unitSystem` otherwise) |
| `response-function-xml` | `read_response_function_xml`: a `SystemResponseFunction` XML element, or an element holding one such as a `ReservoirModel` | `load_units` (`ft` or `m`) |

`fragility_curves` takes one file per path key, named by the payload. The recipe gains the columns
`u__Fragility:<token>` (`u__Fragility:<token>.<mode>` under `competing-risks`) and `fragility_location__<segment>`
(`segment-pick-one`), Stochastics contracts Section 30.13. The reference engine's recipe replay reads the combined
`u__Fragility:<token>` column of a reservoir with a fragility curve; the segment columns are for external consumers.
Slices carry the columns unchanged, so every event job reads its year's uniform. The uniforms live in the recipe and
its slices only: `export-event`'s HEC-HMS products (`storms.csv`, the `.met` file, DSS) do not carry them, because
HEC-HMS has no fragility input; a consumer that triggers breaches reads them from the recipe.

`payloads/sample-events-fragility.payload.json` (abridged; the compute manifest
`manifests/compute/sample-events-fragility.json` plans the same run): ten Poisson synthetic years of the IID event
sampler, a dam with an inline curve and a levee location with two failure modes read from the fragility-curve
plugin model.

```json
{
  "inputs": [
    {"name": "fragility_curves", "paths": {"levees": "{ATTR::scenario}/data/fragility/fragility-curves.json"}, "store_name": "FFRD"}
  ],
  "actions": [
    {"name": "sample-events", "type": "sample-events", "attributes": {
      "transposition_generator": "iid-events", "synthetic_years": "10", "master_seed": "12345",
      "fragility": "{\"design\": \"independent\", \"structures\": [{\"token\": \"133277878bd6be85ba410b8b7ff7a3ce6bf9c71ff2d0fa0a3e41d8949a1ba945#0\", \"curves\": [{\"contract\": \"stochastics.fragility.response-curve\", \"version\": \"1.0\", \"kind\": \"system-response\", \"load_units\": \"m\", \"structure\": \"Dam\", \"mode\": null, \"toe\": null, \"top\": null, \"loads\": [300.0, 304.0, 308.0], \"probabilities\": [0.0, 0.3, 1.0]}]}, {\"token\": \"81f37a6b9784c5ef5993c8673f5eb510419b46bd720d2347dd036e2064d2dd54#0\", \"source\": {\"format\": \"plugin\", \"path_key\": \"levees\", \"location\": \"Levee A\", \"load_units\": \"ft\"}}]}"}}
  ]
}
```

## Modes and seeds

| Attribute | Values |
|---|---|
| `uncertainty_mode` | `PointEstimate` (one realization), `FullUncertainty` (`realization_count` knowledge realizations, one knowledge draw each), `Predictive` (one knowledge draw per event) |
| `seed_source` | `master-seed` with `master_seed` (the only source: one job decides the whole run) |

## Cloud compute

### Fixed sampling plans for rainfall frequency

The rainfall-frequency family optionally accepts `sampling_plan` attributes with
`design_id`, a positive integer `revision`, and `ku_method` and `nv_method`
(`MonteCarlo` or `LatinHypercube`). Stochastics decides the entire design before
execution, including independent NV randomization within each KU realization.
An optional `sampling_plan` output writes the versioned JSON companion. To replay,
supply that file as the `sampling_plan` input and omit the plan attributes.
The curve, patterns, model binding, allocation and master seed must match the
stored design. The recipe embeds the complete plan and records its identity.

Plan generation supports `PointEstimate` and `FullUncertainty`. Predictive mode,
secondary-source expansion and other plugin families refuse this option. Existing
payloads without it keep their supported sampling layout. Plan files travel through
the same file/S3 stores as recipe artifacts; no eventstore is required. A fixed
plan cannot grow during a run: create a new revision for additional samples.
Never interpret stratum masses as importance likelihood ratios. See the engine's
sampling-plan contract for supported KU source seeds and weight semantics.

A cloud-compute run decides once and fans out. One `sample-events` job (the planner, in a setup compute that runs
once) writes the whole recipe and, with the `recipe_slices` output, cuts it into slices
(`stochastics.recipe.slices.write_slices`): `slice-<s>.parquet` files and the slice index `index.json`
(`stochastics.recipe.slice-index` 1.0), which digests every slice. Every CC event is then one `export-event` job that
reads only its own rows, and `assemble-frequency` joins the jobs' responses with the planner's recipe, so a planned
run's curves are the whole run's bit for bit, in every family, generator, design and mode.

| Attribute | Content |
|---|---|
| `first_event_number` | the number of the first event job (default 1, usually the first `CC_EVENT_NUMBER`); job n is the job of event number `first_event_number + n` |
| `rows_per_job` | the recipe rows one job exports and routes (default one row; one chain for the chain families, whose jobs must hold whole chains) |
| `events_per_slice` | the rows of one slice file, a whole number of jobs (default 1,000 rows rounded up to whole jobs) |
| `strata_per_chunk` | cuts a single-pass recipe into chunks of whole strata; a single-pass plan of more than 20,000,000 rows is written only when chunked |

The run has `realization_count x events_per_realization / rows_per_job` jobs (the index's `jobs`). A row the recipe
does not route is still one job's row; its job writes no forcing, only a not-routed notice, and `assemble-frequency`
reads it as not routed. The seed-generator plugin's `seeds.json` (per-plugin `event_seed` and `realization_seed`) is
not read: the retired `seed_source: seeds-json` is refused, and so is a recipe of the retired per-event layout
wherever it is read. The `seeds_json` output and input are a different file: the opt-in versioned job assignments
of a fixed sampling plan (`stochastics.sampling.job-assignments` 1.0), which the planner writes from its stored
values and an event job reads to select its job; a file in the Go `event_seed`/`realization_seed` format is refused.

## Outputs

| Output | Content |
|---|---|
| `recipe` | the recipe directory (`recipe.json` and its Parquet members) |
| `recipe_slices` | optional: the slice directory (`index.json` and `slice-<s>.parquet`), see [Cloud compute](#cloud-compute) |
| `event_manifest` | optional, fixed-quota storm transposition: the event-manifest view of each realization (`realization-<r>.events.parquet` and `.csv`) |
| `rainfall_curves` | optional, parametric storm transposition: the recipe's rainfall-frequency curves by scale (JSON) |
| `parent_record` | optional, parametric storm transposition: the resolved parent's record (JSON) |

## Refusals

All before any input is fetched, exit 2 unless noted:

- attributes or inputs of another family or generator (each message names the family they belong to);
- `seed_source: seeds-json`; a `PointEstimate` or `Predictive` run with `realization_count` other than 1;
  `strata_per_chunk` in `FullUncertainty`; `events_per_slice` or `rows_per_job` without the `recipe_slices` output;
  a job size or slice size the recipe cannot be cut into, or a single-pass plan above the row limit unchunked;
- the event-sampler generators with `FullUncertainty`, `Predictive` or `catalog_uncertainty` (a [stub](../stubs.md));
- `event_manifest` with an event-sampler generator (the view lists fixed-quota events only);
- the parametric generator outside a `PointEstimate` recipe without catalog uncertainty, with an attribute of
  another generator, with the other scope's count, with a regional key under another parent kind, or with a
  parent the study options refuse, or a regional parent without `experimental: true`; at run time a regional parent with both or neither of `regional_ratios` and
  `site_maxima` (or `auto` without `site_maxima`), a malformed `site_maxima`, the event-manifest view, and any
  refusal of the resolution, the fit (for example too few storms above the threshold), the design or the generator;
- `fragility` in `FullUncertainty`, a structure with both or neither of `curves` and `source`, a `source` key its
  format does not take or a required key it lacks; at run time a recipe without synthetic years, a
  `fragility_curves` path, location or failure mode that is missing, a `fragility_curves` input without
  `fragility`, and any refusal of a curve reader or of `add_fragility`;
- the contract refusals: see each input contract's refusal section. A value the rainfall- or volume-frequency
  generator cannot represent (an unrepresentable quantile or scale factor) exits 6; an unreadable or inconsistent input exits 3.

## Next

`export-event` reads `recipe` (and, for storm transposition, the catalog) to write one event's runner inputs;
`assemble-frequency` reads the recipe with the routed responses.
