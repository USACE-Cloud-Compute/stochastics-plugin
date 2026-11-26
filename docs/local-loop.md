# The local cccli loop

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
| `local-loop/fan_in.py` | After the planned loop: reads the planner's recipe (through its `.files.json` index, without its event rows) and the slice index, and lists every event job with its rows and its slice: what `assemble-frequency` joins for a planned run. |
| `manifests/compute/local-loop-plan.compute.json` | The planned compute: cccli's `array` generator, CC events 1 to 6, each running `sample-events-plan.json` (the shg-storms planner: the whole recipe and its `recipe_slices`, four rows per slice; the first event computes it, the later ones find its outputs complete and skip) and `export-event-slices.json` (the event job's HEC files from its own slice). |
| `manifests/compute/build-domain-slam.json` | The SLAM build-domain job of the event loop: `domain_method: slam` on the slam fixture (eight synthetic seasons, `aorc_chunk_source: cache-input`), SIM domains at 1.5 and 3 times the watershed's area, `domain_bootstrap_seed` 20261023. It depends on `prepare.json` only because cloudcompute keeps only manifests that take part in a `depends-on` edge. |
| `local-loop/list_store.py` | Lists every model-library object with its size and SHA-256: the run receipt. |
| `manifests/plugin/stochastics-plugin.local.json` | The plugin manifest: image `stochastics-plugin:local`, endpoints `http://host.docker.internal:9000`, `CC_ROOT=/cc_store`, credentials resolved by cccli's `env` secrets manager, and the optional `AORC` profile (keys as credentials; bucket, region, endpoint and `AORC_S3_ALLOW_HTTP` as environment). |
| `manifests/compute/*.json` | One compute manifest per action (cccli's `depends-on` beside the schema). |
| `manifests/compute/local-loop.compute.json` | The compute file: Docker provider, the plugin manifest, the event's manifests, the secrets map. |

MinIO is the reference store of the cloud-compute examples, but its images cannot always be pulled from Docker
Hub (`pull access denied for minio/minio`), so the default store is moto's S3 server (`motoserver/moto:5.0.28`),
which speaks the same API on the same host port; nothing else changes. Set `MINIO_IMAGE` and use `--profile minio` where MinIO is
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
| `sample-events` | `catalog`, `watershed`, `transposition_domain`, optional `prepared` | `recipe: default`, optional `event_manifest: default`, `recipe_slices: default` (directory) |
| `export-event` | `recipe: default` (directory) or `recipe_slices: recipe, slices`, `catalog: default`; per format `watershed` (`storms-csv`, `hms-met`: the anchor of the storm centres), `meteorologic_model`, `control_specification`, `domain: geometry, sampling_map`, `aorc_cache` (directory), `sub_basin_hyetographs`; for a normalized catalog `normalization_record`, `normal_grid`, `watershed`, `transposition_domain`, `source_catalog`; for `stac-item` `catalog_stac` (directory) | `event_products: default` (directory) |
| `resample-catalog` | `catalog` | `catalog_realizations: default` (directory) |

A directory output is published with an index `.files.json` (relative path, size, SHA-256 of each file); the next
action reads the index and every file it lists, checking each digest, so no action lists a store prefix.

## How the jobs chain

```
build-domain ─▶ build-catalog ─▶ prepare ─▶ sample-events ─▶ export-event ─▶ hms-runner
                                     └─────▶ resample-catalog   (planner)        (per CC event)
```

Each arrow is a `depends-on` between compute manifests of one event: the downstream manifest declares the upstream
output key as an input data source. `sample-events` decides the whole run once from `master_seed`; with the
`recipe_slices` output it is the planner of a cloud-compute run, and each CC event's `export-event` reads its own
rows from the slices (`manifests/compute/local-loop-plan.compute.json`).
`hms-runner` reads a data source named `storms` holding `storms.csv` rows (`event_number, storm_path, x, y,
storm_type, storm_date, basin_path`), which `export-event` writes with `stochastics.exports.storms_csv`.
`hms-runner` 6ebfd39 (`SSTTable`) keeps only rows of exactly seven columns, so the event weight and multiplier
travel in `storms.weights.csv` beside it.

Every manifest of a multi-manifest event must take part in a `depends-on` edge: cloudcompute 523cd82
(`Event.SortManifests`) keeps only manifests that appear in the dependency graph, and a manifest left out becomes
an empty one that makes cccli panic (`assignment to entry in nil map`). The local loop therefore makes
`resample-catalog` depend on `prepare`.

## Retries, idempotence and cleanup

- Exit codes drive retries: 4 (transient: store or network) and 5 (resources) are retryable; 1, 2, 3, 6 and 7
  are not. The manifests set `retry_attempts`; the local plugin manifest sets 0 so failures stay visible.
- A retry is idempotent: each action's run key is a SHA-256 of its attributes (without the worker count, the
  memory budget and the AORC download settings, which do not change the outputs), input digests, output store names
  and keys, and the
  plugin and engine identities. A marker with the same run key, all declared outputs and verified object sizes
  and SHA-256 hashes skips the action. Missing, corrupt, duplicate or malformed output records trigger recomputation.
  Verification downloads each output to temporary disk and hashes it in blocks; a retry therefore reads output
  bytes and needs temporary space for the largest object. Storage failures retain their retry classification;
  outputs are uploaded to `<key>.partial-<run key prefix>` and promoted before the marker is written, and a stale
  marker is deleted before any promotion. A retry inside the same container after a failed publish reuses the
  staged outputs instead of recomputing only when their recorded file sizes and hashes still match.
  A damaged staging directory is recomputed. Duplicate output destinations are configuration errors before
  computation or publication.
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

