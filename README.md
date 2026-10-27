# stochastics-plugin

Repository class: **Plugin** (cc-standards §1.1).

The USACE cloud-compute plugin for stochastic rainfall forcing: a thin `cc-py-sdk` wrapper around the
Stochastics package (`stochastics`, distribution `hydrostochastics`; repository `USACE-RMC/Stochastics`). Its actions build a transposition domain, build a storm catalog, prepare
placements and weights, make every sampling decision of a run as an event recipe, export one event's runner
inputs, resample catalogs for knowledge uncertainty, and fan a run in: `assemble-frequency` assembles the
frequency curves of a run from its recipes and the responses routed from them. It replaces `storm-cloud-plugin`,
`hms-mutator-plugin` and `slam-plugin`. Every computation is a Stochastics call; nothing scientific is implemented
here.

Status: alpha. User guide, one page per action and how they chain: [docs/guide/index.md](docs/guide/index.md). Stubs: [docs/stubs.md](docs/stubs.md). Local loop: [docs/local-loop.md](docs/local-loop.md).
Mode 2 input contract: [docs/design/mode2-input-contract.md](docs/design/mode2-input-contract.md). Storm-transposition input
contract (every design and generator): [docs/design/storm-transposition-input-contract.md](docs/design/storm-transposition-input-contract.md).
Fan-in input contract: [docs/design/assemble-frequency-input-contract.md](docs/design/assemble-frequency-input-contract.md).
Mode 1 input contract: [docs/design/mode1-input-contract.md](docs/design/mode1-input-contract.md). Secondary sources:
[docs/design/secondaries-input-contract.md](docs/design/secondaries-input-contract.md). Date-index chains (and their
gage export): [docs/design/chain-input-contract.md](docs/design/chain-input-contract.md).

## Runtime

- Python 3.12 on `python:3.12-slim` (Linux), with the **.NET 10 runtime** (RMC.Numerics through `rmc-numerics`).
- `hydrostochastics` 0.2.0 from Stochastics commit `0f7ae676a17bc7c36761b7659f538ee15aa2ec00` (staged by `scripts/stage_stochastics.py`, recorded
  in the image as `/opt/stochastics-plugin/STOCHASTICS_COMMIT`) until 0.3.0 is released, with the `archive`,
  `catalogs`, `domain`, `geo` and `netcdf` extras (`hecdss` for DSS, `netCDF4` for the RainyDay archive); `rmc-numerics`
  2.3.0.dev3 (the interim Numerics build); `cc-py-sdk` at commit `05aa719`; transitive pins in
  `constraints/linux-py312.txt`.
- Image: `ghcr.io/usace-cloud-compute/stochastics-plugin:<version>` (local: `stochastics-plugin:local`); it runs as
  the non-root user `stochastics` and writes only below `/tmp`. Plugin manifests: `manifests/plugin/`; compute
  manifests: `manifests/compute/`.
- Network egress: the payload's S3 stores; `build-domain` and `build-catalog` also read the AORC archive at
  `archive_base_url` (the public NOAA bucket by default), or, with `aorc_source: signed-mirror`, a credentialed
  mirror bucket (signed requests; the `AORC` credentials profile or the job role). `export-event` reads the chunk
  cache `build-catalog` published, and the archive (anonymous or the mirror) only with the fallback
  `aorc_chunk_source: archive`.
- Scaling: a cloud-compute run decides once in its planner (`sample-events` with `recipe_slices`) and fans out one
  CC event job per job of the plan; the actions are single-process except the archive commands of `build-domain` and
  `build-catalog`, whose worker count comes from the cgroup limits (`worker_count`, `CC_NUM_WORKERS` override).
  The compute environment of the manifests (2 vCPU, 8 GiB) is a placeholder until measured (STD-PLG-030).

## Actions

Run in payload order; every action is validated against its JSON Schema (`stochastics-plugin schema <action>`)
before any action runs. Set each action's `type` to its name (see the SDK note below).

