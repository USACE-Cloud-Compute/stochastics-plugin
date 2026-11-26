# Pinned consumer contracts

These observations describe the source revisions below. They establish interface
requirements, not agreement on scientific applicability or responsibility for a
production deployment. Preserve the distinction when replacing upstream actions.

| Reference | Commit | Relevant source |
|---|---|---|
| [slam-plugin](https://github.com/USACE-Cloud-Compute/slam-plugin) | `acb2eddc79e6f9eeb7765d0675ec3ffabf27fb8e` | SLAM domain actions and MIT notices |
| [storm-cloud-plugin](https://github.com/USACE-Cloud-Compute/storm-cloud-plugin) | `d75441961745f97782ec259a76d5012e5b0655b7` | Catalog generation and storm products |
| [seed-generator-plugin](https://github.com/USACE-Cloud-Compute/seed-generator-plugin) | `bedc5f77597e077c9b06f1bdf0db3b40d9f50296` | Seed-generation actions |
| [cc-py-sdk](https://github.com/USACE-Cloud-Compute/cc-py-sdk) | `05aa719457a2cc7fd489578ac9edd2dcb2fa6b4b` | `src/cc/plugin_manager.py`, `datastore_s3.py`, `filesapi.py` |
| [cc-standards](https://github.com/USACE-Cloud-Compute/cc-standards) | `cc50e8b42d71006ea007dd654b90ad21ae609ce7` | Repository/runtime conventions |
| [cc-home](https://github.com/USACE-Cloud-Compute/cc-home) | `57b49326b97c54773e4de2d8f6881b67a90785bf` | Cloud-compute coordination/reference |
| [hms-mutator-plugin](https://github.com/USACE-Cloud-Compute/hms-mutator-plugin) | `bfd7459445c2128c971404efb4839c00f9c34bec` | `actions/single_stochastic_transposition.go`, `transposition/compute.go`, `hms/grid.go` |
| [hms-runner](https://github.com/USACE-Cloud-Compute/hms-runner) | `6ebfd39bdbe92559181d7efe0f631678332c467b` | `src/main/java/usace/cc/plugin/hmsrunner/model/SSTTable.java` and `actions/ComputeSimulationAllPlacementsAction.java` |

## Domain, catalog and preparation

The Mode 2 `hms-gage-dss` profile supplies decided precipitation to an existing
Specified Average meteorologic model. It requires an exact unit-to-gage mapping,
the original pattern archive and explicit model/control inputs. The output gage
file references its DSS under the caller's declared project-relative directory;
the met file is preserved and the control window follows the delivered series.
The runner consumes a named existing project/run through `compute_simulation`.
It receives no new stochastic authority. Forced delivery dates retain the source
date and sample identity in `delivery.json`; the exported rainfall is unchanged
by that timestamp mapping. This does not establish external ownership agreement,
hydrological applicability or acceptance of missing source values.

SLAM writes `stochastics.domain.transposition-domain` version 1.0 as GeoJSON.
Coordinates are WGS84 longitude/latitude; projected legacy CRS declarations must
be rejected before feature selection, not discarded. Selection explicitly names
`similarity[:mean|median]:<multiplier>` or `significance[:mean|median]:<level>`.
The selected polygon and record retain the original file SHA-256, metadata and
the selected file SHA-256. Malformed collections, nonfinite selection values and
non-polygon coordinates are input errors. See [build-domain](guide/build-domain.md).

Corrected SLAM bootstrap uses `domain_bootstrap_seed` at run level; compatibility
mode retains the documented upstream fixed-seed behavior. Preserve MIT notices
under Stochastics' `domain/LICENSES`. GEOS, GDAL and PROJ are shared dependencies;
agreement using them is not an independent geometry or scientific validation.

Catalog input provenance, valid-data masks, source ranks, forced-date records,
observation exposure and published chunk-cache identities must travel together.
A short chunk subset does not prove annual completeness. Prepared caches bind
catalog, watershed, region and design fingerprints; weights/support must not be
reinterpreted by consumers. See [build-catalog](guide/build-catalog.md) and
[prepare](guide/prepare.md).

## Seeds and event identities

Current `sample-events` is a whole-run planner using `master_seed`; it publishes
immutable recipe rows and optional slices. The action rejects the retired
`seed_source: seeds-json` route. Exporters consume those planned rows and do not
redraw events. See [sample-events](guide/sample-events.md).

The pinned Go mutator instead consumes its plugin-specific `EventSeed` and
`RealizationSeed` and creates additional random streams. Its seed files are not
interchangeable with current planner input. Preserve the seed-generator reference
for migration analysis; never claim equivalent draws from equal integer seeds
across different generators or layouts.

The pinned runner parses seven comma-separated columns, in this order:
event number, storm path, X, Y, storm type, storm date, basin path. It skips the
first line and uses a simple comma split, so embedded commas are not supported.
Event numbers are integers; event identifiers and object paths are separate values.
The runner substitutes the event number into per-event output keys. The recipe's
event-to-cloud mapping must remain explicit.

## HMS files, units and clocks

Runner inputs include `storms.csv`, `.grid`, `.met`, `.control` and DSS products.
The pinned mutator writes references to `data/Storm.dss` and parses grid event
dates using `DDMMMYYYY:HHMM`. It exposes a time-shift option; the Stochastics export
profile uses each storm's original date with `control_start_rule: storm-start`.
These are different behaviors, not automatic consumer parity.

Storm centres follow the selected placement and watershed anchor in the declared
SHG grid coordinates. Precipitation and temperature DSS units, intervals and
pathnames must be checked against the actual selected consumer configuration;
a generic CF-NetCDF reader cannot establish HEC acceptance. Isopercentile
normalization must be applied exactly once; the original bias raster and its
normalization record identify which side applies it. See
[export-event](guide/export-event.md) and the Stochastics export contracts.

## Storage and remaining qualification

The [pinned HMS runner build](../tools/hms-runner/README.md) records the compatible
runtime, SDK source and build-only TileDB override. A qualification run froze the existing
Blakely `0.1_1982_HIGH` run, its `Basin_HIGH`, `MET1982`, `a_0.1` control and all
input hashes. Fresh direct and runner execution use the same runtime and inputs;
the selected cached output is excluded. Exact routed-series equality establishes
execution equivalence only. The original 576-hour window reports missing rainfall
which HMS sets to zero under the existing model option. A separate 192-hour
derived control and unchanged finite gage export demonstrate a bounded handoff
without accepting those full-window substitutions or a sampled recipe.

The SDK substitutes `{ATTR::...}` and environment placeholders before the plugin
resolves data sources. Object keys use forward slashes under each store root;
filesystem paths are not portable object keys. Directory outputs carry
`.files.json`; checksummed objects are promoted before the completion marker.
Local filesystem/S3-emulator equality establishes transport behavior, not AWS
deployment, access policy, provider recovery or simultaneous plugin execution.

Independent real-domain SLAM applicability, strict Trinity geometry acceptance,
all-design preparation, complete HEC consumer execution, uncertainty semantics,
HMS–RAS coupling and DST ownership remain separately qualified obligations.
Do not infer those answers from this source inventory or from successful fixture
replay. See [capability limits](stubs.md) and [local execution](local-loop.md).
