# Fan-in input contract of `assemble-frequency`

`assemble-frequency` is the fan-in of a run: one job after the event jobs that assembles the frequency curves of
the run from its recipe and the responses a model routed from them. It is a thin
layer over `stochastics.postprocess`; the plugin reads the inputs and routes them
(`src/stochastics_plugin/actions/assemble_frequency.py`, `src/stochastics_plugin/actions/_peaks.py`).

## 1. Layouts and inputs

The events input is always `recipe`, the recipe directory `sample-events` wrote: the whole recipe of a run, which
in a cloud-compute run is the planner's recipe (the run decides once and fans out, so every weight is read from it).
Exactly one responses input:

| Run | Responses |
|---|---|
| whole run | `responses` (`stochastics.responses` 1.0 Parquet), or `peaks` (hms-runner's peak table merged over the run) |
| planned cloud-compute run | `event_responses` (a key template naming `{event_number}`, one `stochastics.responses` 1.0 file per event job), `event_peaks` (a template, for example `summary-data/hydrology/72h_peaks_{event_number}.csv`), or `peaks` (merged) |

A per-job input is fetched for every job number `first_event_number` to
`first_event_number + realization_count x events_per_realization - 1` (`first_event_number` defaults to 1, as in `sample-events` and `export-event`;
`realization_count` and `events_per_realization` are required, and their product is the run's job count). A job
whose object does not exist, or whose `job_statuses` entry is a failed status, leaves its rows' responses missing:
they keep the planner's weights and are read under `missing_event_policy`, for every design, weight rule and mode,
so nothing is rebuilt or re-run. The input's run identity is the SHA-256 of every job's digest, so a rerun over the
same objects is skipped and a changed or added job recomputes.

Optional inputs:

| Data source | Content |
|---|---|
| `slice_index` | the plan's `index.json` (`stochastics.recipe.slice-index` 1.0): checks that the slices cut this recipe, that `first_event_number` (and `event_number_offset`) is its `first_job_number` and that the job count is its `jobs` |
| `job_statuses` | a JSON object of CC event number to job status; `FAILED`, `FAILURE`, `ERROR`, `CANCELLED` or `TIMEOUT` makes the job's rows missing whatever responses it left; given only with a per-job responses input |
| `poisson_year_counts` | the explicit override for a whole-run `iid-event` recipe of a fixed event count (`sample-events` with `event_count`), which carries no Poisson years: a JSON array of the event count of every synthetic year, empty years included, its events filling them in recipe row order as `stochastics.sampling.annual.accumulate_years` lays them. A recipe generated with `synthetic_years` carries the years Stochastics drew (`year_id`, `counts.synthetic_years`) and is read without this input, which is then refused |

## 2. hms-runner peak tables

hms-runner writes one CSV per exported duration D, in model time steps: the header
`eventNumber,<DSS pathname>,...` and one row `<event number>,<value>,...,` per computed event, the value being the
largest D-step moving mean of the pathname's series. A job reads the table of one duration at the input's
`default` path, named by `peak_duration_steps`, or the tables of several durations, one path per duration keyed
by its steps (`{"24": ..., "72": ...}`; then `peak_duration_steps` is refused, as is a mix of the two). Every
duration's targets go into the one curves artifact, each target with its own harvest (`max-<D>-step-mean`). The
tables become `stochastics.responses` 1.0:

- the target of pathname `/A/B/C/D/E/F/` at duration D is `B/C@D` (element `B`, output type `C@D`);
- a whole-run recipe row `e` is event number `e + event_number_offset` (default 1, the numbering of
  `export-event`'s `storms.csv`); in a planned run the offset is the slice index's `first_job_number`, so a peak row's event number is its job's number when every job holds one row;
- a row the recipe does not route is not routed; a routed row without a peak row, or with a non-finite value,
  failed (a missing event); a peak row naming no event of the run is refused (exit 3);
- each column's unit is declared in `peak_units` (by pathname or by `B/C` part), never assumed for the table, which
  carries none and can mix them; a column without a unit, or a single unit for the table, is refused (exit 2);
- the metadata records each target's unit, `model_identity` and the harvest `max-<D>-step-mean`.

## 3. Measure and grids

| Attribute | Content |
|---|---|
| `measure` | `auto` (default: `fixed-quota-event` gives `stratified-annual`, `iid-event` gives `poisson-events`, the annual scopes give `annual-maximum`), or one of them explicitly |
| `normalization` | `ordinary` (default) or `self-normalized`: the importance-sampling estimator that is the curve's value under `poisson-events` and `annual-maximum`; the stratified measure takes none |
| `plotting_positions`, `inversion` | `annual-maximum`: Weibull, Hazen or Gringorten positions (weighted positions under importance sampling, `stochastics.postprocess.measures.weighted_plotting_positions`) and the plotting-position or order-statistic read |
| `missing_event_policy`, `log_levels` | as `stochastics.postprocess.assemble.assemble` and the measures take them |
| `targets`, `levels`, `aeps`, `level_nodes`, `aep_nodes` | the targets and the grids of `assemble` |

Every run is `EventTable.from_recipe` over the recipe then `assemble`; a planned run first gathers its jobs'
responses into the run's responses. The diagnostics record the layout (`whole-run` or `planned`), the job count,
the absent and failed job numbers, the missing events and, with `slice_index`, the plan's job layout.

## 4. Beta limits at an equivalent record length

`uncertainty_method: beta-erl` adds `stochastics.postprocess.uncertainty.beta.beta_limits_at_erl` on the single
best-estimate curve of every target, read on the curve's AEP grid, one artifact per target. The equivalent record
length is an input, never estimated: `erl_years` with its `erl_provenance` (both or neither). Without them the
placeholder 45 years with provenance `placeholder-2026-12` is used, logged and recorded in the artifact's metadata
(`erl_years_input`, `erl_provenance`) and in the diagnostics (`placeholder: true`). `beta_level` (0.9) is passed
through. The limits are one annual-scale Beta, read through each measure's own annual read (Stochastics'
`beta_method` `annual-order-statistic-beta`, recorded in the diagnostics), so there is no rate, hit fraction or
saturation to give: a payload that sets `beta_rate`, `beta_hit_fraction` or `beta_saturation` is refused (exit 2).
A `FullUncertainty` run is refused: the limits read a single pass and are never stacked on an ensemble.

## 5. Outputs

The directory output `frequency_curves` holds, with stem `output_prefix` (default `frequency`):

- `<stem>.curves.parquet` and `.csv`: every target in the results contract 1.5 (`curves_table`, `metadata_for`,
  `write_frequency_curves`), with the event and tail effective sample sizes and the estimator identity;
- `<stem>.target-<i>.beta-erl.curves.parquet` and `.csv` (beta-erl): target `i` with its Beta limits;
- `<stem>.diagnostics.json` (`stochastics-plugin.assemble-frequency.diagnostics` 2.0): the measure, mode, design and
  weight scope, the Kish effective sample size of every realization's event weights (log weights for IID events,
  `kish_effective_sample_size`), the smallest tail effective sample size per target, the layout with its missing
  events and its absent and failed jobs, and the Beta inputs with their provenance and statuses.

## 6. Refusals

| Request | Exit |
|---|---|
| `normalization` with `stratified-annual`; `plotting_positions` or `inversion` with another measure; Beta attributes without `beta-erl`; `erl_years` without `erl_provenance` or the reverse; a per-job input without `realization_count` and `events_per_realization` | 2, before any input is fetched |
| no `recipe`, or not exactly one responses input; `job_statuses` without a per-job responses input; a `slice_index` whose `first_job_number` or job count differs from the payload's | 2 |
| `beta-erl` on a `FullUncertainty` run; a measure or a Beta read the engine refuses | 2 |
| `poisson_year_counts` beside a recipe that carries its years | 2 |
| an `iid-event` recipe of a fixed event count without `poisson_year_counts`, or counts that do not sum to its events; an unreadable or malformed recipe, responses document, peak table or slice index; a slice index of another recipe; jobs whose responses disagree in metadata; no job left responses | 3 |
