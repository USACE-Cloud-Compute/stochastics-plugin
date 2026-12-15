# Changelog

All notable changes to `stochastics-plugin` are recorded here.

## 0.1.0 - 2026-12-16

The first public release (alpha): the cloud-compute plugin around
[Stochastics](https://github.com/USACE-RMC/Stochastics) `hydrostochastics` 0.1.0. It is an **alpha**: payload
schemas, action options and output layouts may still change between 0.x releases. Supported routes and refusals are
listed in the [capability limits](docs/stubs.md).

### Added

- **Actions.** `build-domain`, `build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog`,
  `assemble-frequency` and `run-study`, each reading its inputs from and writing its outputs to declared cloud-compute
  stores, with checkpoints keyed on the plugin and engine identity.
- **Event sampling.** Storm transposition (uniform, enumerated-depth and parametric designs, with pattern pairing),
  rainfall- and volume-frequency recipes, recipe slices that fan a run out to one job per slice, and fragility
  capacities.
- **Model files.** `export-event` writes HEC-HMS grids, meteorologic models, gage files and DSS precipitation, the
  FFRD files other cloud-compute plugins read, STAC items, and storms tables for the hms-runner route (qualified
  `hms-runner-confirmed` on a live run; the other HEC-HMS formats are recorded as provisional).
- **Experimental.** A `regional` parametric parent reads the growth curve of a grown (GROW) region, which Stochastics
  ships as experimental: the payload opts in with `parametric.parent.experimental: true`, and its records say so.
- **Frequency curves.** `assemble-frequency` turns routed responses into weighted frequency curves with Kish
  effective sample sizes and annual Beta intervals, and refuses a routing view as its recipe.
- **AORC access.** The public NOAA archive, or a credentialed mirror with signed requests, and a chunk cache that
  `export-event` reads.
- **Operations.** A release image (`ghcr.io/usace-cloud-compute/stochastics-plugin:<version>`) with `--self-check`
  and the test suite in its `test` target, plugin and compute manifests (local and AWS Batch), retrying S3 store
  operations, and the measured resource table in the [runtime reference](docs/runtime-reference.md).
- **Documentation.** The user guide, an FFRD tutorial, and a migration guide from the cloud-compute plugins this
  plugin replaces.
