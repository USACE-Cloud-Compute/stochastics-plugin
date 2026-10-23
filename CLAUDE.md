# stochastics-plugin (repository still named hydroforcing-plugin)

A thin USACE cloud-compute plugin (`cc-py-sdk`) around the Stochastics package (import `stochastics`,
distribution `hydrostochastics`). No science lives here: every computation is a `stochastics` call; this
repository holds the action registry and schemas, the exit-code mapping, checkpoint and resume, worker sizing, the
plugin and compute manifests, the sample payloads and fixture, the Dockerfile, and the local `cccli` loop.

Rules:
- Linux image `python:3.12-slim` **with the .NET 10 runtime** (RMC.Numerics through `rmc-numerics`; program
  decisions D21/D22 supersede the old "never .NET" rule). The image installs `hydrostochastics` from the source of
  one recorded Stochastics commit (`scripts/stage_stochastics.py`, `build/stochastics-src/STOCHASTICS_COMMIT`)
  until 0.3.0 is released; then the pin moves to the exact released version.
- Actions: `build-domain`, `build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog`, one
  module each under `src/stochastics_plugin/actions/`, one JSON Schema each under `src/stochastics_plugin/schemas/`.
  Attribute and data-source names are spelled out (`events_per_stratum`, never `eps`); external format keys keep
  their external spelling.
- Seeds come from `seeds.json` by plugin name (`event_seed` for the aleatory draw, `realization_seed` for
  knowledge-uncertainty draws held constant across a realization) under the split design's `cc-per-event` layout:
  one CC event is one recipe row, placed by `offset = event_number - first_event_number` (`stochastics_plugin.cc_runs`),
  with `run_seed` an attribute. Stochastics is the seed authority (`CloudComputeSeeds`, `CloudComputeEvent`): the
  plugin never composes a stream. `master_seed` runs the engine layouts (one job, the whole run).
- Mode 2 (`rainfall-frequency`) follows `docs/design/mode2-input-contract.md` (owner-accepted 2026-10-22).
- `build-domain` `slam` runs `stochastics.domain` (the SLAM-SIGSIM and slam-plugin port, MIT) on AORC read through
  the existing chunk-cache or archive routes; `compatibility` defaults to `corrected`; the bootstrap seed is the
  run-level `domain_bootstrap_seed`.
- Stub only where the engine lacks the function, as `UnsupportedRequestError` (exit 2) naming the HYDRO issue, and
  list it in `docs/stubs.md`.
- Outputs are data sources the next job declares as inputs: the recipe (`stochastics.recipe` 1.0), the event
  manifest view (`pyhydrologics.forcing.event-manifest` 1.0), the catalog blob with its forced-storms record
  (`stochastics.forcing.forced-storms` 1.0) and its published AORC chunk cache, the normalized catalog with its
  isopercentile record (`stochastics.normalization.isopercentile` 1.0), the prepared-kernels cache, the catalog's
  stormhub STAC tree, and the December HEC products (`storms.csv` rows `hms-runner` consumes, `.grid`, mutated
  `.met`/`.control`, DSS with temperature, NetCDF, the HEC-HMS bias grid) with one checksummed STAC item per event.
- AORC is read anonymously from NOAA or, with `aorc_source: signed-mirror`, from a credentialed mirror whose
  credentials come only from the `AORC` credentials profile or the job role (never an attribute, a log or a run
  identity); the source is not part of the run key.
- HEC-HMS runs each event at its storm's own date with no time shift (owner, 2026-10-22); `.grid` files carry the
  required `grid_modified_time`, never the clock.
- Exit codes follow the cloud-compute registry (0 ok, 1 internal, 2 config, 3 input, 4 transient, 5 resources,
  6 numerical, 7 licence) through `src/stochastics_plugin/exit_codes.py` only.
- Every action run is keyed by a content hash; outputs go through temporary keys and a marker is written last
  (`src/stochastics_plugin/checkpoint.py`).
- `docs/parity/` belongs to the parity inventory; edit it only in that work.
- The program plan (Workstream E) lives in the Hydrologics repository:
  `docs/plans/2026-10-13-four-repo-program-plan.md`; the ratified design is
  `docs/superpowers/specs/2026-10-17-stochastics-split-design.md`.
- Git: no AI attribution lines; never push unless asked.

Commands:

```
python scripts/stage_stochastics.py --repository <Stochastics checkout> --commit 446d70e
py -3.12 -m venv .venv
.venv/Scripts/python -m pip install -e <numerics>/python/rmc-numerics
.venv/Scripts/python -m pip install "./build/stochastics-src[archive,catalogs,domain,geo,netcdf]"
.venv/Scripts/python -m pip install -e ".[test]"
.venv/Scripts/python -m ruff check src tests scripts
.venv/Scripts/python -m pytest -q
docker build --build-context rmcnumerics=<numerics>/python/rmc-numerics \
             --build-context stochastics=build/stochastics-src -t stochastics-plugin:local .
docker run --rm stochastics-plugin:local --self-check
docker build ... --target test -t stochastics-plugin:test . && docker run --rm stochastics-plugin:test
python scripts/freeze_constraints.py      # after a dependency change (builder stage)
```
