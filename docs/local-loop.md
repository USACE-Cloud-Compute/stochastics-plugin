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
| `export-event` | `recipe: default` (directory), `catalog: default`; per format `meteorologic_model`, `control_specification`, `domain: geometry, sampling_map`, `aorc_cache` (directory), `sub_basin_hyetographs`; for a normalized catalog `normalization_record`, `normal_grid`, `watershed`, `transposition_domain`, `source_catalog`; for `stac-item` `catalog_stac` (directory) | `event_products: default` (directory) |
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
- A retry is idempotent: each action's run key is a SHA-256 of its attributes, input digests, output keys and the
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

## Receipt (2026-10-23, the signed AORC mirror beside the cached-chunk route)

Image `stochastics-plugin:local` (`17e725346e10`) built from the code of commit `4b3a2ce` (branch `o3/plugin-round3`) with
Stochastics `3fd72fb` and rmc-numerics 2.3.0.dev1 (`Numerics.dll` SHA-256 `0820a509…05f2c1`, self-check ok); cccli built
from cloudcompute-cli `b7cca2a` (cloudcompute `523cd82`, cc-go-sdk `16e5039`); store `motoserver/moto:5.0.28`;
Docker Desktop on Windows 11. The seeder put the shg-storms AORC chunk cache (131 files) at
`simulations/catalog/aorc-cache/`, the key `build-catalog` publishes its cache under, and the fixture's 1980 store
(129 objects) into the bucket `aorc-mirror`. Seven compute manifests: the six of the earlier receipt and
`export-event-mirror.json`, the same event's DSS (with temperature) and NetCDF days from AORC chunks read through
the archive fallback (`aorc_chunk_source: archive`) with `aorc_source: signed-mirror`. Its credentials came from the
`AORC` profile (`AORC_AWS_ACCESS_KEY_ID` and `AORC_AWS_SECRET_ACCESS_KEY` resolved by cccli's secrets manager), its
location from `AORC_AWS_S3_BUCKET`, `AORC_AWS_ENDPOINT` and `AORC_S3_ALLOW_HTTP=true`. moto's S3 server accepts any
signature here (its signature checks are off, since the CC and model-library profiles use fixed keys that are not
moto IAM keys); the plugin signed every mirror request, and the Windows and Linux tests check each signature with a
server that recomputes it (`tests/test_aorc_source.py`).

First run, compute `ed6fedf0-8eda-44c3-b463-6f1a291916af`, one event (`CC_EVENT_NUMBER=1`), seven jobs in
dependency order, cccli exit 0, every job finished:

| Action | Status | Run key | Time |
|---|---|---|---|
| `sample-events` (shg-storms) | computed, 9 objects | `a69e097c7b9f…` | 7.2 s |
| `prepare` | computed, 2 objects | `41837eb54e2f…` | 5.8 s |
| `export-event` (shg-storms, signed mirror: `dss-precipitation` with temperature, `netcdf`) | computed, 4 objects | `1e43f485bfe7…` | 2.5 s |
| `export-event` (shg-storms, published cache: `storms-csv`, `hms-grid`, `hms-met`, `dss-precipitation` with temperature, `netcdf`) | computed, 10 objects | `c78dce5ff77f…` | 3.4 s |
| `resample-catalog` | computed, 4 objects | `94bad66e66b4…` | 1.2 s |
| `sample-events` | computed, 12 objects | `fef4cef02175…` | 6.9 s |
| `export-event` (event manifests) | computed, 5 objects | `6cdc15a66fe5…` | 1.2 s |

The mirror job logged `AORC source: signed mirror s3://aorc-mirror at http://host.docker.internal:9000 (us-east-1)
(credentials profile)`, fetched 18 precipitation chunks and 8 temperature chunks from the mirror, and wrote
`dss-precipitation/19800501_6hr_st1_r003.dss` and `netcdf/AORC.19800501.nc` (`aa1d75ae…`) and `AORC.19800502.nc`
(`dfe43e6e…`): the NetCDF days are byte-identical to the cache route's, and the DSS file's 12 records (6
precipitation, 6 temperature) equal the cache route's bit for bit (read back with hecdss in the image; the files
differ only by HEC-DSS write times). No log line holds the mirror's secret. The cache-route export ran HEC-HMS at the
storm's own date as before (`storms.csv` `98c4860d…`, `shg.grid` `1ff5bc3b…`, `SST.met` `235789a1…`, `SST.control`
`46cc77ed…`).

The same seven manifests run on Windows with `run-local` (each manifest's payload, `CC_EVENT_NUMBER=1`, the mirror job
reading the same moto bucket at `http://localhost:9000`) give equal run keys for all seven actions, and 47 of the 53
output objects are byte-identical; the six others are the two DSS files and, through their digests, their exports'
`.files.json` and markers (HEC-DSS write times, Stochastics finding F3). The mirror job's run key is also the run key
of the anonymous route of the same request: `aorc_source` is not part of the run identity (tested:
`test_export_event_reads_the_signed_mirror_with_the_anonymous_run_key`, where the mirror run of a request computed
anonymously skips on its checkpoint).

Second run, compute `6a8ac6b1-03ab-4e52-b7ca-2d4d1e2ce8bc`, new payload identifiers and the same manifests: all seven
jobs logged "outputs of run … are complete" and skipped (the mirror job read nothing); cccli exit 0.
