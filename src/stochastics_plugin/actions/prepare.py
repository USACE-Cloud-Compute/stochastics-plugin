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
``stochastics.normalization.isopercentile`` 1.0, path ``record``): the catalog blob cannot carry the record yet, so
it travels beside the blob. ``sample-events`` samples the normalized blob, and ``export-event`` reads the record
to normalize the exported storms exactly once. A catalog that already carries a climatology adjustment is refused
(the ratio would be applied twice).
"""

from __future__ import annotations

import json
from typing import Any

from stochastics_plugin.actions._engine import bind_geometry, design_sub_basins, load_catalog, normal_grid_margin
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["SPEC", "normalization_record_text", "run"]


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
        normal = read_normal_grid(normal_path, catalog.grid, duration_hours=float(a["normal_grid_duration_hours"]),
                                  annual_exceedance_probability=float(a["normal_grid_annual_exceedance_probability"]),
                                  units=a["normal_grid_units"], resampling=a["normal_grid_resampling"],
                                  band=int(a["normal_grid_band"]), margin_cells=margin)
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


def run(context: ActionContext) -> None:
    """Compute the prepared-kernels cache and its summary.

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
