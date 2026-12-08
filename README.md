# stochastics-plugin

[![CI](https://github.com/USACE-Cloud-Compute/stochastics-plugin/actions/workflows/ci.yml/badge.svg)](https://github.com/USACE-Cloud-Compute/stochastics-plugin/actions/workflows/ci.yml)
[![License: 0BSD](https://img.shields.io/badge/License-0BSD-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.12-blue.svg)](#install)

Cloud-compute actions for stochastic hydrologic forcing. The plugin connects the
Stochastics Python package to declared input/output stores, reproducible event
recipes, checkpoints and model-runner products. Scientific calculations live in
[Stochastics](https://github.com/USACE-RMC/Stochastics).

**Status: alpha (0.1.0).** Implemented actions are `build-domain`,
`build-catalog`, `prepare`, `sample-events`, `export-event`, `resample-catalog`,
`assemble-frequency` and `run-study`. Supported routes and refusals are listed in the
[user guide](docs/guide/index.md) and [capability limits](docs/stubs.md).
These capabilities do not establish general scientific applicability, complete
HEC consumer acceptance, simultaneous plugin execution or cloud-scale qualification.

## Install

Use Python 3.12 and the .NET 10 runtime. The current packages are
`stochastics-plugin` 0.1.0, `hydrostochastics` 0.3.0 and
`pynumerics` 2.3.0. The SDK is pinned to
`05aa719457a2cc7fd489578ac9edd2dcb2fa6b4b` in `pyproject.toml`.
`pynumerics` installs from PyPI; until `hydrostochastics` is published, install it from a recorded
source checkout.

Clone [this repository](https://github.com/USACE-Cloud-Compute/stochastics-plugin),
then run from its root (replace the checkout placeholders):

```sh
python3.12 -m venv .venv
.venv/bin/python scripts/stage_stochastics.py --repository <Stochastics-checkout>
.venv/bin/python -m pip install "./build/stochastics-src[archive,catalogs,domain,geo,netcdf]" ".[test]"
.venv/bin/stochastics-plugin --self-check
```

On Windows, create the environment with `py -3.12 -m venv .venv` and use
`.venv\Scripts\python.exe` and `.venv\Scripts\stochastics-plugin.exe`.
The staging script records the exact Stochastics commit in
`build/stochastics-src/STOCHASTICS_COMMIT`; its default is
`16c1afec70c79729dffd863fb87954dbfa3d9c6d`. See the [runtime reference](docs/runtime-reference.md)
for Docker build contexts, dependency constraints and environment variables.

## Container image

Each published release builds `ghcr.io/usace-cloud-compute/stochastics-plugin:<version>` (and `:sha-<commit>`) with
the [image workflow](.github/workflows/image.yml): the runtime image, its `--self-check`, and the test suite in the
image's `test` target, before the push. The plugin manifest
[`manifests/plugin/stochastics-plugin.json`](manifests/plugin/stochastics-plugin.json) names that image. To build it
locally from a staged Stochastics source:

```sh
docker build --target runtime --build-context stochastics=build/stochastics-src \
  --build-arg VERSION=0.1.0 -t stochastics-plugin:local .
docker run --rm stochastics-plugin:local --self-check
```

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

## Use of AI tools

The code and documentation of this plugin were developed with assistance from AI coding tools (Anthropic's Claude). Every change was reviewed, tested and verified by the maintainers, including against independent reference outputs: the cloud-compute plugins it replaces, run on the same inputs, and the Stochastics package's own verified results. Responsibility for the software, its methods and its results rests with USACE-RMC.
