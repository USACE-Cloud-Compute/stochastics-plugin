"""``prepare``: bind a catalog to a watershed and domain, prepare the kernels and the design, write the cache.

Engine calls: ``ResponseKernels(...).prepare()``, ``TranspositionSamplingDesign.from_dict`` and
``design.prepare``, ``TranspositionEnumeration.enumerate`` and ``save_prepared``
(``stochastics.transposition``). The summary output reports the binding, the binding fingerprint, the design's
stratum masses (the weights the fixed-quota designs assign per stratum) and the operative arrival rate. The
kernels of a ``ParametricTranspositionDesign`` bind the watershed as their one sub-basin
(``stochastics_plugin.actions._engine.design_sub_basins``), the partition its storm scaler needs.

Isopercentile normalization (optional): with a ``normal_grid`` input (a precipitation-frequency raster such as
the Atlas 14 72-hour 1-percent grid), the catalog is normalized first: ``read_normal_grid`` warps the raster onto
the catalog grid and ``normalize_catalog`` divides the storm blocks by it and makes it the catalog's
climatology-adjustment grid (``stochastics.normalization``). The kernels, the design and the cache are prepared on
the normalized catalog, which is written as the ``normalized_catalog`` output (``write_catalog_blob``, with the
source blob's provenance, source ranks and validity grid) together with its record (contract
``stochastics.normalization.isopercentile`` 2.0 (1.0 read), path ``record``): the catalog blob cannot carry the record yet, so
it travels beside the blob. ``sample-events`` samples the normalized blob, and ``export-event`` reads the record
to normalize the exported storms exactly once. A catalog that already carries a climatology adjustment is refused
(the ratio would be applied twice).

A study bundle (optional, in place of the catalog and polygons): with a ``study_bundle`` input, the folder the
Stochastics study runner writes (``stochastics.recipe.study.read_study_bundle``), ``prepare`` reads and verifies the
bundle and writes the ``bundle_receipt`` output: the arm, the rate and how it was set, the storm law, every bundle
file's SHA-256 and the normalization record. No kernel cache is written; ``sample-events`` (``study-recipe``) composes
from the bundle itself. A bundle whose catalog Stochastics normalized (``applied_by: stochastics``) reaches HEC-HMS with
no bias grid, unlike a model's own normalized met file, because its storms are already scaled.
"""

from __future__ import annotations

import json
from typing import Any

from stochastics_plugin.actions._engine import bind_geometry, design_sub_basins, load_catalog, normal_grid_margin
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["BUNDLE_INPUT", "RECEIPT_FORMAT", "RECEIPT_OUTPUT", "SPEC", "normalization_record_text", "run"]


def normalization_record_text(record: Any) -> str:
    """Return the normalization record file's text.

    Parameters
    ----------
    record : stochastics.normalization.IsopercentileNormalization
        The record of the normalized catalog (``NormalizedCatalog.record``).

    Returns
    -------
    str
        ``to_dict()`` as JSON in its field order, with two-space indentation and a final line feed.
    """
    return json.dumps(record.to_dict(), indent=2) + "\n"


