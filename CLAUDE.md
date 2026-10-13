# hydroforcing-plugin

A thin USACE cloud-compute plugin (`cc-py-sdk`) around the `hydroforcing` package. No
science lives here: every computation is a `hydroforcing` call; this repository holds the
plugin manifest, the compute-manifest samples, the action registry, the Dockerfile, and the
local `cccli` + MinIO test loop.

Rules:
- Linux image (`python:3.12-slim`), never .NET. Pin `hydroforcing` to an exact released version.
- Actions: `build-domain`, `build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog`.
  Seeds come from `seeds.json` by plugin name (`event_seed` for the aleatory draw,
  `realization_seed` for knowledge-uncertainty draws held constant across a realization).
- Outputs are data sources the next job declares as inputs: `storms.csv` rows that `hms-runner`
  consumes, the event manifest (`pyhydrologics.forcing.event-manifest` 1.0), gridded storms
  (DSS SHG 4-km, NetCDF), mutated `.met`/`.grid`.
- Exit codes follow the cloud-compute registry (0 ok, 1 internal, 2 config, 3 input,
  4 transient, 5 resources, 6 numerical, 7 licence).
- The program plan (Workstream E) lives in the HydroForcing repository:
  `docs/plans/2026-10-13-four-repo-program-plan.md`.
- Git: no AI attribution lines; never push unless asked.
