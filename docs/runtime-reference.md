# Plugin runtime and action reference

## Runtime

- Python 3.12 on `python:3.12-slim` (Linux), with the **.NET 10 runtime** (RMC.Numerics through `pynumerics`).
- `hydrostochastics` 0.2.0 from Stochastics commit `e03c57b2c04710adebc0403f99d7beabe9ff682e` (staged by `scripts/stage_stochastics.py`, recorded
  in the image as `/opt/stochastics-plugin/STOCHASTICS_COMMIT`) until 0.3.0 is released, with the `archive`,
  `catalogs`, `domain`, `geo` and `netcdf` extras (`hecdss` for DSS, `netCDF4` for the RainyDay archive); `pynumerics`
  2.3.0; `cc-py-sdk` at commit `05aa719`; transitive pins in
  `constraints/linux-py312.txt`.
- Image: `ghcr.io/usace-cloud-compute/stochastics-plugin:<version>` (local: `stochastics-plugin:local`); it runs as
  the non-root user `stochastics` and writes only below `/tmp`. Plugin manifests: `manifests/plugin/`; compute
  manifests: `manifests/compute/` (local) and `manifests/aws-batch/` (AWS Batch, unverified).
- Network egress: the payload's S3 stores; `build-domain` and `build-catalog` also read the AORC archive at
  `archive_base_url` (the public NOAA bucket by default), or, with `aorc_source: signed-mirror`, a credentialed
  mirror bucket (signed requests; the `AORC` credentials profile or the job role). `export-event` reads the chunk
  cache `build-catalog` published, and the archive (anonymous or the mirror) only with the fallback
  `aorc_chunk_source: archive`.
- Scaling: a cloud-compute run decides once in its planner (`sample-events` with `recipe_slices`) and fans out one
  CC event job per job of the plan; the actions are single-process except the archive commands of `build-domain` and
  `build-catalog`, whose worker count comes from the cgroup limits (`worker_count`, `CC_NUM_WORKERS` override).
  The plugin manifest's compute environment (2 vCPU, 8 GiB) is the default; each AWS Batch compute manifest sizes
  its own job from the measured resources below.

## Actions

Run in payload order; every action is validated against its JSON Schema (`stochastics-plugin schema <action>`)
before any action runs. Set each action's `type` to its name (see the SDK note below).

