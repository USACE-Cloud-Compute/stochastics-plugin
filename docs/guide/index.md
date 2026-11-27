# User guide

`stochastics-plugin` runs the Stochastics package in cloud compute. Each action is one job: it reads its inputs
from an S3 store, calls Stochastics, and writes its outputs back. Nothing scientific is computed in the plugin;
every number comes from a Stochastics function, documented in the Stochastics site (the technical reference
states the mathematics, the API reference the functions).

This guide has one page per action:

| Page | Action | What it produces |
|---|---|---|
| [Transposition domain](build-domain.md) | `build-domain` | the AORC scan geometry and sampling map, or SLAM transposition domains |
| [Storm catalog](build-catalog.md) | `build-catalog` | the storm catalog blob, its reports, the AORC chunk cache and an optional STAC tree |
| [Placements and weights](prepare.md) | `prepare` | the prepared-kernels cache (placements, depths, design strata), optionally a normalized catalog |
| [Sampling decisions](sample-events.md) | `sample-events` | the event recipe: every sampling decision of a run |
| [Runner inputs](export-event.md) | `export-event` | one event's model inputs: `storms.csv`, `.grid`, `.met`/`.control`, DSS grids, NetCDF, gage series, STAC item |
| [Catalog knowledge uncertainty](resample-catalog.md) | `resample-catalog` | year-block bootstrap catalog realizations |
| [Frequency curves](assemble-frequency.md) | `assemble-frequency` | the run's frequency curves from its recipes and routed responses |
| [Study run](run-study.md) | `run-study` | a storm-transposition study run, and the study arm's bundle that `sample-events` composes |

Two pages cover the chain as a whole:

- [Migrating from the replaced plugins](migration.md) maps every input, output and attribute of the seed generator,
  hms-mutator, SLAM, storm-cloud, the fragility sampler (and the frequency-curve aggregation the chain lacked) to the action that
  replaces it.
- [The FFRD tutorial](ffrd-tutorial.md) runs the FFRD chain of the cloud-compute tutorial step for step on a small
  fixture, with the plugin's compute manifests and payloads in `tutorials/ffrd-local/`.

## How the actions chain

A storm-transposition study routed by HEC-HMS runs the chain below. Each arrow is a `depends-on` edge between
compute manifests: the downstream manifest declares the upstream output key as one of its inputs.

```
build-domain ─▶ build-catalog ─▶ prepare ─▶ sample-events ─▶ export-event ─▶ hms-runner ─▶ assemble-frequency
 (geometry,      (catalog,        (prepared   (recipe,         (storms.csv,     (peak tables)   (frequency
  sampling map)   chunk cache)     kernels)    slices)          .grid, .met,                     curves)
                                      └─▶ resample-catalog       DSS)
```

| Step | Reads | Writes | Read by |
|---|---|---|---|
| `build-domain` | watershed and transposition-domain GeoJSON | `domain/geometry`, `domain/sampling_map` | `build-catalog`, `export-event` |
| `build-catalog` | the domain | `catalog/default`, `catalog/aorc_cache`, `catalog/reports`, `catalog/stac` | `prepare`, `sample-events`, `export-event`, `resample-catalog` |
| `prepare` | catalog, watershed, transposition domain | `prepared/default`, `prepared/summary` | `sample-events` |
| `sample-events` | catalog, polygons, prepared kernels | `recipe` (and an `event_manifest` view, and the `recipe_slices` of a cloud-compute run) | `export-event`, `assemble-frequency` |
| `export-event` | recipe (or the recipe's side tables and one slice), catalog, domain, chunk cache, the study's `.met`/`.control` | `event_products` | `hms-runner` |
| `hms-runner` | `storms.csv` and the event's HEC-HMS files | one peak table per exported duration | `assemble-frequency` |
| `assemble-frequency` | the recipe(s) and the peak tables or `stochastics.responses` files | `frequency_curves` | people, the Studio |
| `run-study` | the study folder | `study_bundle`, `run_record` | `prepare`, `sample-events` (`study-recipe`) |

A study run from a study bundle starts with `run-study`, which runs the study arm once and publishes its bundle (the
source and normalized catalogs, the normal grid, the storm weights and the lapse-rate tables); `prepare` and `sample-events`
(`transposition_generator: study-recipe`) read the bundle in place of a catalog, and `export-event` reads it
(`study_bundle`) for each event's storm:

```
run-study ─▶ prepare ─▶ sample-events ─▶ export-event ─▶ hms-runner ─▶ assemble-frequency
 (study      (bundle     (recipe,         (storms.csv,    (peak tables)  (frequency
  bundle)     receipt)    routed recipe)   .grid, .met,                   curves)
                                           DSS)
```

In the FFRD chain the same recipe also feeds the kept runners. `export-event` writes, from the whole recipe, the
files the replaced plugins wrote:

| Format | File | Read by |
|---|---|---|
| `ffrd-blocks` | `blocks.json` (one block per synthetic year) | consequences-runner |
| `ffrd-seeds` | `seeds.json` (one seed set per `ffrd_plugins` name) | the kept runners that read seeds |
| `failure-elevations` | `failure_elevations.csv` and one `failure_elevations.json` per event | ras-runner, ressim-runner |

basin-record-gen stays upstream of the chain: its basin and control files are the `basin_file_index` input.

The other families of `sample-events` (rainfall-frequency, volume-frequency, date-index chains) start from study
documents instead of a catalog and skip `build-domain`, `build-catalog` and `prepare`. `hms-runner` routes
storm-transposition events only (it reads `storms.csv` rows with a storm grid and centre); the responses of a
rainfall- or volume-frequency recipe come from a model that routes it (for example the Hydrologics engine through
`pyhydrologics`), written as `stochastics.responses` 1.0, which `assemble-frequency` reads the same way.

## Decide once, fan out

| Run | Jobs | Recipe | Fan-in |
|---|---|---|---|
| whole run | one `sample-events` job, then the export and routing of the whole recipe | every event of the run (`engine-single-pass` or `engine-full-uncertainty` layout) | `assemble-frequency` with `recipe` and `responses` or `peaks` |
| planned cloud-compute run | one `sample-events` planner (the whole recipe and its `recipe_slices`), then one job per CC event, numbered by `CC_EVENT_NUMBER` | the same whole recipe, cut into slices; each event job reads its own rows | `assemble-frequency` with the planner's `recipe` and `event_responses` or `event_peaks` templates |

Every sampling decision is made once, by the planner, so both give the same assembled curves bit for bit; the
planned run lets every event job export, retry and route independently. A missing or failed job leaves its rows'
responses missing under their planned weights. No job reads seed-generator-plugin's `seeds.json` (`event_seed`,
`realization_seed`); the only `seeds.json` an action reads is the opt-in versioned job-assignments file of a fixed
sampling plan (`seeds_json`, `stochastics.sampling.job-assignments` 1.0), which holds the planner's stored values.

