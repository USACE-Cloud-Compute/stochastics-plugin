# Storm-transposition input contract of `sample-events`

`recipe_design_family: storm-transposition` (the default) samples a storm catalog bound to a watershed and a
transposition domain. `transposition_generator` selects the Stochastics generator that makes the sampling
decisions; the plugin reads the attributes, binds the inputs and routes them, and every computation is a
Stochastics call (`src/stochastics_plugin/actions/sample_events.py`, `src/stochastics_plugin/actions/_sst_events.py`).

## 1. Inputs and grid (every generator)

| Data source | Content |
|---|---|
| `catalog` | the catalog blob (`stochastics.catalog.blob.load_blob`) |
| `watershed`, `transposition_domain` | GeoJSON polygons in `polygon_coordinate_reference_system` |
| `prepared` (optional) | the `prepare` action's cache of the same binding (`load_prepared`) |
| `seeds` (`seed_source: seeds-json`) | `seeds.json` from seed-generator-plugin |

The model grid is `GridDeclaration(time_step_hours, window_steps, critical_duration_hours,
antecedent_offset_steps, unit_system)`; all three of the first attributes are required.

## 2. Generators

| `transposition_generator` | Stochastics generator | Recipe design | Weight scope | Modes |
|---|---|---|---|---|
| `fixed-quota` (default) | `recipe.sst.generate_sst_fixed_quota` over `TranspositionSamplingDesign.from_dict(transposition_design)` | `sst-uniform`, `sst-enumerated-depth`, `sst-parametric` | `fixed-quota-event` | PointEstimate, FullUncertainty (catalog year-block bootstrap optional), Predictive (whole run) |
| `iid-events` | `recipe.sst.generate_sst_iid` over `sampling.events.create_event_sampler` | `sst-iid` | `iid-event` | PointEstimate |
| `annual-maxima` | `recipe.sst.generate_sst_annual_maxima` over the same sampler (a parent is required) | `sst-annual-maxima` | `annual-maximum` | PointEstimate |
| `parent-events` | `recipe.sst.generate_sst_parent_events` over `sampling.parent_strata.create_parent_sampler` | `sst-parametric` | `parent_strata.weight_scope` | PointEstimate |

### 2.1 Fixed-quota designs

`transposition_design` is the design dictionary and `events_per_stratum` the quota of every stratum:

| `type` | Keys | What it is |
|---|---|---|
| `UniformTranspositionDesign` | `strata_count` | exposure-weighted storms and uniform placements in depth-rank strata; `strata_count: 1` is plain SST |
| `EnumeratedDepthDesign` | `strata_count`, `shallow_tail_mass`, `deep_tail_mass` | every storm-placement pair enumerated and cut into depth bands at log-spaced tail masses |
| `ParametricTranspositionDesign` | `parent`, `depth_units`, `band_ends`, `scaling_mode`, `magnitude`, `pattern_depth_exponent`, `minimum_pattern_depth` | the parametric design with band strata, or parent strata when `magnitude` is given |

The parametric design scales each transposed storm into sub-basin hyetographs, which needs kernels prepared with a
complete sub-basin partition. The plugin has no sub-basin input, so the kernels of this design bind the watershed
as their one sub-basin (`_engine.design_sub_basins`); `prepare` applies the same rule to its
`transposition_design`, so its cache restores under the same binding. The other designs bind no sub-basin.

### 2.2 Event-sampler generators

| Attribute | Content |
|---|---|
| `event_sampler` | `depth_units` (the catalog's, matched to the parent's), `band_ends` (strictly increasing, ending at 1), optional `parent` (`RainfallParentDefinition.to_dict`: annual GEV or POT GPD), `proposal_probabilities` (IID band proposals), `minimum_pattern_depth` |
| `event_count` | the run's events (synthetic years for `annual-maxima`); exactly one of it and `synthetic_years` |
| `synthetic_years` | the run's synthetic years: the IID scopes (`iid-events`, `parent-events` under `iid-event`) lay their events over Poisson years Stochastics draws (`generate_sst_iid` / `generate_sst_parent_events` with `years`, streams `IndependentEvents:YearCounts` / `ParentEvents:YearCounts`; the recipe carries `year_id` and `counts.synthetic_years`), the annual scopes draw one row per year; not with a fixed-quota parent scope |
| `below_threshold` | `zero-event` or `scale`: required for `annual-maxima`; optional for `parent-events` (default `zero-event`) |
| `parent_strata` | `parent-events` only: `magnitude` (`MagnitudeStratification.to_dict`), `weight_scope`, `pattern_depth_exponent`, `proposal_probabilities` (IID parent-bin proposals, IID and annual scopes only) |

