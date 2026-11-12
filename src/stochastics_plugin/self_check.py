"""The container's smoke test: identities, Numerics, engine imports and every sample payload.

``run_self_check`` prints, as one JSON document on standard output:

- the static identities (plugin, hydrostochastics with its source commit, pynumerics, the declared
  ``Numerics.dll`` SHA-256, cc-py-sdk);
- the Numerics assembly .NET actually loaded, with the SHA-256 of the loaded file, which must equal the declared
  one;
- the engine modules every action calls, each imported, and the public functions ``export-event`` calls per format
  (``normalized_shg_grids`` among them);
- every sample payload (``*.payload.json``), each validated against the action schemas;
- when a payload is configured (``CC_PAYLOAD_ID``), a probe of a made-up key below the root of every store the
  payload declares, each built the way the actions build it (``cli.sdk_payload`` then
  ``storage.sdk_store_factory``, with that store's own profile credentials), which must read as absent: S3 answers
  403 AccessDenied instead of 404 for a missing object when the credentials lack ``s3:ListBucket``, and every run
  would then fail at its first marker or input check. The probe only reads.

It returns 0 when every check passes, otherwise the exit code of the first failure class met (1 for a Numerics
identity mismatch or a failed import, 2 for an invalid payload, missing store credentials or a store that refuses
the missing-key probe).
"""

from __future__ import annotations

import importlib
import json
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from stochastics_plugin.exit_codes import ExitCode, classify
from stochastics_plugin.versions import engine_identity, numerics_runtime_identity

__all__ = ["ENGINE_MODULES", "PAYLOAD_LOCATIONS", "payload_stores", "run_self_check"]

ENGINE_MODULES: tuple[str, ...] = (
    "stochastics.apply.chains",
    "stochastics.apply.hydrograph",
    "stochastics.apply.secondaries",
    "stochastics.archive.assemble",
    "stochastics.archive.cache",
    "stochastics.archive.fetch",
    "stochastics.archive.manifest",
    "stochastics.archive.mirror.extract",
    "stochastics.archive.s3",
    "stochastics.archive.scan",
    "stochastics.archive.scan_geometry",
    "stochastics.catalog.blob",
    "stochastics.catalog.bootstrap",
    "stochastics.catalog.readers",
    "stochastics.chains",
    "stochastics.contracts",
    "stochastics.domain",
    "stochastics.domain.domains",
    "stochastics.domain.grid",
    "stochastics.domain.pipeline",
    "stochastics.domain.similarity",
    "stochastics.domain.stages",
    "stochastics.domain.watershed",
    "stochastics.cli.archive",
    "stochastics.exports.dss",
    "stochastics.exports.hms_gage",
    "stochastics.exports.hms_grid",
    "stochastics.exports.hms_met",
    "stochastics.exports.rainyday",
    "stochastics.exports.stac",
    "stochastics.exports.storms_csv",
    "stochastics.frequency.arf_table",
    "stochastics.frequency.curve",
    "stochastics.frequency.tabular",
    "stochastics.geometry.spatial",
    "stochastics.hydrograph_preparation",
    "stochastics.identity",
    "stochastics.knowledge.outer_loop",
    "stochastics.normalization",
    "stochastics.normalization.raster",
    "stochastics.postprocess.assemble",
    "stochastics.postprocess.errors",
    "stochastics.postprocess.measures",
    "stochastics.postprocess.results",
    "stochastics.postprocess.table",
    "stochastics.postprocess.uncertainty.beta",
    "stochastics.random",
    "stochastics.recipe.chain_drivers",
    "stochastics.recipe.parquet",
    "stochastics.recipe.point_table",
    "stochastics.recipe.slices",
    "stochastics.recipe.rainfall",
    "stochastics.recipe.secondaries",
    "stochastics.recipe.sst",
    "stochastics.recipe.views",
    "stochastics.recipe.volume",
    "stochastics.records",
    "stochastics.responses.model",
    "stochastics.responses.parquet",
    "stochastics.sampling.events",
    "stochastics.sampling.parent",
    "stochastics.sampling.parent_strata",
    "stochastics.sampling.stratify",
    "stochastics.transposition.designs",
    "stochastics.transposition.enumeration",
    "stochastics.transposition.kernels",
    "stochastics.transposition.prepared",
    "pynumerics.copulas",
    "pynumerics.distributions",
    # The format libraries the export writers load on first use: HEC-DSS (its bundled libhecdss) and netCDF-C;
    # GDAL through rasterio reads the normal grid and polygonizes the valid transposition region; boto3 supplies
    # the job-role credentials of the signed AORC mirror.
    "hecdss",
    "netCDF4",
    "rasterio",
    "rasterio.features",
    "shapely",
    "pyproj",
    "boto3",
)
"""Every engine module an action imports, and the libraries the export writers load lazily."""

PAYLOAD_LOCATIONS: tuple[Path, ...] = (
    Path("/opt/stochastics-plugin/payloads"),
    Path(__file__).resolve().parents[2] / "payloads",
)
"""Where the sample payloads are looked for: the image, then a development checkout."""


def _payload_directory(requested: Path | None) -> Path | None:
    if requested is not None:
        return requested
    return next((p for p in PAYLOAD_LOCATIONS if p.is_dir()), None)


