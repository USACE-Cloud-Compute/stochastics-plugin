# The local cccli loop (HYDRO-4008)

The plugin runs locally exactly as it runs in cloud compute: `cccli` with its Docker provider reads a compute file,
writes one payload per compute manifest into the CC store, and starts the plugin image once per manifest in
dependency order; the plugin reads its payload through `cc-py-sdk` and its data from an S3 store. Locally the S3
store is a container on port 9000 of the host.

## Pieces

| File | Role |
|---|---|
| `local-loop/docker-compose.yaml` | The object store (`s3`: moto's S3 server, the default; `minio`: MinIO behind the `minio` profile) and the `seed` service (the plugin image running `seed_store.py`). |
| `local-loop/local.env` | Throwaway credentials, buckets and endpoints of the CC store (`CC_*`), the model library store (`FFRD_*`) and the signed AORC mirror (`AORC_*`, the cloud-compute `AORC` profile, with `AORC_S3_ALLOW_HTTP=true` because the local store speaks plain http). cccli reads it with `-e`; its parser refuses comment lines, so the file has none. |
| `local-loop/seed_store.py` | Creates the buckets `cc-store`, `ffrd-model-library` and `aorc-mirror` and uploads the six-storm and shg-storms fixtures (the directory inputs with their `.files.json` index); the shg-storms AORC chunk cache goes where `build-catalog` publishes its cache, which the loop cannot run without the AORC archive. The fixture's 1980 store goes into `aorc-mirror` as `1980.zarr/<key>`, the layout of the NOAA bucket. |
| `local-loop/fan_in.py` | After the per-event loop: enumerates both runs' recipe keys from a template (`stochastics_plugin.cc_runs`), reads each through its `.files.json` index and assembles them with the engine's fan-in (`event_table_from_cc_events`), standing in for the frequency-curve plugin (HYDRO-4010). |
| `manifests/compute/local-loop-cc.compute.json` | The per-event compute: cccli's `array` generator, CC events 0 to 11, each running `sample-events-cc.json` (a 12-event storm-transposition run, 2 strata x 6, `seed_source: seeds-json`) and `sample-events-mode2-cc.json` (a three-realization `FullUncertainty` rainfall-frequency run, 2 bins x 2 events, `run_seed`), both reading the twelve-event `seeds.json` of `tests/fixtures/mode2`. |
| `manifests/compute/build-domain-slam.json` | The SLAM build-domain job of the event loop: `domain_method: slam` on the slam fixture (eight synthetic seasons, `aorc_chunk_source: cache-input`), SIM domains at 1.5 and 3 times the watershed's area, `domain_bootstrap_seed` 20261023. It depends on `prepare.json` only because cloudcompute keeps only manifests that take part in a `depends-on` edge. |
| `local-loop/list_store.py` | Lists every model-library object with its size and SHA-256: the run receipt. |
| `manifests/plugin/stochastics-plugin.local.json` | The plugin manifest: image `stochastics-plugin:local`, endpoints `http://host.docker.internal:9000`, `CC_ROOT=/cc_store`, credentials resolved by cccli's `env` secrets manager, and the optional `AORC` profile (keys as credentials; bucket, region, endpoint and `AORC_S3_ALLOW_HTTP` as environment). |
| `manifests/compute/*.json` | One compute manifest per action (cccli's `depends-on` beside the schema). |
| `manifests/compute/local-loop.compute.json` | The compute file: Docker provider, the plugin manifest, the event's manifests, the secrets map. |

MinIO is the reference store of the cloud-compute examples, but its images could not be pulled here
(2026-10-22: `pull access denied for minio/minio`); moto's S3 server (`motoserver/moto:5.0.28`) speaks the same
API on the same host port, so nothing else changes. Set `MINIO_IMAGE` and use `--profile minio` where MinIO is
available.

## The S3 key layout

Stores follow the Trinity layout `model-library/<study>/<scenario>/<output root>/...`: the data store `FFRD` has
`params.root = /model-library/{ATTR::study}`, and every path starts with `{ATTR::scenario}`; the payload
attributes `study`, `scenario` and `output_root` choose the study (`six-storm-fixture` or `shg-storms-fixture`,
`baseline`, `simulations` in the samples).

| Key below `model-library/<study>/<scenario>/` | Written by | Read by |
|---|---|---|
| `data/geometry/watershed.geojson`, `data/geometry/transposition-domain.geojson` | the study author | `build-domain`, `prepare`, `sample-events` |
| `data/catalog/<name>.pyhcatlg` (or `<output root>/catalog/<name>.catalog`) | the study author, or `build-catalog` | `prepare`, `sample-events`, `export-event`, `resample-catalog` |
| `<output root>/domain/<name>.geometry/`, `<name>.shg4k/` (the fixture: `data/domain/shg.geometry/`, `shg.shg4k/`) | `build-domain` | `build-catalog`, `export-event` (`domain`) |
| `<output root>/catalog/aorc-cache/` (the loop: seeded there) | `build-catalog` (`catalog/aorc_cache`, once, with the storms' temperature chunks) | `export-event` (`aorc_cache`, the default `aorc_chunk_source: cache-input`) |
| `<output root>/catalog/stac/` (`catalog.json`, `hydro_domains/`, `<D>hr-events/`) | `build-catalog` (`catalog/stac`) | `export-event` (`catalog_stac`, for `stac-item`), STAC readers |
| `<output root>/catalog/<name>.catalog-forced.json` | `build-catalog` with `forced_dates` (`catalog/forced_storms`) | people; the rate calibrator once Stochastics reads it |
| `<output root>/prepare/<name>.pyhcatlg`, `<name>.isopercentile.json` | `prepare` with a `normal_grid` (`normalized_catalog/default`, `/record`) | `sample-events` (the blob), `export-event` (`catalog`, `normalization_record`) |
| `data/hms/SST.met`, `SST.control` | the study author | `export-event` (`meteorologic_model`, `control_specification`) |
| `<output root>/catalog/reports/` | `build-catalog` | people |
| `<output root>/prepare/six-storm.prepared.npz`, `prepare-summary.json` | `prepare` | `sample-events` |
| `<output root>/recipes/<run>/` (`recipe.json` and its Parquet members) | `sample-events` | `export-event`, the post-processor |
| `<output root>/recipes/<run>-manifests/realization-<r>.events.parquet` / `.csv` | `sample-events` | the post-processor, fema-ffrd readers |
| `<output root>/events/{ENV::CC_EVENT_NUMBER}/` (six-storm: event manifests) | `export-event` | the post-processor |
| `<output root>/events/hec/{ENV::CC_EVENT_NUMBER}/` (shg-storms: `storms-csv/`, `hms-grid/`, `hms-met/`, `dss-precipitation/` with temperature, `netcdf/`; `hms-bias-grid/` for a catalog normalized for HEC-HMS) | `export-event` | `hms-runner` (`storms.csv`, the `.grid`, `.met`, `.control`, DSS and the bias grid), RainyDay (the NetCDF days) |
| `<output root>/events/mirror/{ENV::CC_EVENT_NUMBER}/` (shg-storms: `dss-precipitation/` with temperature, `netcdf/`, from the signed mirror) | `export-event` (`aorc_chunk_source: archive`, `aorc_source: signed-mirror`) | the receipt (compared with the cache route) |
| bucket `aorc-mirror`, `1980.zarr/<key>` (the loop's stand-in for a credentialed AORC mirror) | the seeder | `export-event` through `S3ObjectSource` (signed requests) |
| `<output root>/domain/<name>.transposition-domains.geojson`, `<name>.domain-run.json` (slam-fixture) | `build-domain` with `domain_method: slam` | people; a later scan-geometry `build-domain` as its `transposition_domain` (one feature) |
| `<output root>/catalog-realizations/` | `resample-catalog` | the post-processor |
| `<key>.checkpoint.json` beside each action's first output | every action | the action itself (skip on rerun) |

Event-scoped outputs carry `{ENV::CC_EVENT_NUMBER}` in their keys, so parallel events never write the same key
(STD-OPS-005). The CC store holds the payloads at `cc-store/cc_store/<payload id>/payload`.

## Data sources per action

| Action | Inputs (name: path keys) | Outputs (name: path keys) |
|---|---|---|
| `build-domain` | `transposition_domain: default`, `watershed: default` | `domain: geometry, sampling_map` |
| `build-catalog` | `domain: geometry, sampling_map` (aorc-archive) or `stormhub_events: default`; `watershed`, `transposition_domain` (with `stac`) | `catalog: default, reports, forced_storms, aorc_cache` (directory), `stac` (directory) |
| `prepare` | `catalog`, `watershed`, `transposition_domain`, optional `normal_grid` | `prepared: default, summary`; with `normal_grid` `normalized_catalog: default, record` |
| `sample-events` | `catalog`, `watershed`, `transposition_domain`, optional `prepared`, `seeds` | `recipe: default`, optional `event_manifest: default` |
| `export-event` | `recipe: default` (directory), `catalog: default`; per format `watershed` (`storms-csv`, `hms-met`: the anchor of the storm centres), `meteorologic_model`, `control_specification`, `domain: geometry, sampling_map`, `aorc_cache` (directory), `sub_basin_hyetographs`; for a normalized catalog `normalization_record`, `normal_grid`, `watershed`, `transposition_domain`, `source_catalog`; for `stac-item` `catalog_stac` (directory) | `event_products: default` (directory) |
| `resample-catalog` | `catalog`, optional `seeds` | `catalog_realizations: default` (directory) |

A directory output is published with an index `.files.json` (relative path, size, SHA-256 of each file); the next
action reads the index and every file it lists, checking each digest, so no action lists a store prefix.

## How the jobs chain

```
seed-generator ─▶ build-domain ─▶ build-catalog ─▶ prepare ─▶ sample-events ─▶ export-event ─▶ hms-runner
                                                       └─────▶ resample-catalog                    (per CC event)
```

Each arrow is a `depends-on` between compute manifests of one event: the downstream manifest declares the upstream
output key as an input data source. `seed-generator` writes `seeds.json`; `sample-events` reads it with
`seed_source: seeds-json`, one job per CC event writing that event's one recipe row
(`manifests/compute/local-loop-cc.compute.json`); `master_seed` runs one whole-run job.
`hms-runner` reads a data source named `storms` holding `storms.csv` rows (`event_number, storm_path, x, y,
storm_type, storm_date, basin_path`), which `export-event` writes with `stochastics.exports.storms_csv`
(HYDRO-2362). `hms-runner` 6ebfd39 (`SSTTable`) keeps only rows of exactly seven columns, so the event weight and
multiplier travel in `storms.weights.csv` beside it (owner decision, 2026-10-22).

Every manifest of a multi-manifest event must take part in a `depends-on` edge: cloudcompute 523cd82
(`Event.SortManifests`) keeps only manifests that appear in the dependency graph, and a manifest left out becomes
an empty one that makes cccli panic (`assignment to entry in nil map`). The local loop therefore makes
`resample-catalog` depend on `prepare`.

## Retries, idempotence and cleanup

- Exit codes drive retries: 4 (transient: store or network) and 5 (resources) are retryable; 1, 2, 3, 6 and 7
  are not. The manifests set `retry_attempts`; the local plugin manifest sets 0 so failures stay visible.
- A retry is idempotent: each action's run key is a SHA-256 of its attributes (without the worker count, the
  memory budget and the AORC download settings, which do not change the outputs), input digests, output keys and the
  plugin and engine identities. A marker with the same run key and every listed object present skips the action;
  outputs are uploaded to `<key>.partial-<run key prefix>` and promoted before the marker is written, and a stale
  marker is deleted before any promotion. A retry inside the same container after a failed publish reuses the
  staged outputs instead of recomputing.
- Cleanup: `docker compose -f local-loop/docker-compose.yaml -p stochastics-local-loop down -v` removes the store
  (moto keeps everything in memory; MinIO's data is `local-loop/minio-data/`, git-ignored). A failed action leaves
  its work directory under `/tmp/stochastics-plugin` inside its container, which `cccli`'s Docker provider removes
  with the container; leftover `*.partial-*` objects of a failed publish are overwritten by the retry and may be
  deleted at any time.

## Running it

```
# 1. The plugin image (README), and cccli built in a Go container from cloudcompute-cli b7cca2a:
docker run --rm -v <cloudcompute-cli>:/ref:ro -v <out>:/out -e GOTOOLCHAIN=auto -e CGO_ENABLED=0 \
  golang:1.23-alpine sh -c "cp -r /ref/src /build && cd /build && go build -o /out/cccli ./cmd"
#    Bake it into an image: running the 128 MB binary from a Windows bind mount hangs while it pages in.
printf 'FROM alpine:3.20\nCOPY cccli /usr/local/bin/cccli\nENTRYPOINT ["cccli"]\n' > <out>/Dockerfile
docker build -t cccli:b7cca2a <out>

# 2. The store and the fixture:
docker compose -f local-loop/docker-compose.yaml -p stochastics-local-loop up -d s3
docker compose -f local-loop/docker-compose.yaml -p stochastics-local-loop run --rm seed

# 3. The event (cccli drives the Docker daemon through its socket):
docker run --rm -v //var/run/docker.sock:/var/run/docker.sock -v <repo>/manifests:/work/manifests:ro \
  -v <repo>/local-loop:/work/local-loop:ro --add-host host.docker.internal:host-gateway \
  --entrypoint sh cccli:b7cca2a -c "cccli -c /work/manifests/compute/local-loop.compute.json \
  -e /work/local-loop/local.env run --jobStore=/tmp/jobs.csv && cat /tmp/jobs.csv"

# 4. The receipt:
docker compose -f local-loop/docker-compose.yaml -p stochastics-local-loop run --rm \
  --entrypoint python seed /local-loop/list_store.py
```

## Receipt (2026-10-23, per-event sample-events, Mode 2, and the signed AORC mirror)

Image `stochastics-plugin:local` (`4fe5f06d3228`) built from commit `17ebb32` of branch `o3/plugin-round3` with
Stochastics `f44dccc` and rmc-numerics 2.3.0.dev1 (`Numerics.dll` SHA-256 `0820a509…05f2c1`, self-check ok, 44
engine modules); cccli built from cloudcompute-cli `b7cca2a`; store `motoserver/moto:5.0.28`; Docker Desktop on
Windows 11. The seeder put the shg-storms AORC chunk cache at `simulations/catalog/aorc-cache/`, the fixture's 1980
store into the mirror bucket `aorc-mirror`, the mode2 records under the `mode2-fixture` study and the twelve-event
`seeds.json` (numbered from 0) under both studies.

**The event loop** (`local-loop.compute.json`), compute `42c0a68b-cd54-4a8b-8112-9616c71ef947`, one event
(`CC_EVENT_NUMBER=1`), seven jobs, cccli exit 0, every job computed:

| Action | Status | Run key | Time |
|---|---|---|---|
| `sample-events` (shg-storms) | computed, 9 objects | `9e032adec215…` | 7.2 s |
| `prepare` | computed, 2 objects | `0f5ad26dfa0b…` | 5.6 s |
| `export-event` (shg-storms, signed mirror: `dss-precipitation` with temperature, `netcdf`) | computed, 4 objects | `f54fcca5a2b2…` | 2.7 s |
| `export-event` (shg-storms, published cache: `storms-csv`, `hms-grid`, `hms-met`, `dss-precipitation`, `netcdf`) | computed, 10 objects | `9c6a523ee7b1…` | 4.0 s |
| `resample-catalog` | computed, 4 objects | `412170c33eb2…` | 1.1 s |
| `sample-events` | computed, 12 objects | `b8c632fc3ec8…` | 6.2 s |
| `export-event` (event manifests) | computed, 5 objects | `726fad492f78…` | 1.3 s |

The mirror job logged `AORC source: signed mirror s3://aorc-mirror at http://host.docker.internal:9000 (us-east-1)
(credentials profile)`; its NetCDF days are byte-identical to the cache route's (`AORC.19800501.nc` `aa1d75ae…`,
`AORC.19800502.nc` `dfe43e6e…`). moto's signature checks are off in the loop (the CC and model-library profiles use
fixed keys that are not moto IAM keys); the tests verify every signature (`tests/test_aorc_source.py`).

**The per-event loop** (`local-loop-cc.compute.json`), compute `98867710-5d32-46b3-b0f0-19e072001db3`, twelve CC
events (0 to 11), 24 jobs, cccli exit 0, every job computed: each event wrote its one-row `cc-per-event` recipe at
`recipes/cc-run/events/<n>/` (storm-transposition) and `recipes/mode2-run/events/<n>/` (rainfall-frequency); every
job's seed-generator alignment was `aligned` (events numbered from 0). `local-loop/fan_in.py` then enumerated both
runs by key template and assembled them with the engine's fan-in:

| Run | Events | Absent | Sum of weights | Events fingerprint |
|---|---|---|---|---|
| storm-transposition (1 realization of 12) | 12 | none | 1.0 | `594cbcff31a5…` |
| rainfall-frequency (3 realizations of 4) | 12 | none | 3.0 (1 per realization) | `5a0e88d86fe1…` |

No event has routed responses in the loop, so each is a missing event in the table (`missing_events` 12); the
frequency-curve plugin supplies the responses.

Second runs (computes `75fb4cca-…` and `f1534ca6-…`, new payload identifiers): all 7 and all 24 jobs logged
"outputs of run … are complete" and skipped; cccli exit 0. The Windows `run-local` comparison of the earlier receipt
(round 3: equal run keys for all seven event-loop actions, 47 of 53 objects byte-identical, the DSS files differing
only by write times) was not repeated for this build.

## Receipt addendum (2026-10-23, the SLAM build-domain job)

Image `stochastics-plugin:local` (`a7526c7098b0`) built from commit `cbbf633` of branch `o3/plugin-build-domain` with
Stochastics `58fcd09` (o3/integration-5) and the `domain` extra; the seeder added the slam fixture under the
`slam-fixture` study. Event loop, compute `bc1c04ed-6ef5-4a75-b4f4-299001be7c56`, eight jobs, cccli exit 0, every job
computed:

| Action | Status | Run key | Time |
|---|---|---|---|
| `sample-events` (shg-storms) | computed, 9 objects | `33c054b41c99…` | 6.5 s |
| `prepare` | computed, 2 objects | `45cc9cda9a9e…` | 5.2 s |
| `export-event` (signed mirror) | computed, 4 objects | `9e2350217879…` | 3.3 s |
| `export-event` (published cache, HEC formats) | computed, 10 objects | `2736ff71fc33…` | 5.2 s |
| `build-domain` (`slam`, corrected, SIM 1.5 and 3) | computed, 2 objects | `d9053560a5a9…` | 19.5 s |
| `resample-catalog` | computed, 4 objects | `1006950e384e…` | 0.9 s |
| `sample-events` | computed, 12 objects | `d479cc798fc0…` | 5.4 s |
| `export-event` (event manifests) | computed, 5 objects | `c41e4f47dec8…` | 1.1 s |

The SLAM job read 24 days (eight seasons of three) through the seeded cache, drew two SIM domains with the bootstrap
stream `TranspositionDomain:Bootstrap` of seed 20261023 (PCG64) and wrote
`slam.transposition-domains.geojson` (`69afcd57…`, format `stochastics.domain.transposition-domain` 1.0) and
`slam.domain-run.json` (`d664582c…`). The same job run on Windows with `run-local` has the same run key and the same
run-metadata bytes; its GeoJSON holds the same features and metadata, and its bytes differ only in the final line
ending: the engine's `write_domain_geojson` writes the text with the platform's newline (CRLF on Windows). Second
run, compute `9a0562bf-59e4-4a82-a643-e6f24f0aa3cc`: all eight jobs skipped; cccli exit 0.

## Receipt addendum (2026-10-23, Stochastics 446d70e: LF domain files; domain selection)

Image `stochastics-plugin:local` (`94be181e7b4f`) built from commit `0e302cd` of branch `o3/plugin-domain-selection`
with Stochastics `446d70e` (o3/domain-newline). Event loop, compute `5fa4bea0-2e61-489e-ba23-2e54dfc3927f`: eight
jobs computed, cccli exit 0; rerun `ff829cbe-1eec-49ec-94de-ea1d5671e174`: all eight skipped. The SLAM job wrote
`slam.transposition-domains.geojson` `69afcd57…`, and the same job run on Windows with `run-local` now writes the
same bytes (LF on every platform) under the same run key (`e6ea581805b3…`). The scan-geometry step on a SLAM domain
(`transposition_domain_selection`) is not a loop job: its `stochastics archive geometry` probe reads the archive at an
`https` root, which the local store does not offer; `tests/test_domain_selection.py` runs it, and builds the chosen
domain's scan geometry with the engine on the slam fixture's cache.