def _normalize(context: ActionContext) -> tuple[Any, Any] | None:
    """Normalize the catalog by the normal grid and write the normalized blob and its record; None without one."""
    normal_path = context.optional_input("normal_grid")
    if normal_path is None:
        if context.has_output("normalized_catalog"):
            raise ConfigurationError("The normalized_catalog output needs the normal_grid input.",
                                     data_source="normal_grid")
        return None
    if not context.has_output("normalized_catalog", "record"):
        raise ConfigurationError("Normalizing the catalog writes the normalized_catalog output (default: the blob; "
                                 "record: its normalization record).", data_source="normalized_catalog")
    from stochastics.catalog.blob import BlobProvenance, read_blob_header, write_catalog_blob
    from stochastics.normalization import normalize_catalog, read_normal_grid

    a = context.attributes
    catalog, header, data_valid = load_catalog(context.input("catalog"))
    with reading_input("catalog"):
        provenance = read_blob_header(context.input("catalog")).provenance
    margin = normal_grid_margin(a, bind_geometry(context, (catalog, data_valid)).region)
    with reading_input("normal_grid"):
        statistic = a.get("normal_grid_statistic", "quantile")
        aep = a.get("normal_grid_annual_exceedance_probability")
        if (statistic == "quantile") != (aep is not None):
            raise ConfigurationError("normal_grid_annual_exceedance_probability is required for a quantile normal grid and "
                                     "refused for a mean-annual-maximum one, which has no AEP.",
                                     data_source="normal_grid_annual_exceedance_probability")
        normal = read_normal_grid(normal_path, catalog.grid, duration_hours=float(a["normal_grid_duration_hours"]),
                                  annual_exceedance_probability=None if aep is None else float(aep),
                                  units=a["normal_grid_units"], resampling=a["normal_grid_resampling"],
                                  band=int(a["normal_grid_band"]), margin_cells=margin, statistic=statistic)
    with refusals("the isopercentile normalization"):
        result = normalize_catalog(catalog, normal, applied_by=a["normalization_applied_by"],
                                   ratio_direction=a["normalization_ratio_direction"])
        record_name = context.output_keys["normalized_catalog"]["record"].rsplit("/", 1)[-1]
        selection = f"{provenance['selection']}; isopercentile-normalized (record {record_name})"
        # The source blob's provenance is kept; the writer records itself as the generator.
        fields = {name: provenance[name] for name in ("decode", "resample", "inputs_fingerprint",
                                                      "geometry_fingerprint") if name in provenance}
        ranks = [entry.source_rank for entry in header]
        write_catalog_blob(result.catalog, context.output("normalized_catalog"),
                           provenance=BlobProvenance(selection=selection, **fields),
                           source_ranks=None if any(rank is None for rank in ranks) else ranks, data_valid=data_valid)
    record = result.record
    context.output("normalized_catalog", "record").write_bytes(normalization_record_text(record).encode("utf-8"))
    context.summary["normalization"] = {
        "applied_by": record.applied_by, "ratio_direction": record.ratio_direction,
        "normal_grid_fingerprint": record.normal_grid_fingerprint, "normal_grid_margin_cells": margin,
        "normal_grid_file_sha256": record.normal_grid_file_sha256,
        "source_catalog_fingerprint": record.source_catalog_fingerprint,
        "normalized_catalog_fingerprint": record.normalized_catalog_fingerprint}
    return result.catalog, data_valid


def _floats(values: Any) -> list[float]:
    return [float(v) for v in values]


BUNDLE_INPUT = "study_bundle"
"""The study-bundle input (kind ``study-bundle``)."""

RECEIPT_OUTPUT = "bundle_receipt"
"""The bundle receipt output."""

RECEIPT_FORMAT = "stochastics-plugin.bundle-receipt"
"""The bundle receipt's format identifier (version ``1.0``)."""