The sampler's pair depths are the whole-block basin-average depths without a parent and the peak depths at the
parent's critical duration with one. A plain sampler (no parent, one band, no proposal) is plain Monte Carlo SST
with unit likelihood ratios; band proposals and the parent strata are importance sampling with likelihood-ratio
weights, and the fixed-quota parent scopes are stratified quadrature.

## 3. Seeds

- `master-seed`: one job writes the whole run. The fixed-quota designs draw the driver's streams; the
  event-sampler generators draw their own streams (`INDEPENDENT_EVENT_STREAMS`, `ANNUAL_MAXIMA_STREAMS`,
  `PARENT_EVENT_STREAMS`) from `master_seed`, layout `engine-single-pass`.
- `seeds-json`: one job per CC event, layout `cc-per-event`. A fixed-quota event is one recipe row at the offset
  `event_number - first_event_number` (see `docs/stubs.md`). An event-sampler event is one storm occurrence (one
  synthetic year for annual maxima) whose uniforms come from the event seed; its offset lies in
  `[0, event_count)` and it reads no realization seed. With `synthetic_years` the event also carries its position
  (`cc_event`), which `assemble-frequency` fans in: an IID run needs `run_seed`, the seed of its Poisson years, and
  has exactly `stochastics.recipe.sst.poisson_year_counts(sampler, synthetic_years, run_seed=run_seed).sum()` CC
  events (the offset must lie below that total); an annual run's CC event is synthetic year `offset` of
  `synthetic_years`. The fixed-quota parent scopes need equal counts per bin
  and run with `master-seed` only; one CC event of the parent strata is a `ParametricTranspositionDesign` carrying
  `magnitude` under `fixed-quota`.

## 4. Refusals (exit 2, before any input is fetched unless noted)

| Request | Error |
|---|---|
| an event-sampler generator with `uncertainty_mode` other than `PointEstimate`, or `catalog_uncertainty` | `UnsupportedRequestError` (`docs/stubs.md`) |
| `transposition_design`, `events_per_stratum`, `knowledge_group_count`, `realizations_per_chunk`, `minimum_basin_depth` or `basin_hit_probability` with an event-sampler generator | `ConfigurationError` |
| `event_sampler`, `event_count`, `below_threshold` or `parent_strata` with `fixed-quota`, or any of them (or a `transposition_generator` other than the default) in a rainfall-frequency payload | `ConfigurationError` |
| `below_threshold` with `iid-events`; `parent_strata` outside `parent-events`; `annual-maxima` or `parent-events` without `event_sampler.parent` | `ConfigurationError` |
| `parent_strata.proposal_probabilities` with a fixed-quota scope; a fixed-quota parent scope with `seeds-json` or `synthetic_years`; not exactly one of `event_count` and `synthetic_years`; `run_seed` with an event-sampler generator other than an IID scope with `synthetic_years`, or its absence there under `seeds-json`; a CC event outside the run | `ConfigurationError` |
| a parent, stratification or sampler the engine refuses (for example a fixed-quota `event_count` that is not a multiple of the bin count), at generation | `ConfigurationError` |
| an `event_manifest` output with an event-sampler generator (the view lists the fixed-quota designs' events), at run start | `ConfigurationError` |

## 5. Downstream

The recipe is the `recipe` output (`stochastics.recipe` 1.0, `write_recipe`). The IID recipes are the only rows
`stochastics.recipe.sst.iid_poisson_log_weights` hands to Poisson years; fixed-quota and annual rows are refused
there by the engine. An IID recipe generated with `synthetic_years` carries its years; one of a fixed
`event_count` takes consumer counts (`assemble-frequency`'s `poisson_year_counts` override). The frequency curves
of routed responses are assembled by `assemble-frequency` over `stochastics.postprocess`.
