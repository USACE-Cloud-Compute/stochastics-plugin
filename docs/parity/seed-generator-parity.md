# seed-generator parity

This page covers what `seed-generator-plugin` writes, who reads it, and where Stochastics and this plugin stand
against each item. Stochastics is the seed authority, so the plugin reproduces the generator's **files**, not its
random values.

## Sources

| Key | Repository | Commit |
|---|---|---|
| SG | `seed-generator-plugin` (Go) | bedc5f7 |
| CR | `consequences-runner` (Go) | 35d323c |
| FC | `fragility-curve-plugin` (Go) | 975b817 |
| S | Stochastics (`src/stochastics`) | 47d70825 |
| P | this plugin | this page's commit |

Each row records how it was checked. **Read from source** means the claim was read from the cited code.
**Layout-verified** means a test writes the file and compares its bytes or its decoded structure with the cited
reader's layout. **Confirmed live** means a run of the reading plugin used the file.

## Actions

| # | seed-generator behaviour (evidence) | Stochastics / plugin | Status | Checked |
|---|---|---|---|---|
| SG1 | `block-generation`: Poisson(`target_events_per_block`) events per block from `rand(seed)` (default 1234), `blocks_per_realization` blocks per realization, until `target_total_events` (SG `internal/compute/block-generator-model.go:31-56`, SG `internal/actions/block-generation-action.go:36-39`) | A block is one synthetic year of one realization. The year's event count comes from the recipe's own occurrence model (Poisson rate, or peaks-over-threshold years), not from a block count (S `exports/ffrd.py` `ffrd_blocks`) | exceeds | read from source |
| SG2 | `block-generation-fixed-length`: exactly `target_events_per_block` events per block (SG `internal/compute/block-generator-model.go:58-80`) | none needed: the recipe fixes the years and their events | n/a | read from source |
| SG3 | `blocks.json`: array of `{realization_index, block_index, block_event_count, block_event_start, block_event_end}`. The ranges are inclusive, the first block starts at 1, an empty block has `end = start - 1`, and `block_index` restarts at 1 in each realization (SG `internal/compute/block-generator-model.go:15-21`, SG `internal/testdata/blocks.json`) | `export-event` format `ffrd-blocks` (`stochastics.exports.ffrd.write_blocks_json`). Every synthetic year is a block, empty years included, numbered as `numbering` numbers `storms.csv` (P `tests/test_export_ffrd.py`) | equal | layout-verified (S reproduces SG's own `blocks.json` byte for byte; P checks that the ranges cover every exported event once) |
| SG4 | `block-all-seed-generation`: one `{"seeds": {<plugin>: {event_seed, block_seed, realization_seed}}}` per event, in event order. `event_seed` is new for every event and plugin, `block_seed` is new for every block, `realization_seed` is new for every realization, from three `math/rand` streams (SG `internal/compute/seed-generator-model.go:56-89`) | `export-event` format `ffrd-seeds` (`write_seeds_json`, attribute `ffrd_plugins`). Each plugin's seeds come from the recipe's master seed through `CloudCompute:<plugin>/Event`, `/Block` and `/Realization`, at the same cadence (P `tests/test_export_ffrd.py`) | equal in layout and cadence; the values differ by design | layout-verified |
| SG5 | `block-event-seed-generation` and `realization-seed-generation`: one event's seeds. The stream is advanced `index x len(plugins)` draws (SG `internal/compute/seed-generator-model.go:91-115`) | each event's draws come from the recipe's per-event streams of its master seed. `sample-events` does not read the Go `seeds.json`; it refuses a file in that layout (P `docs/guide/sample-events.md`) | exceeds | read from source |
| SG6 | TileDB output: the seeds as a dense array with metadata `seed_columns`, and the blocks as a recordset (SG `internal/actions/block-all-seed-generation-action.go:140-170`) | none: the plugin writes JSON only | gap (unused by the kept readers) | read from source |

## Readers

| # | Reader (evidence) | What it needs | Checked |
|---|---|---|---|
| SG7 | consequences-runner walks `block_event_start..block_event_end` of every block of a realization and reads each event's results by event number (CR `actions/summarize-outputs.go:54-80`, `224-240`) | the block ranges and `storms.csv` number events alike: `numbering: exported` on both | layout-verified |
| SG8 | fragility-curve-plugin reads `seeds.json` key `fragilitycurveplugin` and samples with `block_seed` and `realization_seed` (FC `internal/actions/all-samples.go:58-72`, FC `internal/compute/model.go:144-155`) | replaced: `failure-elevations` writes the elevations directly (see [fragility sampler parity](fragility-sampler-parity.md)) | read from source |
| SG9 | hms-mutator reads `seeds.json` key `hms-mutator` (see [hms-mutator inventory](hms-mutator-inventory.md) A4 and A5) | replaced: `sample-events` decides the events | read from source |

No kept plugin reads `seeds.json` at the surveyed commits (hms-runner, ras-runner, ressim-runner and
consequences-runner read none of it). `ffrd-seeds` is there for a study that keeps a plugin which still does.
