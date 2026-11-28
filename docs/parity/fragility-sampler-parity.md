# fragility sampler parity

This page covers what `fragility-curve-plugin` does, which plugins read its files, and where Stochastics and this
plugin stand against each item. The plugin computes nothing itself. `sample-events` records each structure's
capacity per synthetic year in the recipe (`stochastics.recipe.fragility.add_fragility`), and `export-event` writes
the files the runners read (`stochastics.apply.fragility.failure_elevations`,
`stochastics.exports.ffrd.write_failure_elevations`).

## Sources

| Key | Repository | Commit |
|---|---|---|
| FC | `fragility-curve-plugin` (Go) | 975b817 |
| RAS | `ras-runner` (Go) | 5f019d7 |
| SG | `seed-generator-plugin` (Go) | bedc5f7 |
| S | Stochastics (`src/stochastics`) | 47d70825 |
| P | this plugin | this page's commit |

The checks are recorded with the same terms as the [seed-generator page](seed-generator-parity.md): read from
source, layout-verified, confirmed live.

## Behaviour

| # | fragility-curve-plugin behaviour (evidence) | Stochastics / plugin | Status | Checked |
|---|---|---|---|---|
| F1 | Curves: one JSON model `{name, locations: [{location, ..., probability-stage}]}`, each location's stage against failure probability; or CSV per location, with 12 header lines of `key,value`, a `stage,probability` line, then the pairs (FC `internal/compute/model.go:13-38`, `40-93`) | `sample-events` reads the JSON (`format: plugin`, `stochastics.fragility.readers.read_plugin_curves`), plus the system-response JSON and the `SystemResponseFunction` XML (P `tests/test_fragility.py` `test_every_curve_format_reads_through_its_reader`) | equal (JSON); the CSV form is not read | layout-verified |
| F2 | Sampling: for each location, knowledge uncertainty draws a curve from `rand(realization_seed)`, and natural variability inverts it at `u` from `rand(block_seed)`. Every event of a block shares the sample (FC `internal/compute/model.go:114-155`) | each structure's capacity is decided once per synthetic year from the stream `Fragility:<token>` and shared by the year's events. Competing-risks, segment pick-one and segment downscale designs (P `tests/test_fragility.py`) | exceeds (designs, and a reproducible stream per structure); same cadence (one block = one year) | read from source |
| F3 | A structure is sampled a stage in every block; no block is marked as one where it cannot fail (FC `internal/compute/model.go:114-140`) | `no_failure`: the structure's highest curve load (default), a value per structure (`no_failure_values`), or `refuse`. A sidecar names the events that hold the value (P `tests/test_export_ffrd.py`) | exceeds (the choice is explicit and recorded) | layout-verified |
| F4 | Table: `failure_elevations` CSV, header `event_number,<location>,...`, one row per event numbered from 1, Go `%v` floats (FC `internal/actions/all-samples.go:86-105`, `133-140`) | `export-event` format `failure-elevations`: `system-response/failure_elevations.csv`, in the order of `fragility_locations` | equal | layout-verified (byte-equal to the Stochastics writer, whose layout reproduces FC's) |
| F5 | Per event: `{"results": [{"location", "failure_elevation"}]}` at path key `event` with `${VAR::eventnumber}` (FC `internal/actions/all-samples.go:107-129`, FC `internal/compute/model.go:32-38`) | `event-data/<n>/system-response/failure_elevations.json`, numbered as `numbering` numbers `storms.csv` | equal | layout-verified |
| F6 | TileDB output: dense array `Events x fragility_locations`, metadata `fragility_locations` (FC `internal/compute/failure-elevations.go:9-88`) | none: JSON and CSV only | gap (no kept reader needs it) | read from source |
| F7 | A run of fewer than 10 events divides by zero in its progress log (`i % (len/10)`, FC `internal/actions/all-samples.go:92-97`) | not reproduced | n/a (defect upstream) | read from source |

## Readers

| # | Reader (evidence) | What it needs | Checked |
|---|---|---|---|
| F8 | ras-runner's breach update reads each event's `failure_elevations.json` and matches `location` to the HEC-RAS structure's connection name exactly (RAS `actions/link/update-breach-data.go:81`, RAS `ras/bFile.go:169-182`) | `fragility_locations` maps each structure token to that exact name | layout-verified (the JSON decodes into the reader's fields) |
| F9 | ressim-runner's example payload names an input path `fragility-samples` at `{ATTR::outputroot}/{ENV::CC_EVENT_IDENTIFIER}/{ATTR::system_response_directory}/failure_elevations.json` (ressim-runner b947f91 `src/main/java/usace/cc/plugin/ressimrunner/ComputeAction.md:108`). No Java code of that commit reads it | the per-event files, when `outputroot` points at the export's `failure-elevations/event-data` folder | read from source (example payload only) |

No live run has used these files yet: the Duwamish smoke run has no fragility structures.
