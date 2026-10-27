# stochastics-plugin

[![CI](https://github.com/USACE-Cloud-Compute/stochastics-plugin/actions/workflows/ci.yml/badge.svg)](https://github.com/USACE-Cloud-Compute/stochastics-plugin/actions/workflows/ci.yml)
[![License: 0BSD](https://img.shields.io/badge/License-0BSD-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12-blue.svg)](#install)

Cloud-compute actions for stochastic hydrologic forcing. The plugin connects the
Stochastics Python package to declared input/output stores, reproducible event
recipes, checkpoints and model-runner products. Scientific calculations live in
[Stochastics](https://github.com/USACE-RMC/Stochastics).

**Status: alpha, source installation.** Implemented actions are `build-domain`,
`build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog` and
`assemble-frequency`. Supported routes and refusals are listed in the
[user guide](docs/guide/index.md) and [capability limits](docs/stubs.md).
These capabilities do not establish general scientific applicability, complete
HEC consumer acceptance, simultaneous plugin execution or cloud-scale qualification.

## Install

Use Python 3.12 and the .NET 10 runtime. The current packages are
`stochastics-plugin` 0.1.0.dev1, `hydrostochastics` 0.2.0 and the interim
`rmc-numerics` 2.3.0.dev3. The SDK is pinned to
`05aa719457a2cc7fd489578ac9edd2dcb2fa6b4b` in `pyproject.toml`.
Until published dependencies are available, install from recorded source checkouts.
The Numerics checkout must contain the staged DLL matching
[the dependency instructions](https://github.com/USACE-RMC/Stochastics/blob/main/docs/development/dependency-matrix.md).

Clone [this repository](https://github.com/USACE-Cloud-Compute/stochastics-plugin),
then run from its root (replace the checkout placeholders):

```sh
python3.12 -m venv .venv
.venv/bin/python scripts/stage_stochastics.py --repository <Stochastics-checkout>
.venv/bin/python -m pip install <Numerics-checkout>/python/rmc-numerics "./build/stochastics-src[archive,catalogs,domain,geo,netcdf]" ".[test]"
.venv/bin/stochastics-plugin --self-check
```

On Windows, create the environment with `py -3.12 -m venv .venv` and use
`.venv\Scripts\python.exe` and `.venv\Scripts\stochastics-plugin.exe`.
The staging script records the exact Stochastics commit in
`build/stochastics-src/STOCHASTICS_COMMIT`; its default is
`8cced1aacedf583439419ec3b4e97c55f4dc530c`. See the [runtime reference](docs/runtime-reference.md)
for Docker build contexts, dependency constraints and environment variables.

## Quick start

The self-check above verifies the runtime and action registry. To execute the
committed synthetic fixture through local filesystem stores:

```sh
.venv/bin/python -c "from pathlib import Path; from tests.conftest import seed_store; seed_store(Path('out/quickstart/stores'))"
.venv/bin/stochastics-plugin run-local --payload payloads/prepare.payload.json --store-root out/quickstart/stores
```

Follow the executable [local fixture walkthrough](docs/guide/index.md) for input
seeding, payload execution and output inspection, or the [cccli/S3 workflow](docs/local-loop.md)
for local container execution. The latter uses pinned, tracked cccli patches;
it is not an upstream cccli release. Example data are synthetic and are not a
scientific qualification dataset.

## Documentation

- [User guide](docs/guide/index.md): actions, declared data sources and examples.
- [Runtime and action reference](docs/runtime-reference.md): exact interfaces,
  stores, checkpoints, exit codes and environment settings.
- [Consumer contracts](docs/consumer-contracts.md): pinned upstream interfaces
  and unresolved integration limits.
- [Capability limits](docs/stubs.md) and [local cccli loop](docs/local-loop.md).
- [Contributing](CONTRIBUTING.md), [code of conduct](CODE_OF_CONDUCT.md),
  [citation metadata](CITATION.cff) and [0BSD license](LICENSE).

## AI Disclosure

Frontier generative AI models and coding agents are used to assist with software development, documentation, testing, and verification workflows. Project maintainers remain responsible for reviewing contributions, validating scientific methods and results, and deciding what is accepted or released.
