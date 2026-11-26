# frequency-curve aggregator parity

The aggregator's job is to turn the routed results of a run's events into frequency curves. No repository of that
name exists in `USACE-Cloud-Compute`; the organization held 29 repositories on 25 November 2026. In the current FFRD
chain the job is split:

- hydrologic responses: hms-runner writes peak tables that something else must read into curves;
- consequences: consequences-runner aggregates them itself.

This plugin's `assemble-frequency` takes the first part
(P `src/stochastics_plugin/actions/assemble_frequency.py`, a thin layer over `stochastics.postprocess`). The second
part stays in consequences-runner, which reads the plugin's `blocks.json`.

## Sources

| Key | Repository | Commit |
|---|---|---|
| R | `hms-runner` (Java) | 6ebfd39 |
| CR | `consequences-runner` (Go) | 35d323c |
| S | Stochastics (`src/stochastics`) | 47d70825 |
| P | this plugin | this page's commit |

The checks are recorded with the same terms as the [seed-generator page](seed-generator-parity.md): read from
source, layout-verified, confirmed live.

## Hydrologic responses: `assemble-frequency`

| # | Behaviour of the current chain (evidence) | Stochastics / plugin | Status | Checked |
|---|---|---|---|---|
| Q1 | hms-runner writes one peak table per exported duration D. The header is `eventNumber,<DSS pathname>,...` and there is one row per computed event, `<n>,<value>,...,`, with a trailing comma; the value is the largest D-step moving mean. A failed event writes no row. The table is either one file per event or one file upserted by event number (R `...AllPlacementsAction.java:505-588`, `652-700`) | inputs `peaks` (merged) or `event_peaks` (per event job), read as `stochastics.responses` 1.0 over the recipe (P `actions/_peaks.py`); an absent row is a failed event | equal | **confirmed live**: on the Duwamish smoke run, `assemble-frequency` read the merged 72-hour peak table of five hms-runner events and wrote curves for `OUTLET/FLOW@72` and `HHD/FLOW@72` |
| Q2 | The event weights and the years: none in the peak tables | read from the run's recipe, which decided every event once (`EventTable.from_recipe`): stratified, annual-maximum or Poisson-event measures (`measure: auto` follows the recipe's weight scope), with the ordinary or self-normalized importance-sampling estimator | exceeds | layout-verified (P `tests/test_assemble_frequency.py`) |
| Q3 | Failed or absent event jobs | a job whose object is absent, or whose `job_statuses` entry is a failure, leaves its events' responses missing, read under `missing_event_policy` with their planned weights | exceeds | layout-verified |
| Q4 | Plotting positions | `weibull`, `hazen` or `gringorten`, and the inversion of the annual reads | exceeds | layout-verified |
| Q5 | Uncertainty | optional Beta limits at an equivalent record length (`beta-erl`), one artifact per target | exceeds | layout-verified |
| Q6 | Output | frequency-curve results contract 1.5 (`frequency.curves.parquet`, `.csv`) and `frequency.diagnostics.json` (the measure, each realization's Kish effective sample size, absent and failed jobs) | exceeds | confirmed live (written on the smoke run) |
| Q7 | Numbering: the peak table's `eventNumber` is the storms-table event number | `first_event_number` and the optional `slice_index` check the numbering against the plan. `storms.csv`, the peak tables and the FFRD files share `numbering` | equal | layout-verified |

## Consequences: consequences-runner (kept)

| # | consequences-runner behaviour (evidence) | What the plugin supplies | Checked |
|---|---|---|---|
| Q8 | `summarize-outputs`, `summarize-outputs-to-blocks` and `summarize-outputs-to-watershed-frequency` read `blocks.json`. For one realization they walk `block_event_start..block_event_end` of each of its blocks and read each event's results by event number (CR `actions/summarize-outputs.go:54-80`, `224-240`, `383-415`) | `export-event` `ffrd-blocks`, numbered as `storms.csv` (see [seed-generator parity](seed-generator-parity.md) SG3 and SG7) | layout-verified |
| Q9 | the action name `summarize-outputs-to-frequency` is registered to the watershed-frequency action, so both names run it (CR `actions/summarize-outputs.go:37-38`, `383`). The per-structure 500- to 10-year summary of `SummarizeOutputsToFrequencyAction` (`675-1043`) is never registered | nothing: consequences-runner computes its summaries from the blocks | read from source |

Stochastics does not replace the consequence frequency summaries. A study that wants them weighted by the recipe
(importance-sampled events) gives consequences-runner's per-event results to `assemble-frequency` as
`stochastics.responses` instead.
