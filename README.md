# hydroforcing-plugin

The USACE cloud-compute plugin for stochastic rainfall forcing: a thin `cc-py-sdk` wrapper
around the [hydroforcing](https://github.com/USACE-RMC/HydroForcing) Python package. It
replaces `storm-cloud-plugin`, `hms-mutator-plugin` and `slam-plugin` with one plugin whose
actions build a transposition domain, build a storm catalog, prepare placements and weights,
sample events from `seeds.json`, export HEC-HMS-consumable storms, and resample catalogs for
uncertainty. A sibling fan-in plugin (`frequency-curve-plugin`) assembles frequency curves
from the per-event responses.

Status: placeholder. The plugin lands after the `hydroforcing` parity port (Workstream E of
the program plan kept in the HydroForcing repository under
`docs/plans/2026-10-13-four-repo-program-plan.md`). The image is Linux only
(`python:3.12-slim`, no .NET); development runs through the local Docker provider of
`cccli` with MinIO.

Licence: 0BSD.