| Action | Engine calls | Inputs | Outputs |
|---|---|---|---|
| `build-domain` | `scan-geometry`: `stochastics archive geometry`, `sampling-map`; `slam`: `stochastics.domain.build_transposition_domains` over the AORC record (the chunk cache or the archive, `export_rainyday_archive`), `write_domain_geojson` | `watershed` (GeoJSON); `transposition_domain` (scan-geometry: a GeoJSON polygon, or a SLAM domain file with `transposition_domain_selection`); optional `aorc_cache` (slam) | `domain/geometry`, `domain/sampling_map` (directories); slam: `domain/transposition_domains` (GeoJSON, `stochastics.domain.transposition-domain` 1.0), `domain/run_metadata` |
| `build-catalog` | `stochastics archive fetch` (or `StoreFetcher` with `S3ObjectSource` for the signed mirror), `stats`, `rank`, `catalog` (with `--forced-dates`); `TemperatureExtractor.required_chunks` and `StoreFetcher` for temperature chunks; `stochastics.exports.stac.write_storm_catalog`; or `read_stormhub_catalog` and `write_catalog_blob` | `domain` (aorc-archive) or `stormhub_events` (zip); `watershed`, `transposition_domain` (longitude-latitude GeoJSON, for `stac`) | `catalog/default` (blob), `catalog/reports`, `catalog/forced_storms` (the forced-storms record), `catalog/aorc_cache` (the chunk cache, published once), `catalog/stac` (the stormhub STAC tree) |
| `prepare` | optional `read_normal_grid` and `normalize_catalog` (isopercentile); `rasterize`, `valid_placements`, `ResponseKernels`, the design's `prepare`, `save_prepared`; `write_catalog_blob` | `catalog`, `watershed`, `transposition_domain`, optional `normal_grid` | `prepared/default` (cache), `prepared/summary`, `normalized_catalog/default` and `/record` |
| `sample-events` | `generate_sst_fixed_quota` (Uniform, EnumeratedDepth and Parametric designs), `generate_sst_iid`, `generate_sst_annual_maxima`, `generate_sst_parent_events` (`transposition_generator`; `poisson_year_counts` for `synthetic_years`), `resolve_parent` with `generate_sst_fixed_quota` (`fixed-quota-annual`) or `generate_sst_poisson_years` and `parametric_rainfall_curves` (`parametric`), `generate_rainfall_frequency` (Mode 2), `generate_volume_frequency` (Mode 1, with `prepare_hydrograph_patterns`), `add_secondaries` (both frequency families), `add_fragility` (a recipe laid over synthetic years; curves through `ResponseCurve.from_dict`, `read_plugin_curves`, `read_system_response` or `read_response_function_xml`), `generate_continuous_met` or `generate_inflow_record_events` (chains, `read_csv_record`); `write_recipe`, `to_event_manifest`, `write_slices` | storm-transposition: `catalog`, `watershed`, `transposition_domain`, optional `prepared`, `site_maxima` (parametric, regional parent); rainfall-frequency: `frequency_curve`, `storm_patterns` or `pattern_summary` + `forcing_units`, optional `random_slots`, `level_grids`; volume-frequency: `frequency_curve`, `hydrograph_patterns` or `pattern_summary` + `forcing_units`, optional `random_slots`; secondaries: `secondary_patterns`, `secondary_record`; fragility: optional `fragility_curves` (one curve file per path key); chains: `record` | `recipe` (directory), optional `event_manifest` (storm-transposition), optional `rainfall_curves` and `parent_record` (parametric), optional `recipe_slices` (directory: the slice index and slices of a cloud-compute run) |
| `export-event` | `read_recipe` (or `read_slice_index` and `read_job` of a planned run), `to_event_manifest`, `write_event_manifest`; `stochastics.exports` (`storms_csv`, `hms_grid`, `hms_met`, `dss`, `rainyday`, `stac`), `StormExtractor`, `TemperatureExtractor`; `stochastics.normalization` for a normalized catalog; `chain-gages`: `stochastics.apply.chains.gather_chain`, `write_gage_series` and `write_flow_series`; `volume-hydrograph`: `stochastics.apply.hydrograph.write_volume_event`, `stochastics.apply.secondaries` and `write_flow_series`; both with `stochastics.exports.hms_gage` | `recipe`, `catalog` (`record` for `chain-gages`, `hydrograph_patterns`, `secondary_patterns` and `record` for `volume-hydrograph`, neither with a catalog); per format `meteorologic_model`, `control_specification`, `domain`, `aorc_cache` (the published cache), `sub_basin_hyetographs`, `normalization_record`, `normal_grid`, `source_catalog`, `watershed`, `transposition_domain`, `catalog_stac` (the `catalog/stac` tree) | `event_products` (directory; `stac-item/` holds the event's checksummed STAC item) |
| `resample-catalog` | `StormCatalogSource`, `draw_knowledge`, `realization_table`, `chain_table` | `catalog` | `catalog_realizations` (directory) |
| `assemble-frequency` | `read_recipe`, `read_responses`, `EventTable.from_recipe`; `measures` (`StratifiedAnnual`, `PoissonEvents`, `AnnualMaximum`), `assemble`, `curves_table`, `metadata_for`, `write_frequency_curves`; optional `beta_limits_at_erl`; `kish_effective_sample_size` | `recipe` (the whole run, or the planner's recipe of a cloud-compute run); `responses` / `event_responses` (`stochastics.responses` 1.0) or hms-runner's `peaks` / `event_peaks` (one duration, `peak_duration_steps`), the `event_*` inputs per event job (key templates); optional `slice_index`, `job_statuses`, `poisson_year_counts` | `frequency_curves` (directory: curves in results contract 1.5, Beta artifacts, diagnostics 2.0) |

`sample-events` with `transposition_generator: study-recipe` calls `read_study_bundle`, `compose_study_recipe`,
`basin_state_record`, `add_parameter_sets`, `add_basin_files` and `routing_recipe`. Its inputs are `study_bundle`
(kind `study-bundle`), `basin_file_index` and `state_record`; its outputs `recipe` and `routed_recipe`. `prepare`
with `study_bundle` writes `bundle_receipt`. Measured composition on the Duwamish bundles (pkg-perf run 1, D:
SSD, Windows, one process, Stochastics with the lapse-file fix of PR #38), the kernel preparation timed apart:

| Bundle | Storms | Read | Catalog and kernels | Compose, 5 years | Compose, 100 years | Peak memory |
|---|---|---|---|---|---|---|
| SOP v1 (rate 10, no temperature) | 459 | 0.2 s | | 12 s (50 events) | | 1.2 GB |
| SOP v2 (rate 40.81, temperature and lapse rate) | 2,186 | 0.3 s | 87 s | 164 s (204 events) | 185 s (4,081 events) | 2.6 GB |

The cost is nearly all fixed (the kernel preparation and the temperature binding): twenty times the years adds 21 s
for v2. These are not yet plugin action timings, which come from the smoke runs. Each composing action fetches the
whole bundle, the source catalog included (the exporter scales storms from it): 4.6 GB for the Duwamish v2 bundle, of
which 1.7 GB is the source catalog.

HEC-HMS runs each event at its storm's own date with no time shift (`control_start_rule: storm-start`); the `.grid`
time is the required `grid_modified_time`. Isopercentile normalization, forced storm dates and the cached-chunk DSS
route, STAC metadata and the signed AORC mirror are described in [docs/stubs.md](stubs.md);
`payloads/isopercentile.payload.json`, `payloads/hec-exports.payload.json` and `payloads/catalog-stac.payload.json`
are worked examples. Under isopercentile normalization the normal grid must cover the transposition domain and
every cell a placement moves a storm's footprint to: it is read with a margin of the storms' reach beyond the
catalog grid (`normal_grid_margin_cells`, default derived from the placements), and with
`normalization_outside_grid: refuse` (the default) only a cell moved off that normal grid is refused.

Every attribute (name, type, default, whether required) is in the schemas under `src/stochastics_plugin/schemas/`.
An input whose schema admits further path keys (`fragility_curves` of `sample-events`) fetches every path key the payload declares for it, each one file.
Compute manifests carry attributes as strings; the plugin parses them into the declared types (JSON for objects
and arrays). Every action also accepts `worker_count` and `memory_per_worker_megabytes`.

## Measured resources

One row per action and size. The figures were measured on a Windows 11 workstation (22 logical CPUs, 63.5 GB, a
USB SSD for data, Docker Desktop for the containers), with the plugin's `run-local`, the smoke runs' batch drivers,
the Stochastics bundle composer and its study runner; none comes from AWS. Each action's run report closes with a record of the objects
and bytes it committed, its wall time and the process's peak memory (`peak_memory_bytes`). The AWS Batch manifests
(`manifests/aws-batch/`) take their vCPU, memory and job timeout from this table.

| Action | Size | Wall time | Peak memory | Workers | Written | Measured |
|---|---|---|---|---|---|---|
| `build-domain` | | not measured | not measured | | | |
| `build-catalog` | | not measured as an action | | | | the study catalog build inside `run-study` below: 5,073 s, 1.55 GB, 1.2 vCPU |
| `run-study` | Duwamish SOP v2 study (2,186 storms) | 7,566 s | 3.00 GB | 1 process (1.9 vCPU at most, in the normalized catalog) | the bundle, 4.6 GB (1.7 GB of it the source catalog) | the Stochastics study runner that `run-study` calls |
| `prepare` | Duwamish SOP v2 bundle | 87 s (catalog and kernels) | 2.6 GB (the whole composition's peak) | 1 process | | the Stochastics bundle composer, kernels timed apart (table above) |
| `sample-events` | Duwamish SOP v1, five events | 17.4 s | | 1 process | the recipe | `run-local` |
| `prepare` | Duwamish SOP v2 and v2+ bundles | 43.3 to 48.7 s | | 1 process | the prepared kernels | the smoke runs, three arms |
| `sample-events` | Duwamish SOP v2 naive and v2+ naive, 100 years (4,081 and 4,051 events) | 233.2 s and 395.3 s | | 1 process | the recipe | the smoke runs |
| `sample-events` | Duwamish SOP v2 importance, 4,081 events | 1,177.3 s | | 1 process | the recipe and its routing view | the smoke run |
| `sample-events` | Duwamish SOP v2 bundle, 100 years (4,081 events) | 185 s | 2.6 GB (the whole composition's peak) | 1 process | the recipe | the Stochastics bundle composer (table above) |
| `export-event` | Duwamish SOP v1, one event (`storms-csv`, `hms-grid`, `hms-met`, `dss-precipitation`) | 19 to 28 s | | 1 process | storm DSS about 2.14 MB | `run-local`, five events |
| `export-event` | Duwamish SOP v1, 1,000 events | 23.6 s an event (2,996 s on 8 processes) | | 8 processes | | the smoke run's batch driver, naive arm |
| `export-event` | Duwamish SOP v1, 1,000 events | 27.4 s an event (4,588 s on 6 processes) | | 6 processes | | the smoke run's batch driver, importance arm |
| `export-event` | Duwamish SOP v2, one event (study bundle) | 90 s for a process's first event, 8.0 to 9.2 s after | 2.17 GB | 1 process | | three events in one process |
| `export-event` | Duwamish SOP v2 naive, 4,081 events | in two parts: 8,001 s on 8 processes to 2,935 events, which stalled under the 15 GB free-memory guard, then 2,402.8 s on 5 processes for the rest | 2.65 GB a process (the second part) | 8, then 5 processes | | the smoke run's batch driver |
| `export-event` | Duwamish SOP v2 importance and v2+ naive, 4,081 and 4,051 events | 9.1 and 10.4 s an event (7,446 s and 8,464 s on 5 processes) | 3.13 GB a process | 5 processes | | the smoke runs' batch driver |
| `resample-catalog` | | not measured | not measured | | | |
| `assemble-frequency` | Duwamish SOP v1, five events, one 72-hour peak table | 2.0 s | | 1 process | the curves and diagnostics | `run-local` |
| hms-runner (kept) | Duwamish SOP v1, 1,000 events | 95.9 s an invocation (HEC-HMS 31.2 s), 161.1 s at most | 2.91 GB a container | 10 containers | simulation DSS about 1.80 MB an event (the five-event run) | the smoke run, naive arm |
| hms-runner (kept) | Duwamish SOP v2 naive, v2 importance and v2+ naive (4,081, 4,081 and 4,051 events) | 50.1 to 53.8 s an invocation (HEC-HMS 18.5 to 19.1 s), 79.5 s at most; 40,947 s, 42,518 s and 43,608 s a run (staging 2,227 to 2,732 s more) | 2.86 to 2.87 GB a container, 9.3 to 9.9 GB for all five | 5 containers | | the smoke runs |

The v2 export's 2.17 GB holds the study's bundle index, geometry and normal grid once per process and decodes only
the storms an event places; before that change a v2 worker held 28.9 GB. A process's first v2 event pays a one-off
cost in Stochastics (the lineage fingerprint of the catalog's arrival rate), most of its 90 s. Rows without a
figure are not measured; their AWS manifests keep the plugin manifest's placeholder of 2 vCPU and 8 GiB.

## Outputs, checkpoints and exit codes

Each action run is keyed by a SHA-256 over its validated attributes, its input digests, its output keys and the
plugin, Stochastics and Numerics identities. Outputs are uploaded to temporary keys, promoted to their final keys,
and the marker `<first output key>.checkpoint.json` is written last; a rerun with the same key skips, and a rerun
after a failed publish reuses the outputs staged in its work directory. Directory outputs carry an index
`.files.json`, which the next action reads instead of listing the store. Exit codes: 0 ok, 1 internal,
2 configuration (stubs included), 3 input, 4 transient (retryable), 5 resources (retryable after resizing),
6 numerical, 7 licence (`src/stochastics_plugin/exit_codes.py`). A failure ends with one terminal `ERROR` record on
standard error naming the failure class, the data source and the exit code.

An engine `ValueError` raised while the plugin hands it the configuration is a refusal of the configuration
(exit 2). An engine `TypeError` is a refusal only when an explicit `raise` statement of Stochastics, pynumerics or
the plugin raised it (decided from the bytecode of the innermost frame of those packages, so it needs no source
file); a `TypeError` the interpreter raises from an operation, a call or a builtin conversion inside an engine call
is a defect (exit 1). Where the plugin reads a free-form attribute object into an engine record (the `from_dict`
of `transposition_design`, `magnitude_stratification`, `event_sampler.parent`, `parent_strata.magnitude`,
`areal_reduction_factor` or `areal_reduction_uncertainty`; `season_window`; `record_table`; the curves and structures of `fragility`), every `TypeError`,
a builtin conversion such as `operator.index` or `float` refusing a value included, is the payload's wrong type:
exit 2.

The job's credentials need `s3:ListBucket` on each store's bucket besides `s3:GetObject`, `s3:PutObject` and
`s3:DeleteObject` on its keys. Without `s3:ListBucket`, S3 answers a request for a missing object with 403
AccessDenied instead of 404, which the plugin cannot tell from a refused object: the first run of an action finds
no marker by a refusal, and every read of a missing key fails as a configuration error (exit 2). The error
names every cause S3 does not tell apart: a role without `s3:ListBucket`, invalid or expired credentials, or a KMS
key policy or bucket policy that denies the access. When a payload is configured (`CC_PAYLOAD_ID`),
`stochastics-plugin --self-check` loads it through the SDK as a run does and probes a made-up key below the root of
every store it declares, each with its own profile credentials; the probe only reads, a store that answers 403
fails it the same way, and missing credentials fail it as a configuration error (exit 2). A declared input must exist: an absent or corrupt input
is an input error (exit 3) whether its schema requires it or not.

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

The development environment needs the .NET 10 runtime and a Stochastics checkout; `pynumerics` installs from
PyPI:

```
python scripts/stage_stochastics.py --repository <Stochastics checkout> --commit e03c57b2c04710adebc0403f99d7beabe9ff682e
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install "./build/stochastics-src[archive,catalogs,domain,geo,netcdf]"
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/python -m ruff check src tests scripts
.venv/Scripts/python -m pytest
docker build --build-context stochastics=build/stochastics-src -t stochastics-plugin:local .
docker run --rm stochastics-plugin:local --self-check
docker build --build-context stochastics=build/stochastics-src --target test -t stochastics-plugin:test .
docker run --rm stochastics-plugin:test
python scripts/freeze_constraints.py      # after a dependency change (builder stage)
```

The test suite includes two documentation gates: `tests/test_docstrings.py` (numpydoc docstrings on every public
object) and `tests/test_public_labels.py` (no internal labels, private paths or working records in tracked text).
Both read the source tree, so the test image, which holds no checkout and no numpydoc, skips them.

`stochastics-plugin run-local --payload payloads/chain.payload.json --store-root
<dir>` runs a payload against local directories (one folder per store); `stochastics-plugin validate <payload>`
validates payload files; `stochastics-plugin --self-check` is the container smoke test (identities, the loaded
`Numerics.dll` SHA-256, engine imports, every sample payload, and the store probe of a configured payload).

SDK behaviour the plugin works around (cc-py-sdk 05aa719): `PluginManager` sets `Action.name` to a data-source
name while substituting the templates of an action that declares its own data sources, so the plugin dispatches on
`Action.type`; an `{ENV::NAME}` template whose variable is unset raises `AttributeError`, reported here as exit
code 2; each data store built prints one line to standard output.

Licence: 0BSD.
