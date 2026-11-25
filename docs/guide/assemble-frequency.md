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
4. **Optional Beta limits** (`uncertainty_method: beta-erl`) at an equivalent record length given as an input.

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
duration D is `B/C@D`; set `peak_duration_steps` to the table's duration (one duration per job), and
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
`events_per_realization` and `peak_duration_steps`.

## Outputs

`frequency_curves` (directory), stem `output_prefix`:

- `<stem>.curves.parquet` and `.csv`: every target in the frequency-curve results contract 1.5, with the event and
  tail effective sample sizes and the estimator identity;
- `<stem>.target-<i>.beta-erl.curves.parquet` and `.csv` (with `beta-erl`): target `i` with its Beta limits;
- `<stem>.diagnostics.json`: the measure, mode, design and weight scope, the Kish effective sample size of every
  realization's weights, the smallest tail effective sample size per target, the layout, the missing events and
  the absent and failed jobs, and the Beta inputs with their provenance.

Read the diagnostics before the curves: a small tail effective sample size means the rare end of the curve rests
on a few weighted events, whatever its standard error says.

## Refusals

- `normalization` with `stratified-annual`; `plotting_positions` or `inversion` with another measure; Beta
  attributes without `beta-erl`; `erl_years` without `erl_provenance` or the reverse; a per-job input without
  `realization_count` and `events_per_realization`: exit 2, before any input is fetched.
- No `recipe`, or not exactly one responses input; `job_statuses` without a per-job responses input; a
  `slice_index` whose first job number or job count differs from the payload's: exit 2.
- `beta-erl` on a `FullUncertainty` run (the limits read a single pass); a measure or Beta read Stochastics
  refuses; `poisson_year_counts` beside a recipe that carries its years:
  exit 2.
- An `iid-event` recipe of a fixed event count without `poisson_year_counts`, or counts that do not sum to its
  events; an unreadable recipe, responses document, peak table or slice index; a slice index of another recipe; a peak row
  naming no event of the run; no job left responses: exit 3.

## What the curves are

A curve is the frequency the model and the sampling design imply, with its simulation error. The standard errors
are Monte Carlo error at fixed model parameters; knowledge uncertainty enters only through `FullUncertainty`
realizations and the optional Beta limits. The methods are verified by parity with the Hydrologics reference
implementation and by known-truth Monte Carlo tests; their scientific validation on real basins is unqualified.