## Historical event-loop receipt

The loop has been run with Docker Desktop on Windows, cccli built from cloudcompute-cli `b7cca2a`, the store
`motoserver/moto:5.0.28`, and an image whose self-check reported the interim `Numerics.dll` (SHA-256
`209e7dbd…f5d4e921`). The seeder puts the shg-storms AORC chunk cache at `simulations/catalog/aorc-cache/`, the
fixture's 1980 store into the mirror bucket `aorc-mirror`, the mode2 records under the `mode2-fixture` study, the slam
fixture under the `slam-fixture` study.

**The event loop** (`local-loop.compute.json`, one event, `CC_EVENT_NUMBER=1`): eight jobs, every one computed, cccli
exit 0.

| Action | Objects written |
|---|---|
| `sample-events` (shg-storms) | 9 |
| `prepare` | 2 |
| `export-event` (shg-storms, signed mirror: `dss-precipitation` with temperature, `netcdf`) | 4 |
| `export-event` (shg-storms, published cache: `storms-csv`, `hms-grid`, `hms-met`, `dss-precipitation`, `netcdf`) | 10 |
| `build-domain` (`slam`, corrected, SIM 1.5 and 3) | 2 |
| `resample-catalog` | 4 |
| `sample-events` | 12 |
| `export-event` (event manifests) | 5 |

- The mirror job logs `AORC source: signed mirror s3://aorc-mirror at http://host.docker.internal:9000 (us-east-1)
  (credentials profile)`, and its NetCDF days are byte-identical to the cache route's. moto's signature checks are
  off in the loop (the CC and model-library profiles use fixed keys that are not moto IAM keys); the tests verify
  every signature (`tests/test_aorc_source.py`).
- The SLAM job reads 24 days (eight seasons of three) through the seeded cache, draws two SIM domains with the
  bootstrap stream `TranspositionDomain:Bootstrap` of seed 20261023 (PCG64), and writes
  `slam.transposition-domains.geojson` (format `stochastics.domain.transposition-domain` 1.0) and
  `slam.domain-run.json`. The same job run on Windows with `run-local` has the same run key and writes the same bytes:
  the domain files are written with LF line endings on every platform.
