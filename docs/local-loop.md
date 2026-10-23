# The local cccli loop (HYDRO-4008)

The plugin runs locally exactly as it runs in cloud compute: `cccli` with its Docker provider reads a compute file,
writes one payload per compute manifest into the CC store, and starts the plugin image once per manifest in
dependency order; the plugin reads its payload through `cc-py-sdk` and its data from an S3 store. Locally the S3
store is a container on port 9000 of the host.

## Pieces

| File | Role |
|---|---|
| `local-loop/docker-compose.yaml` | The object store (`s3`: moto's S3 server, the default; `minio`: MinIO behind the `minio` profile) and the `seed` service (the plugin image running `seed_store.py`). |
| `local-loop/local.env` | Throwaway credentials, buckets and endpoints of the CC store (`CC_*`) and the model library store (`FFRD_*`). cccli reads it with `-e`; its parser refuses comment lines, so the file has none. |
| `local-loop/seed_store.py` | Creates the buckets `cc-store` and `ffrd-model-library` and uploads the six-storm and shg-storms fixtures (the directory inputs with their `.files.json` index); the shg-storms AORC chunk cache goes where `build-catalog` publishes its cache, which the loop cannot run without the AORC archive. |
| `local-loop/list_store.py` | Lists every model-library object with its size and SHA-256: the run receipt. |
| `manifests/plugin/stochastics-plugin.local.json` | The plugin manifest: image `stochastics-plugin:local`, endpoints `http://host.docker.internal:9000`, `CC_ROOT=/cc_store`, credentials resolved by cccli's `env` secrets manager. |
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
| `<output root>/catalog/<name>.catalog-forced.json` | `build-catalog` with `forced_dates` (`catalog/forced_storms`) | people; the rate calibrator once Stochastics reads it |
| `<output root>/prepare/<name>.pyhcatlg`, `<name>.isopercentile.json` | `prepare` with a `normal_grid` (`normalized_catalog/default`, `/record`) | `sample-events` (the blob), `export-event` (`catalog`, `normalization_record`) |
| `data/hms/SST.met`, `SST.control` | the study author | `export-event` (`meteorologic_model`, `control_specification`) |
| `<output root>/catalog/reports/` | `build-catalog` | people |
| `<output root>/prepare/six-storm.prepared.npz`, `prepare-summary.json` | `prepare` | `sample-events` |
| `<output root>/recipes/<run>/` (`recipe.json` and its Parquet members) | `sample-events` | `export-event`, the post-processor |
| `<output root>/recipes/<run>-manifests/realization-<r>.events.parquet` / `.csv` | `sample-events` | the post-processor, fema-ffrd readers |
| `<output root>/events/{ENV::CC_EVENT_NUMBER}/` (six-storm: event manifests) | `export-event` | the post-processor |
| `<output root>/events/hec/{ENV::CC_EVENT_NUMBER}/` (shg-storms: `storms-csv/`, `hms-grid/`, `hms-met/`, `dss-precipitation/` with temperature, `netcdf/`; `hms-bias-grid/` for a catalog normalized for HEC-HMS) | `export-event` | `hms-runner` (`storms.csv`, the `.grid`, `.met`, `.control`, DSS and the bias grid), RainyDay (the NetCDF days) |
| `<output root>/catalog-realizations/` | `resample-catalog` | the post-processor |
| `<key>.checkpoint.json` beside each action's first output | every action | the action itself (skip on rerun) |

Event-scoped outputs carry `{ENV::CC_EVENT_NUMBER}` in their keys, so parallel events never write the same key
(STD-OPS-005). The CC store holds the payloads at `cc-store/cc_store/<payload id>/payload`.

## Data sources per action

| Action | Inputs (name: path keys) | Outputs (name: path keys) |
|---|---|---|
| `build-domain` | `transposition_domain: default`, `watershed: default` | `domain: geometry, sampling_map` |
| `build-catalog` | `domain: geometry, sampling_map` (aorc-archive) or `stormhub_events: default` | `catalog: default, reports, forced_storms, aorc_cache` (directory) |
| `prepare` | `catalog`, `watershed`, `transposition_domain`, optional `normal_grid` | `prepared: default, summary`; with `normal_grid` `normalized_catalog: default, record` |
| `sample-events` | `catalog`, `watershed`, `transposition_domain`, optional `prepared`, `seeds` | `recipe: default`, optional `event_manifest: default` |
| `export-event` | `recipe: default` (directory), `catalog: default`; per format `meteorologic_model`, `control_specification`, `domain: geometry, sampling_map`, `aorc_cache` (directory), `sub_basin_hyetographs`; for a normalized catalog `normalization_record`, `normal_grid`, `watershed`, `transposition_domain`, `source_catalog` | `event_products: default` (directory) |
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
`seed_source: seeds-json` once the `cc-per-event` generator exists (HYDRO-1334; until then `master_seed`).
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

## Receipt (2026-10-22, cached-chunk DSS route with temperature)

Image `stochastics-plugin:local` (`2a6688325ef0`) built from commit `86c9bc9` of branch `o3/plugin-round2` with
Stochastics `5d07dc2` and rmc-numerics 2.3.0.dev1 (`Numerics.dll` SHA-256 `0820a509…05f2c1`); cccli built from
cloudcompute-cli `b7cca2a` (cloudcompute `523cd82`, cc-go-sdk `16e5039`); store `motoserver/moto:5.0.28`; Docker
Desktop 29.3.1 on Windows 11. The seeder put the shg-storms AORC chunk cache (precipitation and 2-m temperature,
131 files) at `simulations/catalog/aorc-cache/`, the key `build-catalog` publishes its cache under, and the HEC
export job declares it as `aorc_cache` with the default `aorc_chunk_source: cache-input` and
`dss_include_temperature: true`.

First run, compute `eb4935f9-0a4e-4804-a413-9033865217f6`, one event (`CC_EVENT_NUMBER=1`), six jobs in dependency
order, cccli exit 0, every job finished:

| Action | Status | Run key | Time |
|---|---|---|---|
| `prepare` | computed, 2 objects | `2f4a7c9da6d6…` | 16.8 s |
| `sample-events` (shg-storms) | computed, 9 objects | `fc40227e4530…` | 18.7 s |
| `resample-catalog` | computed, 4 objects | `c8e337c64291…` | 3.4 s |
| `export-event` (shg-storms: `storms-csv`, `hms-grid`, `hms-met`, `dss-precipitation` with temperature, `netcdf`) | computed, 10 objects | `8fe81840801c…` | 23.0 s |
| `sample-events` | computed, 12 objects | `13c1802e0766…` | 22.0 s |
| `export-event` (event manifests) | computed, 5 objects | `4db716d27384…` | 4.0 s |

The plugin sized itself at 1 worker in every container (cgroup v1). The HEC export of event 1 ran HEC-HMS at the
storm's own date (`.control` start `1980-05-01T20:00:00`, time shift 0 minutes) and wrote `storms-csv/storms.csv`
(`98c4860d…`), `storms.weights.csv`, `storms.crs.json`, `hms-grid/shg.grid` (`1ff5bc3b…`), `hms-met/SST.met`
(`235789a1…`) and `SST.control` (`46cc77ed…`), `dss-precipitation/19800501_6hr_st1_r003.dss` (12 records: 6
precipitation, 6 temperature) and `netcdf/AORC.19800501.nc` (`aa1d75ae…`) and `AORC.19800502.nc` (`dfe43e6e…`).

The same six manifests run on Windows with `run-local` (each manifest's payload, `CC_EVENT_NUMBER=1`) give equal run
keys for all six actions, and 45 of the 48 output objects are byte-identical. The three others are the DSS file and,
through its digest, the export's `.files.json` and marker: HEC-DSS records its write times in the file (Stochastics
finding F3). Its 12 records are equal on both platforms: pathnames, lower-left cell, maximum and mean, and every
cell bit for bit.

Second run, compute `5b1aa2a6-177a-4133-a285-6b815d165771`, new payload identifiers and the same manifests: all six
jobs logged "outputs of run … are complete" and skipped; cccli exit 0.
