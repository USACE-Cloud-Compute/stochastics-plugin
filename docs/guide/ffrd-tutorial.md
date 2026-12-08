# FFRD tutorial: the local chain with Stochastics

This tutorial follows the cloud-compute FFRD tutorial for the Trinity watershed (cc-home
`tutorials/FFRD/trinity/local/`, commit `57b4932`) step for step, with the plugin in place of the six plugins it
replaces. It runs on the repository's small SHG fixture (`tests/fixtures/shg-storms`: three storms on the 4-km SHG
grid with their AORC chunk cache), not on Trinity data, so it needs no download. Each step is a folder of
`tutorials/ffrd-local/` holding, as cc-home's steps do, the cccli compute file (`compute.json`) and the compute
manifest (`compute-manifest.json`), plus the payload the manifest becomes (`payload.json`) for
`stochastics-plugin run-local`. The [migration guide](migration.md) maps each replaced plugin's inputs, outputs and
attributes to the plugin's.

## The two chains side by side

| cc-home step | Plugin | This tutorial |
|---|---|---|
| 1 block files | seed-generator-plugin | `2-sample-events/` decides the blocks (synthetic years); `3-export-run/` writes `blocks.json` |
| 2 seeds | seed-generator-plugin | `2-sample-events/` (`master_seed`); `3-export-run/` writes `seeds.json` |
| 3 system response | fragility-curve-plugin | `2-sample-events/` decides one capacity per structure and year (`fragility`); `3-export-run/` writes `failure_elevations` |
| 4 storm catalog | storm-cloud-plugin | `run-study`, or `build-domain` and `build-catalog`; here the fixture's catalog stands in |
| 5 basin-record generation | basin-record-gen-plugin | kept, unchanged: a prerequisite (see below) |
| 6 fishnets | hms-mutator-plugin | `1-prepare/`: each storm's exact valid placements; no fishnet file |
| 6b full-simulation SST | hms-mutator-plugin | `2-sample-events/` (the events), `3-export-run/` (`storms.csv`), `4-export-event/` (each event's `.grid`, `.met`, `.control` and DSS) |
| 7 hms-runner | hms-runner | kept, reading the plugin's files |
| 8 ressim-runner | ressim-runner | kept, reading `failure_elevations.json` |
| 9a to 9c hydraulics | ras-runner | kept, reading `failure_elevations.json` |
| 11 consequences | consequences-runner | kept, reading `blocks.json` |
| (none) | frequency-curve aggregation | `5-assemble-frequency/`, after the kept runners |

## Before you start

- The plugin image `stochastics-plugin:local`, built as in [the local cccli loop](../local-loop.md), and the
  patched cccli image `cccli:stochastics-patched` ([tools/cccli](../../tools/cccli/README.md)). The unpatched
  cccli `b7cca2a` fails on an `array` generator (`concurrent map writes`) and can exit 0 after a failed job.
- The local store and the fixture, also from the loop: `docker compose -f local-loop/docker-compose.yaml -p
  stochastics-local-loop up -d s3`, then `... run --rm seed`. The seeder uploads the shg-storms fixture under
  `model-library/shg-storms-fixture/baseline/` with its AORC chunk cache at `simulations/catalog/aorc-cache/`, where
  `build-catalog` would publish it.
- Every step writes below `baseline/simulations/ffrd-tutorial/` of the `FFRD` store.

Run each step from the repository root, as cc-home runs each folder:

```
docker run --rm -v //var/run/docker.sock:/var/run/docker.sock -v <repo>:/work:ro \
  --add-host host.docker.internal:host-gateway --entrypoint sh cccli:stochastics-patched -c \
  "cd /work/tutorials/ffrd-local/<step> && cccli -c compute.json -e /work/local-loop/local.env run"
```

or without Docker, against local folders (one folder per store):
`stochastics-plugin run-local --payload tutorials/ffrd-local/<step>/payload.json --store-root <dir>`, with
`CC_EVENT_NUMBER` set for `4-export-event/`. After each step, check the jobs' logs and each output's
`.checkpoint.json` marker (`local-loop/list_store.py` lists the store) rather than relying on the exit code alone.

## Steps

### `1-prepare/` (replaces step 6, fishnets)

`prepare` rasterizes the watershed, finds every storm's valid placements over the transposition domain (each
placement moves the storm by whole grid cells so that its footprint covers the watershed), computes each
placement's basin-average depth, and caches them with the design's strata (`prepared/default`,
`prepared/summary`). hms-mutator's fishnet CSVs listed candidate centres on a regular net, which the full-simulation
step then filtered; here the exact placements are the sampling frame, so no fishnet file exists or is needed.

### `2-sample-events/` (replaces steps 1, 2, 3 and 6b's sampling)

`sample-events` makes every sampling decision of the run once and writes the recipe (`recipe`) and its slices of
two recipe rows each (`recipe_slices`; one row per event job here). With `transposition_generator: iid-events` and `synthetic_years: 3`, it
draws each year's storm occurrences, a storm and placement for each (the full-simulation SST of step 6b), and, with
the `fragility` attribute, one capacity per structure and year from its system-response curve (step 3). The
synthetic years are the blocks of step 1, and every random draw descends from `master_seed` (step 2). The recipe
records each decision with its weight, so the fan-in needs nothing else from this step.

### `3-export-run/` (the files of steps 1, 2, 3 and 6b)

`export-event` with the whole recipe writes the files the kept runners read, under `run-files/`:

| File | Format | Read by |
|---|---|---|
| `storms-csv/storms.csv` (with `storms.weights.csv` and `storms.crs.json`) | `storms-csv` | hms-runner |
| `ffrd-blocks/blocks.json` | `ffrd-blocks` | consequences-runner |
| `ffrd-seeds/seeds.json` | `ffrd-seeds` (one seed set per name in `ffrd_plugins`) | a kept plugin that still reads seeds (none of the four runners here does) |
| `failure-elevations/system-response/failure_elevations.csv` and `event-data/<n>/system-response/failure_elevations.json` | `failure-elevations` (`fragility_locations` names each structure) | ras-runner, ressim-runner |

`numbering: exported` numbers the routed events 1, 2, ..., the numbering of all four files. `storm_naming:
hms-runner` names each event's storm `e<NNNNNN>_<YYYYMMDD>`, the name the `storms.csv` `storm_path` and the event's
DSS file share. The fixture's `basin_path_template` stands in for the `basin_file_index` of step 5.

### `4-export-event/` (each event's files of step 6b)

One job per CC event (the compute file's `array` generator, events 1 to 6, one per event job of the plan): the
event's own slice gives its row, and `export-event` writes `hms-grid/shg.grid`, `hms-met/SST.met`,
`hms-met/SST.control` and `dss-precipitation/e<NNNNNN>_<YYYYMMDD>.dss` (the storm moved to its placement, with its
temperature) under `events/<n>/`. This is the route a live hms-runner run confirmed (`hms-runner-confirmed`, see
[Runner inputs](export-event.md)).

### Steps 5, 7, 8, 9 and 11: the kept runners

They run as cc-home has them. Their manifests change only where they read the plugin's files:

- **basin-record-gen (step 5)** stays a prerequisite. `sample-events` reads its basin and control files through
  the `basin_file_index` input and draws one per event; the plugin writes no basin file.
- **hms-runner (step 7)** reads `storms.csv` and each event's `.grid`, `.met`, `.control` and DSS, and writes one
  peak table per duration per event job.
- **ressim-runner (step 8)** and **ras-runner (steps 9a to 9c)** read `failure_elevations.json`.
- **consequences-runner (step 11)** reads `blocks.json`.

### `5-assemble-frequency/` (after the kept runners)

`assemble-frequency` reads the recipe, the slice index and each event job's hms-runner peak table (the
`event_peaks` key template, one per job number), lays the peaks over the recipe's weights, and writes the frequency
curves, their Beta limits and diagnostics (`frequency/`). `realization_count` times `events_per_realization` is the
plan's job count (6 here); a job whose table is absent leaves its rows missing under `missing_event_policy`.

## What is checked

`tests/test_tutorial.py` runs the plugin steps end to end on the fixture through `cli.run_payload`, one
`4-export-event/` job per CC event of its compute file, and the fan-in over a peak table per event job written in
hms-runner's layout in place of the runner. It checks that every compute manifest validates against the cccli
schema, that each `payload.json` is the payload its manifest becomes, that the plan's job count is the generator's
and the fan-in's, and that `storms.csv`, the DSS files, `blocks.json`, `seeds.json` and `failure_elevations` name
the same events.

## A live run

The five steps ran on cccli with Docker Desktop on Windows on 28 November 2026. The setup was:

- cccli `cccli:stochastics-patched`: cloudcompute-cli `b7cca2a` and cloudcompute `523cd82` with the local patch of
  `tools/cccli`;
- the plugin image `stochastics-plugin:local` from this repository's commit with Stochastics `cb7109e`; its
  `--self-check` passed;
- moto's S3 server (`motoserver/moto:5.0.28`), seeded by the loop's seeder.

| Step | Jobs | cccli exit | Wall (cccli container) |
|---|---|---|---|
| `1-prepare/` | 1, computed | 0 | 9 s |
| `2-sample-events/` | 1, computed (6 events in 3 slices) | 0 | 20 s |
| `3-export-run/` | 1, computed | 0 | 8 s |
| `4-export-event/` | 6, each computed (5 objects, about 142 KB) | 0 | 45 s |
| `5-assemble-frequency/` | 1, computed | 0 | not timed |

- **The recipe.** Its fingerprint was `0df45b5b8e88d3368e0f32ccbdac386fdf7bb30e6fd95df54ce47f22057d330f`, the one
  `tests/test_tutorial.py` computed through `cli.run_payload` at Stochastics `cb7109e`. At Stochastics `e03c57b2`
  the test computed `be32b04ec5d8501b36e64be7bcf57642a4eab4f368fb86fa1304432a4302f005`; at the pinned `16c1afec` it
  computes `2e9441d54abf280e638c5f437ee977b933a3bc5184447f6d489f92d3f51f73aa` and asserts it. The recipe moved with
  Stochastics' own changes between the two commits (its `main` alone gives the same value), not with the
  normalization record.
- **The store** held 80 objects under `ffrd-tutorial/`, with a checkpoint marker for each of the ten jobs. Among them:
  - `run-files/storms-csv/storms.csv`, which names `e000001_19800501.dss` to `e000006_19800502.dss`;
  - `run-files/ffrd-blocks/blocks.json`, `run-files/ffrd-seeds/seeds.json` and the `failure-elevations` files;
  - each event's `.grid`, `.met`, `.control` and DSS;
  - `frequency/ffrd-tutorial.curves.parquet`, `.curves.csv` and `.diagnostics.json`.
- **No hydrologic routing.** hms-runner was not part of this run. Step 5 read six stand-in peak tables, in hms-runner's
  layout, uploaded to the store beforehand (as the test writes them), so its curves are not hydrologic results.
