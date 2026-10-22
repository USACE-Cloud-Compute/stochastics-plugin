"""``prepare``: bind a catalog to a watershed and domain, prepare the kernels and the design, write the cache.

Engine calls: ``ResponseKernels(...).prepare()``, ``TranspositionSamplingDesign.from_dict`` and
``design.prepare``, ``TranspositionEnumeration.enumerate`` and ``save_prepared``
(``stochastics.transposition``). The summary output reports the binding, the binding fingerprint, the design's
stratum masses (the weights the fixed-quota designs assign per stratum) and the operative arrival rate.
"""

from __future__ import annotations

import json
from typing import Any

from stochastics_plugin.actions._engine import bind_geometry
from stochastics_plugin.runtime import ActionContext, ActionSpec, refusals

__all__ = ["SPEC", "run"]


def _floats(values: Any) -> list[float]:
    return [float(v) for v in values]


def run(context: ActionContext) -> None:
    """Compute the prepared-kernels cache and its summary."""
    from stochastics.transposition.designs import EnumeratedDepthDesign, TranspositionSamplingDesign
    from stochastics.transposition.enumeration import TranspositionEnumeration
    from stochastics.transposition.kernels import ResponseKernels
    from stochastics.transposition.prepared import binding_fingerprint, save_prepared

    binding = bind_geometry(context)
    with refusals("the kernel preparation"):
        kernels = ResponseKernels(binding.catalog, binding.watershed, binding.region).prepare()
    design = None
    enumeration = None
    summary: dict[str, Any] = binding.summary()
    design_document = context.attributes.get("transposition_design")
    if design_document is not None:
        with refusals("the transposition design"):
            design = TranspositionSamplingDesign.from_dict(design_document)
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
                  "HYDRO-4003", run)