| Action | Engine calls | Inputs | Outputs |
|---|---|---|---|
| `build-domain` | `scan-geometry`: `stochastics archive geometry`, `sampling-map`; `slam`: `stochastics.domain.build_transposition_domains` over the AORC record (the chunk cache or the archive, `export_rainyday_archive`), `write_domain_geojson` | `watershed` (GeoJSON); `transposition_domain` (scan-geometry: a GeoJSON polygon, or a SLAM domain file with `transposition_domain_selection`); optional `aorc_cache` (slam) | `domain/geometry`, `domain/sampling_map` (directories); slam: `domain/transposition_domains` (GeoJSON, `stochastics.domain.transposition-domain` 1.0), `domain/run_metadata` |
| `build-catalog` | `stochastics archive fetch` (or `StoreFetcher` with `S3ObjectSource` for the signed mirror), `stats`, `rank`, `catalog` (with `--forced-dates`); `TemperatureExtractor.required_chunks` and `StoreFetcher` for temperature chunks; `stochastics.exports.stac.write_storm_catalog`; or `read_stormhub_catalog` and `write_catalog_blob` | `domain` (aorc-archive) or `stormhub_events` (zip); `watershed`, `transposition_domain` (longitude-latitude GeoJSON, for `stac`) | `catalog/default` (blob), `catalog/reports`, `catalog/forced_storms` (the forced-storms record), `catalog/aorc_cache` (the chunk cache, published once), `catalog/stac` (the stormhub STAC tree) |
| `prepare` | optional `read_normal_grid` and `normalize_catalog` (isopercentile); `rasterize`, `valid_placements`, `ResponseKernels`, the design's `prepare`, `save_prepared`; `write_catalog_blob` | `catalog`, `watershed`, `transposition_domain`, optional `normal_grid` | `prepared/default` (cache), `prepared/summary`, `normalized_catalog/default` and `/record` |
| `sample-events` | `generate_sst_fixed_quota` (Uniform, EnumeratedDepth and Parametric designs), `generate_sst_iid`, `generate_sst_annual_maxima`, `generate_sst_parent_events` (`transposition_generator`; `poisson_year_counts` for `synthetic_years`), `generate_rainfall_frequency` (Mode 2), `generate_volume_frequency` (Mode 1, with `prepare_hydrograph_patterns`), `add_secondaries` (both frequency families), `generate_continuous_met` or `generate_inflow_record_events` (chains, `read_csv_record`); `write_recipe`, `to_event_manifest`, `write_slices` | storm-transposition: `catalog`, `watershed`, `transposition_domain`, optional `prepared`; rainfall-frequency: `frequency_curve`, `storm_patterns` or `pattern_summary` + `forcing_units`, optional `random_slots`, `level_grids`; volume-frequency: `frequency_curve`, `hydrograph_patterns` or `pattern_summary` + `forcing_units`, optional `random_slots`; secondaries: `secondary_patterns`, `secondary_record`; chains: `record` | `recipe` (directory), optional `event_manifest` (storm-transposition), optional `recipe_slices` (directory: the slice index and slices of a cloud-compute run) |
| `export-event` | `read_recipe` (or `read_slice_index` and `read_job` of a planned run), `to_event_manifest`, `write_event_manifest`; `stochastics.exports` (`storms_csv`, `hms_grid`, `hms_met`, `dss`, `rainyday`, `stac`), `StormExtractor`, `TemperatureExtractor`; `stochastics.normalization` for a normalized catalog; `chain-gages`: `stochastics.apply.chains.gather_chain`, `write_gage_series` and `write_flow_series`; `volume-hydrograph`: `stochastics.apply.hydrograph.write_volume_event`, `stochastics.apply.secondaries` and `write_flow_series`; both with `stochastics.exports.hms_gage` | `recipe`, `catalog` (`record` for `chain-gages`, `hydrograph_patterns`, `secondary_patterns` and `record` for `volume-hydrograph`, neither with a catalog); per format `meteorologic_model`, `control_specification`, `domain`, `aorc_cache` (the published cache), `sub_basin_hyetographs`, `normalization_record`, `normal_grid`, `source_catalog`, `watershed`, `transposition_domain`, `catalog_stac` (the `catalog/stac` tree) | `event_products` (directory; `stac-item/` holds the event's checksummed STAC item) |
| `resample-catalog` | `StormCatalogSource`, `draw_knowledge`, `realization_table`, `chain_table` | `catalog` | `catalog_realizations` (directory) |
| `assemble-frequency` | `read_recipe`, `read_responses`, `EventTable.from_recipe`; `measures` (`StratifiedAnnual`, `PoissonEvents`, `AnnualMaximum`), `assemble`, `curves_table`, `metadata_for`, `write_frequency_curves`; optional `beta_limits_at_erl`; `kish_effective_sample_size` | `recipe` (the whole run, or the planner's recipe of a cloud-compute run); `responses` / `event_responses` (`stochastics.responses` 1.0) or hms-runner's `peaks` / `event_peaks` (one duration, `peak_duration_steps`), the `event_*` inputs per event job (key templates); optional `slice_index`, `job_statuses`, `poisson_year_counts` | `frequency_curves` (directory: results 1.3 curves, Beta artifacts, diagnostics) |

HEC-HMS runs each event at its storm's own date with no time shift (`control_start_rule: storm-start`); the `.grid`
time is the required `grid_modified_time`. Isopercentile normalization, forced storm dates and the cached-chunk DSS
route, STAC metadata and the signed AORC mirror are described in [docs/stubs.md](docs/stubs.md);
`payloads/isopercentile.payload.json`, `payloads/hec-exports.payload.json` and `payloads/catalog-stac.payload.json`
are worked examples. Under isopercentile normalization the normal grid must cover the transposition domain and
every cell a placement moves a storm's footprint to: it is read with a margin of the storms' reach beyond the
catalog grid (`normal_grid_margin_cells`, default derived from the placements), and with
`normalization_outside_grid: refuse` (the default) only a cell moved off that normal grid is refused.

Every attribute (name, type, default, whether required) is in the schemas under `src/stochastics_plugin/schemas/`.
Compute manifests carry attributes as strings; the plugin parses them into the declared types (JSON for objects
and arrays). Every action also accepts `worker_count` and `memory_per_worker_megabytes`.

## Outputs, checkpoints and exit codes

Each action run is keyed by a SHA-256 over its validated attributes, its input digests, its output keys and the
plugin, Stochastics and Numerics identities. Outputs are uploaded to temporary keys, promoted to their final keys,
and the marker `<first output key>.checkpoint.json` is written last; a rerun with the same key skips, and a rerun
after a failed publish reuses the outputs staged in its work directory. Directory outputs carry an index
`.files.json`, which the next action reads instead of listing the store. Exit codes: 0 ok, 1 internal,
2 configuration (stubs included), 3 input, 4 transient (retryable), 5 resources (retryable after resizing),
6 numerical, 7 licence (`src/stochastics_plugin/exit_codes.py`). A failure ends with one terminal `ERROR` record on
standard error naming the failure class, the data source and the exit code.

The job's credentials need `s3:ListBucket` on each store's bucket besides `s3:GetObject`, `s3:PutObject` and
`s3:DeleteObject` on its keys. Without `s3:ListBucket`, S3 answers a request for a missing object with 403
AccessDenied instead of 404: the first run of an action finds no marker by a refusal (exit 2), and an absent
optional input reads as a credentials error instead of being skipped.

## Environment variables

| Variable | Meaning |
|---|---|
| `CC_PAYLOAD_ID`, `CC_MANIFEST_ID`, `CC_ROOT`, `CC_EVENT_NUMBER` | Set by the platform and read by the SDK; the identifiers appear in every log line. |
| `CC_AWS_*`, `<PROFILE>_AWS_*` | The CC store and each payload store profile (credentials through the manifest's `credentials` block). |
| `CC_LOGGING_LEVEL` | Log level (default `INFO`). |
| `CC_NUM_WORKERS` | Worker count override, below the payload's `worker_count` and above the cgroup sizing. |
| `AORC_AWS_ACCESS_KEY_ID`, `AORC_AWS_SECRET_ACCESS_KEY`, `AORC_AWS_SESSION_TOKEN` | The optional `AORC` credentials profile of a signed AORC mirror (`aorc_source: signed-mirror`); without them the job role's credentials (boto3's default chain) sign the requests. Never logged or hashed. |
| `AORC_AWS_S3_BUCKET` (or `AORC_S3_BASE_URL`), `AORC_S3_PREFIX`, `AORC_AWS_DEFAULT_REGION`, `AORC_AWS_ENDPOINT`, `AORC_S3_ALLOW_HTTP` | The mirror's bucket, key prefix, signing region, endpoint, and permission to use a plain-http endpoint (local emulators only). |

## Development

The development environment needs the .NET 10 runtime, a Stochastics checkout and an RMC.Numerics checkout whose
`python/rmc-numerics` has `Numerics.dll` staged:

```
python scripts/stage_stochastics.py --repository <Stochastics checkout> --commit 446d70e
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -e <Numerics checkout>/python/rmc-numerics
.venv/Scripts/python -m pip install "./build/stochastics-src[archive,catalogs,domain,geo,netcdf]"
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/python -m ruff check src tests scripts
.venv/Scripts/python -m pytest
docker build --build-context rmcnumerics=<Numerics checkout>/python/rmc-numerics \
             --build-context stochastics=build/stochastics-src -t stochastics-plugin:local .
docker run --rm stochastics-plugin:local --self-check
docker build --build-context rmcnumerics=<Numerics checkout>/python/rmc-numerics \
             --build-context stochastics=build/stochastics-src --target test -t stochastics-plugin:test .
docker run --rm stochastics-plugin:test
python scripts/freeze_constraints.py      # after a dependency change (builder stage)
```

The test suite includes two documentation gates: `tests/test_docstrings.py` (numpydoc docstrings on every public
object) and `tests/test_public_labels.py` (no internal labels, private paths or working records in tracked text).
Both read the source tree, so the test image, which holds no checkout and no numpydoc, skips them.

`stochastics-plugin run-local --payload payloads/chain.payload.json --store-root
<dir>` runs a payload against local directories (one folder per store); `stochastics-plugin validate <payload>`
validates payload files; `stochastics-plugin --self-check` is the container smoke test (identities, the loaded
`Numerics.dll` SHA-256, engine imports, every sample payload).

SDK behaviour the plugin works around (cc-py-sdk 05aa719): `PluginManager` sets `Action.name` to a data-source
name while substituting the templates of an action that declares its own data sources, so the plugin dispatches on
`Action.type`; an `{ENV::NAME}` template whose variable is unset raises `AttributeError`, reported here as exit
code 2; each data store built prints one line to standard output.

Licence: 0BSD.