def _bundle_receipt(context: ActionContext) -> None:
    """Read and verify a study bundle and write its receipt."""
    from stochastics.recipe.study import read_study_bundle

    from stochastics_plugin.validation import load_schema

    foreign = [name for name in ("catalog", "watershed", "transposition_domain", "normal_grid")
               if name in context.inputs]

    declared = load_schema("prepare")["properties"]["attributes"]["properties"]
    binding = ("transposition_design", "include_enumeration", "coverage_tolerance", "restrict_domain_to_observed_cells",
               "polygon_coordinate_reference_system")
    foreign += [name for name, value in context.attributes.items()
                if (name in binding or name.startswith(("normalization_", "normal_grid_")))
                and ("default" not in declared.get(name, {}) or value != declared[name]["default"])]
    if foreign or context.has_output("prepared") or context.has_output("normalized_catalog"):
        names = foreign or [n for n in ("prepared", "normalized_catalog") if context.has_output(n)]
        raise ConfigurationError(f"{', '.join(names)} belong to a catalog binding; with {BUNDLE_INPUT} prepare "
                                 "reads the bundle alone (its normalization is the study's).", data_source=names[0])
    with reading_input(BUNDLE_INPUT), refusals("the study bundle"):
        bundle = read_study_bundle(context.input(BUNDLE_INPUT))
    options = bundle.options
    record = bundle.normalization
    receipt: dict[str, Any] = {
        "format": RECEIPT_FORMAT, "version": "1.0", "arm": bundle.arm, "arrival_rate": bundle.arrival_rate,
        "arrival_rate_kind": options.arrivals.rate, "storm_law": options.storm_sampling.law,
        "critical_duration_hours": float(options.critical_duration_hours), "storms": len(bundle.catalog.storms),
        "catalog_content_fingerprint": bundle.catalog.content_fingerprint,
        "temperature": bundle.temperature is not None, "lapse_rate": bundle.lapse_rate is not None,
        "sub_basins": list(bundle.geometry.names), "normal_grid": bundle.normal_grid_name,
        "normalization": None if record is None else {
            "applied_by": record.applied_by, "ratio_direction": record.ratio_direction,
            "normal_grid_fingerprint": record.normal_grid_fingerprint,
            "normal_grid_file_sha256": record.normal_grid_file_sha256,
            "source_catalog_fingerprint": record.source_catalog_fingerprint,
            "hms_bias_grid": record.applied_by == "hec_hms"},
        "files": dict(bundle.files)}
    with refusals("writing the bundle receipt"):
        context.output(RECEIPT_OUTPUT).write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n",
                                                  encoding="utf-8", newline="\n")
    context.summary.update({key: receipt[key] for key in ("arm", "arrival_rate", "arrival_rate_kind", "storm_law",
                                                          "storms", "normal_grid", "normalization")})


def run(context: ActionContext) -> None:
    """Compute the prepared-kernels cache and its summary, or a study bundle's receipt.

    Parameters
    ----------
    context : ActionContext
        The ``prepare`` context: the ``catalog``, ``watershed`` and ``transposition_domain`` inputs (and
        ``normal_grid``), and the ``prepared`` output.
    """
    from stochastics.transposition.designs import EnumeratedDepthDesign, TranspositionSamplingDesign
    from stochastics.transposition.enumeration import TranspositionEnumeration
    from stochastics.transposition.kernels import ResponseKernels
    from stochastics.transposition.prepared import binding_fingerprint, save_prepared

    if BUNDLE_INPUT in context.inputs:
        _bundle_receipt(context)
        return
    binding = bind_geometry(context, _normalize(context))
    design = None
    design_document = context.attributes.get("transposition_design")
    if design_document is not None:
        with refusals("the transposition design", parsing=True):
            design = TranspositionSamplingDesign.from_dict(design_document)
    with refusals("the kernel preparation"):
        kernels = ResponseKernels(binding.catalog, binding.watershed, binding.region,
                                  design_sub_basins(binding, design)).prepare()
    enumeration = None
    summary: dict[str, Any] = binding.summary()
    if design is not None:
        with refusals("the transposition design"):
            if isinstance(design, EnumeratedDepthDesign) or context.attributes["include_enumeration"]:
                enumeration = TranspositionEnumeration.enumerate(kernels)
            design.prepare(binding.catalog, kernels)
        summary["design"] = design.to_dict()
        summary["stratum_masses"] = _floats(design.stratum_masses)
    elif context.attributes["include_enumeration"]:
        with refusals("the enumeration"):
            enumeration = TranspositionEnumeration.enumerate(kernels)
    stored_design = design if isinstance(design, EnumeratedDepthDesign) else None
    with refusals("writing the prepared-kernels cache"):
        manifest = save_prepared(kernels, context.output("prepared"), enumeration, stored_design)
    summary.update({"binding_fingerprint": binding_fingerprint(kernels),
                    "operative_arrival_rate": float(binding.catalog.operative_arrival_rate),
                    "record_years": float(binding.catalog.record_years),
                    "prepared_contract": manifest.get("contract"), "prepared_version": manifest.get("version"),
                    "has_enumeration": enumeration is not None, "stores_design": stored_design is not None})
    context.summary.update(summary)
    if context.has_output("prepared", "summary"):
        context.output("prepared", "summary").write_text(
            json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


SPEC = ActionSpec("prepare", "Prepare placements, kernels and design weights for a catalog and watershed.",
                  run)