def _engine_functions() -> dict[str, str]:
    """Check every public engine name ``export-event`` calls, per format (``engine_module``), without running it."""
    from stochastics_plugin.actions.export_event import (
        ENGINE_EXPORTERS,
        GAGE_EXPORTERS,
        NORMALIZATION_EXPORTERS,
        engine_module,
    )

    checked: dict[str, str] = {}
    for export_format in {**ENGINE_EXPORTERS, **NORMALIZATION_EXPORTERS, **GAGE_EXPORTERS}:
        try:
            engine_module(export_format)
            checked[export_format] = "ok"
        except Exception as error:
            checked[export_format] = f"{type(error).__name__}: {error}"
    return checked


def payload_stores(environment: Mapping[str, str] | None = None) -> list[tuple[Any, str]]:
    """Return every store the configured payload declares, built as the actions build it, with its root.

    Parameters
    ----------
    environment : mapping, optional
        The environment, read only for ``CC_PAYLOAD_ID``; the process environment by default. The SDK reads the
        ``CC_*`` and ``<PROFILE>_AWS_*`` variables from the process environment itself.

    Returns
    -------
    list of tuple
        ``[(store, root)]``: the ``ObjectStore`` of each declared store (``storage.sdk_store_factory`` over the
        store ``cli.sdk_payload`` connected) and the store's ``root`` parameter, the prefix its keys sit below; an
        empty list when no payload is configured.

    Raises
    ------
    ConfigurationError
        For missing ``CC_*`` or store credentials, or a declared store the plugin cannot use (exit 2).
    """
    env = os.environ if environment is None else environment
    if not str(env.get("CC_PAYLOAD_ID", "")).strip():
        return []
    from stochastics_plugin.cli import sdk_payload
    from stochastics_plugin.storage import sdk_store_factory

    stores = []
    for data_store in getattr(sdk_payload(), "stores", None) or []:
        root = str((getattr(data_store, "params", None) or {}).get("root", "")).strip("/")
        stores.append((sdk_store_factory(data_store), root))
    return stores


def run_self_check(payloads: Path | None = None, stores: Sequence[tuple[Any, str]] | None = None) -> int:
    """Run every check and print the report.

    Parameters
    ----------
    payloads : pathlib.Path, optional
        The directory of sample payloads to validate (the first of ``PAYLOAD_LOCATIONS`` that exists when
        omitted).
    stores : sequence of tuple, optional
        ``(store, prefix)`` pairs whose missing-key behaviour is probed (``storage.probe_missing_object``);
        ``payload_stores()`` when omitted, which is empty unless a payload is configured (``CC_PAYLOAD_ID``).

    Returns
    -------
    int
        The exit code: 0 when every check passes.
    """
    from stochastics_plugin.cli import load_payload_file, validate_payload

    report: dict[str, Any] = {"identity": engine_identity()}
    code = ExitCode.SUCCESS
    try:
        loaded = numerics_runtime_identity()
        report["numerics_loaded"] = loaded
        if not loaded["matches_declared"]:
            code = ExitCode.INTERNAL
    except Exception as error:
        report["numerics_loaded"] = {"error": f"{type(error).__name__}: {error}"}
        code = classify(error).code or ExitCode.INTERNAL
    imports: dict[str, str] = {}
    for name in ENGINE_MODULES:
        try:
            importlib.import_module(name)
            imports[name] = "ok"
        except Exception as error:
            imports[name] = f"{type(error).__name__}: {error}"
            code = code or ExitCode.INTERNAL
    report["engine_modules"] = imports
    report["engine_functions"] = _engine_functions()
    if any(value != "ok" for value in report["engine_functions"].values()):
        code = code or ExitCode.INTERNAL
    directory = _payload_directory(payloads)
    validated: dict[str, str] = {}
    if directory is None:
        validated["(none)"] = "no sample payload directory found"
        code = code or ExitCode.CONFIGURATION
    else:
        files = sorted(directory.glob("*.payload.json"))
        if not files:
            validated[str(directory)] = "no *.payload.json file"
            code = code or ExitCode.CONFIGURATION
        for path in files:
            try:
                validated[path.name] = "valid: " + ", ".join(validate_payload(load_payload_file(path)))
            except Exception as error:
                validated[path.name] = f"{type(error).__name__}: {error}"
                code = code or classify(error).code
    report["sample_payloads"] = validated
    from stochastics_plugin.storage import probe_missing_object

    probes: dict[str, str] = {}
    try:
        probed = payload_stores() if stores is None else list(stores)
    except Exception as error:
        probed = []
        probes["(payload)"] = f"{type(error).__name__}: {error}"
        code = code or classify(error).code
    for store, prefix in probed:
        try:
            probes[store.name] = f"ok: the made-up key {probe_missing_object(store, prefix)} reads as absent"
        except Exception as error:
            probes[store.name] = f"{type(error).__name__}: {error}"
            code = code or classify(error).code
    report["store_probes"] = probes or {"(none)": "skipped: no payload (CC_PAYLOAD_ID) is configured"}
    report["result"] = "ok" if code == ExitCode.SUCCESS else f"failed (exit code {int(code)})"
    print(json.dumps(report, indent=2, sort_keys=True))
    return int(code)