## Payload conventions

- A payload lists stores, inputs, outputs and actions. Set each action's `type` to its name; the plugin
  dispatches on `type`.
- Compute manifests carry attributes as strings; the plugin parses them into the declared types (JSON for objects
  and arrays). Every attribute, its type, default and whether it is required are in the JSON Schemas under
  `src/stochastics_plugin/schemas/` (`stochastics-plugin schema <action>` prints one), and every action's payload
  is validated before any action runs.
- Every action also takes `worker_count` and `memory_per_worker_megabytes`.
- Event-scoped outputs carry `{ENV::CC_EVENT_NUMBER}` in their keys, so parallel events never write the same key.
- Directory outputs carry an index `.files.json` (path, size, SHA-256 of each file); the next action reads the
  index and checks every digest instead of listing the store.
- The sample payloads in `payloads/` are worked examples; `stochastics-plugin validate <payload>` checks a payload
  and `stochastics-plugin run-local --payload <payload> --store-root <dir>` runs one against local directories.
  [The local cccli loop](../local-loop.md) runs the chain with the cloud-compute command-line tool.

## Reruns, retries and exit codes

Each action run is keyed by a SHA-256 over its validated attributes, its input digests, its output keys and the
plugin, Stochastics and Numerics identities. A rerun with the same key skips; outputs are staged, promoted, and
the marker `<first output key>.checkpoint.json` is written last.

| Exit | Class | Retry |
|---|---|---|
| 0 | ok | |
| 1 | internal error | no |
| 2 | configuration (including unsupported requests, see [stubs](../stubs.md)) | no |
| 3 | input (a missing, unreadable or inconsistent input) | no |
| 4 | transient (store or network) | yes |
| 5 | resources (memory, time) | yes, after resizing |
| 6 | numerical (an unrepresentable value) | no |
| 7 | licence | no |

A failure ends with one terminal `ERROR` record on standard error naming the failure class, the data source and
the exit code. Configuration refusals are raised while the payload is validated, before any input is fetched.

## Input contracts

The input contracts are the normative statement of what each action accepts:
[storm transposition](../design/storm-transposition-input-contract.md), [Mode 2](../design/mode2-input-contract.md),
[Mode 1](../design/mode1-input-contract.md), [secondary sources](../design/secondaries-input-contract.md),
[date-index chains](../design/chain-input-contract.md) and the
[fan-in](../design/assemble-frequency-input-contract.md). This guide explains them; where the two differ, the
contract governs.

## What the results mean

The plugin's results are the Stochastics results: they are verified by parity with the Hydrologics reference
implementation and by known-truth Monte Carlo tests in the Stochastics repository. Scientific validation of the
methods on real basins is unqualified; a frequency curve from this plugin is a model result, not an observed
frequency.
