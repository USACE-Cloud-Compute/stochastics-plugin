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

The model grid is `GridDeclaration(time_step_hours, window_steps, critical_duration_hours,
antecedent_offset_steps, unit_system)`; all three of the first attributes are required. The grid is the
engine's period-ending frame: index 0 is the start instant and carries no interval, so a window of `window_steps`
holds `window_steps - 1` intervals. The critical duration must be at most `window_steps - 1` steps, and the
antecedent offset plus the longest storm's steps at most `window_steps - 1` (a refusal, exit 2); the schema's
minimum `window_steps` is 2.

## 2. Generators

| `transposition_generator` | Stochastics generator | Recipe design | Weight scope | Modes |
|---|---|---|---|---|
| `fixed-quota` (default) | `recipe.sst.generate_sst_fixed_quota` over `TranspositionSamplingDesign.from_dict(transposition_design)` | `sst-uniform`, `sst-enumerated-depth`, `sst-parametric` | `fixed-quota-event` | PointEstimate, FullUncertainty (catalog year-block bootstrap optional), Predictive (whole run) |
| `iid-events` | `recipe.sst.generate_sst_iid` over `sampling.events.create_event_sampler` | `sst-iid` | `iid-event` | PointEstimate |
| `annual-maxima` | `recipe.sst.generate_sst_annual_maxima` over the same sampler (a parent is required) | `sst-annual-maxima` | `annual-maximum` | PointEstimate |
| `parent-events` | `recipe.sst.generate_sst_parent_events` over `sampling.parent_strata.create_parent_sampler` | `sst-parametric` | `parent_strata.weight_scope` | PointEstimate |
| `parametric` | `recipe.study.resolve_parent` of `parametric.parent`, then `recipe.sst.generate_sst_fixed_quota(..., weight_scope="fixed-quota-annual")` (`scope: annual`) or `recipe.sst.generate_sst_poisson_years` (`scope: poisson`) over its `ParametricTranspositionDesign` | `sst-parametric` | `fixed-quota-annual` or `iid-event` | PointEstimate |

### 2.1 Fixed-quota designs

`transposition_design` is the design dictionary and `events_per_stratum` the quota of every stratum:

| `type` | Keys | What it is |
|---|---|---|
| `UniformTranspositionDesign` | `strata_count` | exposure-weighted storms and uniform placements in depth-rank strata; `strata_count: 1` is plain SST |
| `EnumeratedDepthDesign` | `strata_count`, `shallow_tail_mass`, `deep_tail_mass` | every storm-placement pair enumerated and cut into depth bands at log-spaced tail masses |
| `ParametricTranspositionDesign` | `parent`, `depth_units`, `band_ends`, `scaling_mode`, `magnitude`, `pattern_depth_exponent`, `minimum_pattern_depth`, `pattern_pairing` (`knn` or `rank-band`; a dictionary without it is `rank-band`), `pattern_neighbours` | the parametric design with band strata, or parent strata when `magnitude` is given |

The parametric design scales each transposed storm into sub-basin hyetographs, which needs kernels prepared with a
complete sub-basin partition. The plugin has no sub-basin input, so the kernels of this design bind the watershed
as their one sub-basin (`_engine.design_sub_basins`); `prepare` applies the same rule to its
`transposition_design`, so its cache restores under the same binding. The other designs bind no sub-basin.

### 2.2 Event-sampler generators

| Attribute | Content |
|---|---|
| `event_sampler` | `depth_units` (the catalog's, matched to the parent's), `band_ends` (strictly increasing, ending at 1), optional `parent` (`RainfallParentDefinition.to_dict`: annual GEV or POT GPD), `proposal_probabilities` (IID band proposals), `minimum_pattern_depth`, `pattern_pairing` (`knn`, the default with a parent, or `rank-band`), `pattern_neighbours` (default 50) |
| `event_count` | the run's events (synthetic years for `annual-maxima`); exactly one of it and `synthetic_years` |
| `synthetic_years` | the run's synthetic years: the IID scopes (`iid-events`, `parent-events` under `iid-event`) lay their events over Poisson years Stochastics draws (`generate_sst_iid` / `generate_sst_parent_events` with `years`, streams `IndependentEvents:YearCounts` / `ParentEvents:YearCounts`; the recipe carries `year_id` and `counts.synthetic_years`), the annual scopes draw one row per year; not with a fixed-quota parent scope |
| `below_threshold` | `zero-event` or `scale`: required for `annual-maxima`; optional for `parent-events` (default `zero-event`) |
| `parent_strata` | `parent-events` only: `magnitude` (`MagnitudeStratification.to_dict`), `weight_scope`, `pattern_depth_exponent`, `proposal_probabilities` (IID parent-bin proposals, IID and annual scopes only) |

The sampler's pair depths are the whole-block basin-average depths without a parent and the peak depths at the
parent's critical duration with one. A plain sampler (no parent, one band, no proposal) is plain Monte Carlo SST
with unit likelihood ratios; band proposals and the parent strata are importance sampling with likelihood-ratio
weights, and the fixed-quota parent scopes are stratified quadrature.

### 2.3 The parametric generator

