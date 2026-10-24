# Fan-in input contract of `assemble-frequency`

`assemble-frequency` is the fan-in of a run: one job after the event jobs that assembles the frequency curves of
the run from its recipe (or its CC events' recipes) and the responses a model routed from them. It is a thin
layer over `stochastics.postprocess`; the plugin reads the inputs and routes them
(`src/stochastics_plugin/actions/assemble_frequency.py`, `src/stochastics_plugin/actions/_peaks.py`).

## 1. Layouts and inputs

Exactly one events input and one responses input:

| Layout | Events | Responses |
|---|---|---|
| whole run | `recipe`: the recipe directory `sample-events` wrote with `master-seed` | `responses` (`stochastics.responses` 1.0 Parquet), or `peaks` (hms-runner's peak table merged over the run) |
| `cc-per-event` run | `event_recipes`: a key template naming `{event_number}`, for example `recipes/<run>/events/{event_number}` | `event_responses` (a template, one `stochastics.responses` 1.0 file per event), `event_peaks` (a template, for example `summary-data/hydrology/72h_peaks_{event_number}.csv`), or `peaks` (merged) |

A per-event input is fetched for every event number `first_event_number` to
`first_event_number + realization_count x events_per_realization - 1` (`first_event_number` defaults to 0;
`realization_count` and `events_per_realization` are required). An event whose object does not exist is left
out, and the input's run identity is the SHA-256 of every event's digest, so a rerun over the same objects is
skipped and a changed or added event recomputes.

Optional inputs:

| Data source | Content |
|---|---|
| `job_statuses` | a JSON object of CC event number to job status; `FAILED`, `FAILURE`, `ERROR`, `CANCELLED` or `TIMEOUT` makes the event missing whatever responses it left |
| `poisson_year_counts` | the explicit override for a whole-run `iid-event` recipe of a fixed event count (`sample-events` with `event_count`), which carries no Poisson years: a JSON array of the event count of every synthetic year, empty years included, its events filling them in recipe row order as `stochastics.sampling.annual.accumulate_years` lays them. A recipe generated with `synthetic_years` carries the years Stochastics drew (`year_id`, `counts.synthetic_years`) and is read without this input, which is then refused; so are the CC events of a run, which carry their own years |

## 2. hms-runner peak tables

hms-runner writes one CSV per exported duration D, in model time steps: the header
`eventNumber,<DSS pathname>,...` and one row `<event number>,<value>,...,` per computed event, the value being the
largest D-step moving mean of the pathname's series. A job reads the table of one duration, named by
`peak_duration_steps` (required with `peaks` or `event_peaks`); each duration is its own job, so the curves of one
artifact share one harvest. The tables become `stochastics.responses` 1.0:

- the target of pathname `/A/B/C/D/E/F/` at duration D is `B/C@D` (element `B`, output type `C@D`);
- a whole-run recipe row `e` is event number `e + event_number_offset` (default 1, the numbering of
  `export-event`'s `storms.csv`); a CC event's row is its event number;
- a row the recipe does not route is not routed; a routed row without a peak row, or with a non-finite value,
  failed (a missing event); a peak row naming no event of the run is refused (exit 3);
- the metadata records `peak_units`, `model_identity` and the harvest `max-<D>-step-mean`.

## 3. Measure and grids

| Attribute | Content |
|---|---|
| `measure` | `auto` (default: `fixed-quota-event` gives `stratified-annual`, `iid-event` gives `poisson-events`, the annual scopes give `annual-maximum`), or one of them explicitly |
| `normalization` | `ordinary` (default) or `self-normalized`: the importance-sampling estimator that is the curve's value under `poisson-events` and `annual-maximum`; the stratified measure takes none |
| `plotting_positions`, `inversion` | `annual-maximum`: Weibull, Hazen or Gringorten positions (weighted positions under importance sampling, `stochastics.postprocess.measures.weighted_plotting_positions`) and the plotting-position or order-statistic read |
| `missing_event_policy`, `log_levels` | as `stochastics.postprocess.assemble.assemble` and the measures take them |
| `targets`, `levels`, `aeps`, `level_nodes`, `aep_nodes` | the targets and the grids of `assemble` |

A whole run is `EventTable.from_recipe` then `assemble`; a `cc-per-event` run is `gather_cc_events`
(`stochastics_plugin.cc_runs`) and `stochastics.postprocess.cc_events.event_table_from_cc_events` then
`assemble_cc_events`, which records the missing and absent events in the curves' provenance. Absent events are
rebuilt only where the engine can (`weight-is-final` rows assembled self-normalized); otherwise the action exits 3
listing them. The event-sampler generators' CC events (`sample-events` with `synthetic_years`) carry their
position and synthetic year: the run of an IID scope has the Poisson total of its years as its
`events_per_realization`, an annual run its years, and the fan-in reads them under `poisson-events` and
`annual-maximum`; an absent event of these runs always exits 3 (its weight and year are its own draws).

## 4. Beta limits at an equivalent record length

`uncertainty_method: beta-erl` adds `stochastics.postprocess.uncertainty.beta.beta_limits_at_erl` on the single
best-estimate curve of every target, read on the curve's AEP grid, one artifact per target. The equivalent record
length is an input, never estimated: `erl_years` with its `erl_provenance` (both or neither). Without them the
placeholder 45 years with provenance `placeholder-2026-12` is used, logged and recorded in the artifact's metadata
(`erl_years_input`, `erl_provenance`) and in the diagnostics (`placeholder: true`). `beta_level` (0.9),
`beta_hit_fraction` (1), `beta_saturation` (50) and `beta_rate` (default the curve's rate; required for
`poisson-events`, `annual-maximum` and identity-link stratified curves) are passed through. A `FullUncertainty` run
is refused: the limits read a single pass and are never stacked on an ensemble.

## 5. Outputs

The directory output `frequency_curves` holds, with stem `output_prefix` (default `frequency`):

- `<stem>.curves.parquet` and `.csv`: every target in the results contract 1.3 (`curves_table`, `metadata_for`,
  `write_frequency_curves`), with the event and tail effective sample sizes and the estimator identity;
- `<stem>.target-<i>.beta-erl.curves.parquet` and `.csv` (beta-erl): target `i` with its Beta limits;
- `<stem>.diagnostics.json` (`stochastics-plugin.assemble-frequency.diagnostics` 1.0): the measure, mode, design and
  weight scope, the Kish effective sample size of every realization's event weights (log weights for IID events,
  `kish_effective_sample_size`), the smallest tail effective sample size per target, the layout with its missing,
  absent and failed events, and the Beta inputs with their provenance and statuses.

## 6. Refusals

| Request | Exit |
|---|---|
| `normalization` with `stratified-annual`; `plotting_positions` or `inversion` with another measure; Beta attributes without `beta-erl`; `erl_years` without `erl_provenance` or the reverse; a per-event input without `realization_count` and `events_per_realization` | 2, before any input is fetched |
| not exactly one events input, or a responses input of the other layout | 2 |
| `beta-erl` on a `FullUncertainty` run; a measure or a Beta read the engine refuses | 2 |
| CC events without a position in their run (event-sampler recipes generated with `event_count` instead of `synthetic_years`); `poisson_year_counts` beside a recipe that carries its years, or in a cloud-compute run | 2 |
| an `iid-event` recipe of a fixed event count without `poisson_year_counts`, or counts that do not sum to its events; an unreadable or malformed recipe, responses document or peak table; absent CC events the engine cannot rebuild | 3 |