- The scan-geometry step on a SLAM domain (`transposition_domain_selection`) is not a loop job: its
  `stochastics archive geometry` probe reads the archive at an `https` root, which the local store does not offer.
  `tests/test_domain_selection.py` runs it, and builds the chosen domain's scan geometry with the engine on the slam
  fixture's cache.

The receipt above predates the current source pin and is not current qualification or scientific acceptance.

## Planner qualification and limits

### Planner qualification run

The current concurrent planner was exercised with the locally patched
[cccli build](../tools/cccli/README.md), provider concurrency 2, on Windows Docker
Desktop and an independent Ubuntu 24.04 Docker daemon. Duplicate publishers of
the same run now use distinct temporary object keys. Local filesystem writes
also use unique staging names; Windows destination-reader sharing conflicts
receive a bounded retry (at most 150 ms), then propagate the original error.
These temporary identifiers do not enter run identities or scientific streams.

Each publisher also reads back its exact marker and every final object hash,
then rereads the marker. A competing publication returns retryable exit code4
instead of success with stale hashes. Native DSS container metadata may differ
between otherwise equivalent executions. This is a fail-closed completion check,
not a multi-object transaction or lease: a crash or competing writer can leave a
temporarily invalid marker, which normal checkpoint validation refuses and a
retry repairs. After detecting a conflict, the writer does not delete the current marker.
Local upload staging is cleaned on failure without masking the original error.

Clean runs, restart/retry, missing objects, same-size corruption, duplicate
completion records and directory republishing must retain separate receipts.
Check terminal container exit codes and overlapping start/end times, all seven
marker identities, and every listed size/hash. A submitted job count is not
proof of concurrent execution. Keep initial failures and the exact image/source
identity alongside passing runs.

The [pinned HMS consumer build](../tools/hms-runner/README.md) supports a separate
direct-versus-runner rehearsal. This bounded fixture and consumer evidence does
not close the original simultaneous-plugin-execution scope: accepted domain,
archive, all-design preparation, uncertainty, ownership and runtime prerequisites
remain binding. Local patches have not been adopted upstream. No AWS deployment
or publication is implied.

### Earlier diagnostic snapshot

The current planner and recipe-slice export were exercised on Docker Desktop on Windows with cccli `b7cca2a`,
cloudcompute `523cd82`, moto `5.0.28`, and Stochastics source `9f3ec9349cffdf91d1d63767894d8223ced55d90`.
The unchanged six-event `local-loop-plan.compute.json` fails in cccli with `fatal error: concurrent map writes`.
Provider `concurrency: 1` does not serialize its submission path: cccli's `RunParallel(10)` mutates shared
manifest maps in `WritePayload`. This is an upstream blocker; it is not a passing concurrent planner loop or
Linux-host qualification.

For bounded diagnosis, six copies of that compute file with `generator.start == generator.end` (1 through 6)
were submitted sequentially, each in a fresh cccli container. Their planner and export manifests are unchanged.
This exposed a plugin manifest defect: `export-event-slices.json` looked for its cache under `data/aorc-cache`,
but the seeder and `build-catalog` publish it under `{output_root}/catalog/aorc-cache`. The manifest now uses
that producer path, with a regression executing the shipped manifests. The corrected serial jobs produce
the planner recipe, slice index and six HEC exports. `local-loop/fan_in.py` reports the recipe fingerprint and
job-to-row mapping; it does not run an external hydrologic model or establish frequency correctness.

Do not use cccli's exit code alone as a success receipt: this pinned CLI can return zero after a plugin job
logs a terminal failure. Check job logs and the complete checkpoint output sizes and hashes. Retain first-run,
retry, corruption-repair, platform and installation receipts with each qualification run.

The direct-engine comparisons in `tests/test_fan_out.py` and the seven action suites establish adapter
equivalence. They do not accept preparation, SLAM, the weather/volume models, paid AWS scale, publication or
an external runner. Native Windows tests and Linux-container tests are separate evidence; a container on
Docker Desktop does not substitute for the required Linux-host cccli workflow.