| Attribute | Content |
|---|---|
| `parametric.parent` | the study options' `parent` block (`ParentSettings`): `kind` `user` (`user`: `annual` family and parameters, or `pot-gpd` threshold, scale, shape and rate), `catalog-pooled-gpd` (`threshold` or `score-test` with `threshold_candidates`, `season`, `change_points`) or `regional` (`regional_family`, `regional_simulation`, and beside the block `regional_ratios`, `basin_index`, `homogeneity_simulations`, `homogeneity_seed`, and the required opt-in `experimental: true`, since GROW is experimental); `below_threshold` |
| `parametric.scope` | `annual` with `magnitude` and `events_per_stratum`, or `poisson` with `synthetic_years` (`magnitude` optional) |
| `parametric.depth_units`, `band_ends`, `scaling_mode`, `pattern_depth_exponent`, `minimum_pattern_depth`, `pattern_pairing`, `pattern_neighbours` | the design (`minimum_pattern_depth` defaults to the pooled parent's threshold, else 0; `pattern_pairing` defaults to `knn`, the storms nearest each magnitude on the critical-duration severity axis, at least `pattern_neighbours` of them, default 50; `rank-band` keeps the alignment bands) |
| `parametric.rainfall_curves_aeps` | the AEP grid of the `rainfall_curves` output |
| input `site_maxima` | regional parents: the sites' annual maxima (CSV, a header row of years, one row per site, empty for a year without a positive maximum); the region's ratios come from them (`stochastics.domain.grow.homogeneity`) and `auto` chooses the family by Z on them |
| outputs `rainfall_curves`, `parent_record` | `parametric_rainfall_curves` on the basin and the watershed (`stochastics-plugin.parametric-rainfall-curves` 1.0), and the parent's record |

A peaks-over-threshold parent binds the catalog re-rated to its exceedance rate (`BasinParentFit.rated_catalog`, or
`StormCatalog.with_arrival_rate` for a stated `pot-gpd`) with kernels prepared on it, and passes the catalog's own
storm rate as `storm_rate`. A regional parent without `basin_index` reads the index from the exact SST curve of the
binding's kernels (`prepare_exact_rainfall_curve`). The streams are the generators' own at `master_seed`.

## 3. Seeds and cloud compute

- `master-seed` (the only seed source): one job writes the whole run. The fixed-quota designs draw the driver's
  streams; the event-sampler generators draw their own streams (`INDEPENDENT_EVENT_STREAMS`, `ANNUAL_MAXIMA_STREAMS`,
  `PARENT_EVENT_STREAMS`) from `master_seed`, layout `stochastics-single-pass-v1`.
- A cloud-compute run decides once: the same job, with the `recipe_slices` output, cuts the recipe into slices
  (`stochastics.recipe.slices.write_slices`), and each CC event's `export-event` reads its job's rows from them.
  Every generator and design is planned the same way: a fixed-quota event job reads one recipe row, an IID job one
  storm occurrence with its synthetic year, an annual-maxima job one synthetic year, each with the planner's
  weights. The retired `seeds-json` source is refused by the schema.

## 4. Refusals (exit 2, before any input is fetched unless noted)

| Request | Error |
|---|---|
| an event-sampler generator with `uncertainty_mode` other than `PointEstimate`, or `catalog_uncertainty` | `UnsupportedRequestError` (`docs/stubs.md`) |
| `transposition_design`, `events_per_stratum`, `knowledge_group_count`, `realizations_per_chunk`, `minimum_basin_depth` or `basin_hit_probability` with an event-sampler generator | `ConfigurationError` |
| `event_sampler`, `event_count`, `below_threshold` or `parent_strata` with `fixed-quota`, or any of them (or a `transposition_generator` other than the default) in a rainfall-frequency payload | `ConfigurationError` |
| `below_threshold` with `iid-events`; `parent_strata` outside `parent-events`; `annual-maxima` or `parent-events` without `event_sampler.parent` | `ConfigurationError` |
| `parent_strata.proposal_probabilities` with a fixed-quota scope; a fixed-quota parent scope with `synthetic_years`; not exactly one of `event_count` and `synthetic_years` | `ConfigurationError` |
| a parent, stratification or sampler the engine refuses (for example a fixed-quota `event_count` that is not a multiple of the bin count), at generation | `ConfigurationError` |
| an `event_manifest` output with an event-sampler generator (the view lists the fixed-quota designs' events), at run start | `ConfigurationError` |
| `parametric` outside its generator; with it, `uncertainty_mode` other than PointEstimate, `catalog_uncertainty`, an attribute of the other generators, the other scope's count, a regional key under another kind, a regional parent without `experimental: true`, or a parent `SstOptions` refuses | `ConfigurationError` |
| a regional parent with both or neither of `regional_ratios` and `site_maxima`, or `auto` without `site_maxima`; a malformed `site_maxima`; a parent, fit, design or generation the engine refuses; the event-manifest view (at run start) | `ConfigurationError` |

## 5. Downstream

The recipe is the `recipe` output (`stochastics.recipe` 1.0, `write_recipe`). The IID recipes are the only rows
`stochastics.recipe.sst.iid_poisson_log_weights` hands to Poisson years; fixed-quota and annual rows are refused
there by the engine. An IID recipe generated with `synthetic_years` carries its years; one of a fixed
`event_count` takes consumer counts (`assemble-frequency`'s `poisson_year_counts` override). The frequency curves
of routed responses are assembled by `assemble-frequency` over `stochastics.postprocess`.
