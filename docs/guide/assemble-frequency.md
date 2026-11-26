# Frequency curves: `assemble-frequency`

`assemble-frequency` is the fan-in of a run: one job after the event jobs that assembles the run's frequency
curves from its recipe and the responses a model routed from them, through
`stochastics.postprocess`. The [fan-in input contract](../design/assemble-frequency-input-contract.md) is
normative; the estimators are stated on the Stochastics technical reference page "Frequency estimators".

## What it computes

1. **Join.** Each recipe row is joined with its responses on the event index. Unrouted rows (skipped mass, sampled
   non-exceeding draws) keep their weight; a routed row without a response, or whose job failed, is a missing
   event.
2. **Measure.** `measure: auto` follows the recipe's weight scope: `fixed-quota-event` reads the stratified
   estimator (`stratified-annual`; the Poisson link for storm transposition, the identity for the frequency
   designs), `iid-event` reads Poisson synthetic years (`poisson-events`, ordinary or self-normalized importance
   sampling), the annual scopes read annual maxima (`annual-maximum`, plotting positions).
3. **Curves.** For each target, the AEP at each level and the level at each AEP, with Monte Carlo standard errors
   and the Kish effective sample sizes; for a `FullUncertainty` run every realization's curve and their summary.
4. **Optional Beta limits** (`uncertainty_method: beta-erl`) at an equivalent record length given as an input, or the
   **storm-count rate interval** of an SST run (`storm-rate`, `stochastics.postprocess.uncertainty.rate`) at a record
   length and storm-rate factor `rate_c` given as inputs; it is graded on AEP 0.95 to 0.05 only. The year-block
   bootstrap and the circular delete-d jackknife (`bootstrap`, `jackknife`) resample the catalog's complete years
   (the `catalog_years` input); the package labels them unqualified, so they run only with `experimental: true`.

## Inputs

The events input is always `recipe`, the whole recipe `sample-events` wrote; in a cloud-compute run it is the
planner's recipe, so every weight comes from the one decision. Exactly one responses input:

| Run | Responses |
|---|---|
| whole run | `responses` (`stochastics.responses` 1.0 Parquet), or `peaks` (hms-runner's peak table) |
| planned cloud-compute run | `event_responses` or `event_peaks` (key templates naming `{event_number}`, one per event job), or `peaks` (merged) |

A per-job input is fetched for every job number `first_event_number` to
`first_event_number + realization_count x events_per_realization - 1` (the product is the run's job count). A job
whose object is absent, or whose `job_statuses` entry is a failed status, leaves its rows' responses missing: the
rows keep the planner's weights and are read under `missing_event_policy`, whatever the design, weight rule or
mode. Optional: `slice_index` (the plan's `index.json`, which checks the recipe, the numbering and the job count
against the plan), `job_statuses`, and `poisson_year_counts` (the years of an `iid-event` recipe of a fixed event
count).

hms-runner peak tables are converted to `stochastics.responses`: the target of pathname `/A/B/C/D/E/F/` at
duration D is `B/C@D`. Give the table at the input's `default` path with `peak_duration_steps`, its duration,
or several durations as one path each keyed by its steps (`{"24": ..., "72": ...}`, for `peaks` or the key templates
of `event_peaks`), whose targets share one curves artifact; give
`peak_units`: each column's unit, keyed by its pathname or by its `B/C` part, for example
`{"S_LOC10/PRECIP-INC": "MM", "S_LOC09/PRECIP-INC": "IN"}`. hms-runner's peak table carries no units and one table
can mix them (on the Duwamish model one sub-basin's PRECIP-INC is in MM and the others in IN), so a single unit for
the table, a column without a unit, or two names of one column that disagree is refused (exit 2); each target records
its own unit. A recipe row `e` is peak row `e + event_number_offset` (default 1, the `storms.csv` numbering; with
`slice_index`, its `first_job_number`).

| Attribute | Meaning | Default |
|---|---|---|
| `measure`, `normalization` | the measure; `ordinary` or `self-normalized` (Poisson events and annual maxima only) | `auto`, `ordinary` |
| `plotting_positions`, `inversion` | annual maxima: Weibull, Hazen or Gringorten; interpolated or order-statistic read | Weibull, interpolated |
| `missing_event_policy` | `renormalize_within_bin` or `treat_as_non_exceeding` | `renormalize_within_bin` |
| `targets`, `levels`, `aeps`, `level_nodes`, `aep_nodes`, `log_levels` | targets and grids | every target; 100 and 100 nodes |
| `uncertainty_method`, `erl_years`, `erl_provenance`, `beta_level` | Beta limits; `erl_years` is an input, never estimated (without it a placeholder of 45 years is used and recorded as such) | `none` |
| `rate_c`, `rate_c_provenance` | `storm-rate`: the storm-rate factor c (1 on a parametric curve), required, and its provenance; the interval's level is `beta_level` | none, `input` |
| `experimental`, `bootstrap_seed`, `bootstrap_replicates`, `jackknife_d` | `bootstrap` and `jackknife`: required `true`; the bootstrap's seed (required) and replicates; the jackknife's deleted years (3, 5 or 7); their level is `beta_level` | `false`, none, 1000, 5 |
| `peak_units` | peak tables (required): each column's unit, keyed by its DSS pathname or its `B/C` part | none |
| `comparison_reference_relative_error_limit`, `comparison_z_limit` | with `reference_curves`: the reference's largest relative standard error at a compared node; the `\|z\|` bound of the summary's share | 0.5, 3 |
| `realization_curves`, `band_percentiles` | `FullUncertainty` runs: write the realization curves; the bands' percentiles as fractions, for example `[0.05, 0.95]` | `false`, none |
| `distribution_percentiles` | `rainfall-single-quantile` recipes: the response distribution's percentiles, in percent | 5, 25, 50, 75, 95 |
| `events_table` | also write the joined event table | `false` |
| `output_prefix` | file stem | `frequency` |

## Worked payload

`payloads/assemble-frequency.payload.json` (abridged): a whole-run recipe with its responses.

```json
{
  "inputs": [
    {"name": "recipe", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/point-estimate"}, "store_name": "FFRD"},
    {"name": "responses", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/responses/point-estimate.responses.parquet"}, "store_name": "FFRD"}
  ],
  "outputs": [
    {"name": "frequency_curves", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/frequency-curves"}, "store_name": "FFRD"}
  ],
  "actions": [{"name": "assemble-frequency", "type": "assemble-frequency",
               "attributes": {"level_nodes": "20", "aep_nodes": "12"}}]
}
```

For a planned run routed by hms-runner, declare the planner's `recipe`, its `slice_index` and `event_peaks` (for
example `summary-data/hydrology/72h_peaks_{event_number}.csv`) with `first_event_number`, `realization_count`,
`events_per_realization`, `peak_duration_steps` and `peak_units`. `manifests/compute/assemble-frequency.json` is
the worked compute manifest: the fan-in of the shg-storms plan (`sample-events-plan.json`) once its event jobs ran.

## Outputs

`frequency_curves` (directory), stem `output_prefix`:

- `<stem>.curves.parquet` and `.csv`: every target in the frequency-curve results contract 1.5, with the event and
  tail effective sample sizes and the estimator identity;
- `<stem>.target-<i>.beta-erl.curves.parquet` and `.csv` (with `beta-erl`): target `i` with its Beta limits;
- `<stem>.target-<i>.bootstrap.curves.parquet` or `.jackknife.curves.parquet` and their `.csv` (experimental): target
  `i` with its resampling limits, the diagnostics' `bootstrap` or `jackknife` block recording the settings;
- `<stem>.target-<i>.storm-rate.curves.parquet` and `.csv` (with `storm-rate`): target `i` with its rate interval, the
  diagnostics' `storm_rate` block recording the inputs and the qualification;
- `<stem>.realizations.parquet` and `.csv` (a `FullUncertainty` run with `realization_curves: true`; contract
  `stochastics.postprocess.realization-curves` 1.0, Stochastics contracts Section 54): every realization's curve and
  the bands of `band_percentiles` (`stochastics.postprocess.traces.write_realization_curves`). The paired
  PointEstimate run's computed curve is not written into it: the writer takes that run's assembly, not its curves
  file, so plot the PointEstimate run's own `<stem>.curves.parquet` beside it;
- `<stem>.events.parquet` and `.csv` (with `events_table: true`; contract `stochastics-plugin.assemble-frequency.events`
  1.0): the joined event table the curves read, one row per event and target, target by target in the table's row
  order: `event_index`, `realization_id`, `stratum_id`, `year_id`, `weight`, `channel`
  (`stochastics.postprocess.survival`: 0 routed, 1 missing, 2 and 3 skipped by mass
  or by draw, 4 none), `target`, `value`;
- `<stem>.comparison.parquet` and `.csv` (with `reference_curves`): this run compared with the reference run, node
  by node (see below);
- `<stem>.diagnostics.json`: the measure, mode, design and weight scope, the Kish effective sample size of every
  realization's weights, the smallest tail effective sample size per target, the layout, the missing events and
  the absent and failed jobs, the Beta inputs with their provenance, and the comparison's summary.

## Single-quantile runs: the response distribution

A `rainfall-single-quantile` recipe (R events at one AEP) has no frequency curve. Its run is summarized instead:
`stochastics.postprocess.distribution.summarize_single_quantile` reads every event at its recipe weight and writes
`<stem>.distribution.json`, the depth q* (`magnitude`) first and then each response target, each a
`stochastics.results.response-distribution` 1.0 record (moments, the percentiles of `distribution_percentiles`,
default 5, 25, 50, 75 and 95, and the Rice-rule histogram), with `<stem>.diagnostics.json`. Its responses come from
the model that routed it (`responses` or `event_responses`), as for a rainfall-frequency recipe. The curve products
and settings (Beta, storm-rate and resampling limits, realization curves, bands, the events table, the comparison,
`targets`, `levels`, `aeps`) are refused, exit 2; `distribution_percentiles` on a recipe with a curve is refused too.

## Comparing an importance run with its naive run

An importance-sampling run is checked against a naive Monte Carlo run of the same law: give the naive run's
`<stem>.curves.parquet` as the `reference_curves` input of the importance run's fan-in. The action calls
`stochastics.postprocess.compare.compare_curves` and writes `<stem>.comparison.parquet` and its CSV twin (contract
`stochastics.postprocess.curve-comparison` 1.0, Stochastics contracts Section 53).
- **Rows:** every row holds both runs' values and Monte Carlo standard errors, the difference, its standard error
  and `z`, on the AEP axis (the AEP at each of the reference's levels) and the level axis.
- **Supported nodes:** a node is compared only where the naive run supports it, its relative standard error being at
  most `comparison_reference_relative_error_limit` (default 0.5).
- **Summary:** the diagnostics' `comparison` block gives, per target, the supported nodes and AEP range, the largest
  `|z|`, the root-mean-square `z` and the share within `comparison_z_limit` (default 3).
- **A report, not a verdict:** the comparison never fails a run. Neighbouring nodes share events, so their `z`
  values are correlated.

## Inputs this plugin reads but does not produce

The plugin has no producer actions for the inputs of the frequency families, for this release. They are package
functions and `stochastics` commands; the plugin reads the files they write:
- frequency curves: `stochastics frequency atlas14|dst|regional|supplied`;
- record analyses: flood seasonality and starting-pool duration (`stochastics.records`);
- storm patterns: standard design storms and historic storms (`stochastics.frequency.standard_storm`,
  `stochastics.transposition.select_historic_storms`).
Run them before `sample-events` and stage their files as its inputs.

Read the diagnostics before the curves: a small tail effective sample size means the rare end of the curve rests
on a few weighted events, whatever its standard error says.

## Refusals

- `normalization` with `stratified-annual`; `plotting_positions` or `inversion` with another measure; Beta
  attributes without `beta-erl`; `erl_years` without `erl_provenance` or the reverse; a per-job input without
  `realization_count` and `events_per_realization`: exit 2, before any input is fetched.
- No `recipe`, or not exactly one responses input; `job_statuses` without a per-job responses input; a
  `slice_index` whose first job number or job count differs from the payload's; a `recipe` that is a routing view
  (sample-events' `routed_recipe`: an importance recipe's events under uniform weights, design `sst-uniform`, or a
  cell-laid parametric recipe's events one a year; give the `recipe` output, which the routed responses join by
  `event_index`): exit 2.
- `beta-erl` or `storm-rate` on a `FullUncertainty` run (the limits read a single pass); `storm-rate` without
  `erl_years` or `rate_c`, or `rate_c` without `storm-rate`; `bootstrap` or `jackknife` without `experimental: true`,
  without `catalog_years`, or the bootstrap without `bootstrap_seed`; `experimental` with another method;
  `erl_years` with `bootstrap` or `jackknife`; `catalog_years` with another method; `band_percentiles` without
  `realization_curves`; a measure or Beta read Stochastics
  refuses; `poisson_year_counts` beside a recipe that carries its years; `reference_curves` with a `FullUncertainty`
  run, comparison settings without `reference_curves`, or a comparison Stochastics refuses (no target in common,
  different unit systems, a `FullUncertainty` reference, a reference without results columns); peak tables whose `peak_units` is a single unit, misses a column or names none:
  exit 2.
- An `iid-event` recipe of a fixed event count without `poisson_year_counts`, or counts that do not sum to its
  events; an unreadable recipe, responses document, peak table, slice index or `reference_curves`; a slice index of
  another recipe; a peak row naming no event of the run; no job left responses: exit 3.

## What the curves are

A curve is the frequency the model and the sampling design imply, with its simulation error. The standard errors
are Monte Carlo error at fixed model parameters; knowledge uncertainty enters only through `FullUncertainty`
realizations and the optional Beta limits. The methods are verified by parity with the Hydrologics reference
implementation and by known-truth Monte Carlo tests; their scientific validation on real basins is unqualified.
