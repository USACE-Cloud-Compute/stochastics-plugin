"""The rainfall-frequency (Mode 2) family of ``sample-events``, as its input contract specifies it.

``docs/design/mode2-input-contract.md`` is the specification:

- the frequency curve is the ``frequency_curve`` record, dispatched on its ``contract`` field
  (``stochastics.frequency.curve`` 1.0 ``FrequencyCurve.from_json``, ``stochastics.frequency.tabular`` 1.0
  ``TabularFrequencyCurve.from_json``, ``stochastics.recipe.stored-point-mean`` 1.0
  ``StoredPointMean.from_document``, ``stochastics.recipe.stored-point-table`` 1.0
  ``StoredPointMedian.from_document``; anything else is an input error, exit 3). The plugin never estimates a curve;
- the patterns are the ``storm_patterns`` archive (``PatternsArchive.read``, ``.prepared``) or the
  ``pattern_summary`` and ``forcing_units`` documents (``ForcingUnitsDocument.read``,
  ``PatternSummaryDocument.read(units=)``); their grid is the generator's grid (payload grid attributes must
  match);
- the magnitude stratification, the areal reduction (``none``, ``nureg-cr7271-table`` through
  ``estimate_areal_reduction``, or ``supplied``) and the seasonality are attributes;
- one job decides the whole run at ``master_seed`` in any of the three modes; a cloud-compute run slices that
  recipe for its event jobs (``sample-events`` ``recipe_slices``);
- the exit codes of contract section 4: precheck and generation refusals 2, unreadable inputs 3, an unrepresentable
  quantile or scale (the engine's ``UnrepresentableQuantileError``, or the generator's bare ``RuntimeError``) 6, a
  written recipe that does not bind to its
  inputs 1.

Every computation is a Stochastics call; this module reads the records and routes them.
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, NumericalError, PluginError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["CURVE_CONTRACTS", "MODE2_ONLY", "SST_ONLY", "magnitude_of", "precheck", "precheck_shared", "read_curve",
           "read_patterns", "run", "set_attributes"]

SST_ONLY = ("transposition_design", "events_per_stratum", "catalog_uncertainty", "knowledge_group_count",
            "minimum_basin_depth", "basin_hit_probability", "realizations_per_chunk",
            "polygon_coordinate_reference_system", "coverage_tolerance", "restrict_domain_to_observed_cells",
            "antecedent_offset_steps", "transposition_generator", "event_sampler", "event_count", "below_threshold",
            "parent_strata", "synthetic_years")
"""Storm-transposition attributes a rainfall-frequency payload must not set (contract §3.1)."""

MODE2_ONLY = ("magnitude_stratification", "events_per_magnitude_bin", "seasonality_month_weights",
              "seasonality_uncertainty", "areal_reduction_source", "drainage_area", "hydrologic_unit_region",
              "areal_reduction_factor", "areal_reduction_uncertainty", "pattern_scaling_mode", "epistemic_scheme",
              "model_configuration_hash", "anchor_year", "anchor_day_of_month", "sampling_plan")
"""Rainfall-frequency attributes a storm-transposition payload must not set."""

SST_INPUTS = ("catalog", "watershed", "transposition_domain", "prepared")
MODE2_INPUTS = ("frequency_curve", "storm_patterns", "pattern_summary", "forcing_units", "random_slots",
                "level_grids", "sampling_plan")

CURVE_CONTRACTS = {
    "stochastics.frequency.curve": "1.0",
    "stochastics.frequency.tabular": "1.0",
    "stochastics.recipe.stored-point-mean": "1.0",
    "stochastics.recipe.stored-point-table": "1.0",
}
"""The frequency-curve records the plugin accepts, by contract identifier and version (contract §2.1)."""


def set_attributes(attributes: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    """Return the attributes among ``names`` that are given and differ from their schema default.

    Parameters
    ----------
    attributes : dict
        The validated ``sample-events`` attributes, defaults included.
    names : tuple of str
        The attribute names to look for.

    Returns
    -------
    list of str
        The names, in the order given, of the attributes the payload set to a value other than the default.
    """
    from stochastics_plugin.validation import load_schema

    declared = load_schema("sample-events")["properties"]["attributes"]["properties"]
    given = []
    for name in names:
        if name in attributes and ("default" not in declared[name] or attributes[name] != declared[name]["default"]):
            given.append(name)
    return given


def magnitude_of(attributes: dict[str, Any]) -> Any:
    """Return the ``MagnitudeStratification`` the ``magnitude_stratification`` attribute describes.

    Parameters
    ----------
    attributes : dict
        The validated attributes.

    Returns
    -------
    stochastics.sampling.stratify.MagnitudeStratification
        The stratification, read with ``from_dict``.

    Raises
    ------
    ConfigurationError
        When ``from_dict`` refuses the object.
    """
    from stochastics.sampling.stratify import MagnitudeStratification

    with refusals("magnitude_stratification", parsing=True):
        return MagnitudeStratification.from_dict(dict(attributes["magnitude_stratification"]))


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a rainfall-frequency request the contract's precheck rows (§4) refuse.

    Parameters
    ----------
    attributes : dict
        The validated attributes.

    Raises
    ------
    ConfigurationError
        For a storm-transposition attribute, inconsistent areal-reduction attributes, a stratification
        ``from_dict`` refuses, or a CC event outside the run (exit 2).
    """
    precheck_shared(attributes)
    magnitude_of(attributes)


def precheck_shared(attributes: dict[str, Any], family: str = "rainfall-frequency") -> None:
    """The precheck rows the rainfall families share: no storm-transposition attribute, a consistent areal reduction.

    Parameters
    ----------
    attributes : dict
        The validated attributes.
    family : str, default "rainfall-frequency"
        The payload's family, named in the refusal.

    Raises
    ------
    ConfigurationError
        For a storm-transposition attribute or inconsistent areal-reduction attributes (exit 2).
    """
    given = set_attributes(attributes, SST_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to the storm-transposition family; a {family} payload "
                                 "must not set them.")
    source = attributes["areal_reduction_source"]
    companions = {"none": (), "nureg-cr7271-table": ("drainage_area", "hydrologic_unit_region"),
                  "supplied": ("areal_reduction_factor",)}
    stray = [name for name in ("drainage_area", "hydrologic_unit_region", "areal_reduction_factor")
             if name in attributes and name not in companions[source]]
    if stray:
        raise ConfigurationError(f"{', '.join(stray)} do not apply to areal_reduction_source {source!r}.")
    if source == "none" and "areal_reduction_uncertainty" in attributes:
        raise ConfigurationError("areal_reduction_uncertainty needs a point curve with an areal reduction factor; "
                                 "areal_reduction_source is 'none'.")


# -- inputs ------------------------------------------------------------------------------------------------------


def read_curve(path: Path) -> tuple[Any, str]:
    """Read the ``frequency_curve`` record by its ``contract`` field.

    Parameters
    ----------
    path : pathlib.Path
        The local copy of the record.

    Returns
    -------
    tuple
        ``(curve, contract)``: the Stochastics curve object (``FrequencyCurve``, ``TabularFrequencyCurve``,
        ``StoredPointMean`` or ``StoredPointMedian``) and the record's contract identifier.

    Raises
    ------
    InputError
        For a record that is not JSON, names another contract or version, or fails its reader (exit 3).
    """
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.frequency.tabular import TabularFrequencyCurve
    from stochastics.recipe.point_table import StoredPointMedian
    from stochastics.recipe.rainfall import StoredPointMean

    with reading_input("frequency_curve"):
        text = path.read_bytes().decode("utf-8")
        document = json.loads(text)
        if not isinstance(document, dict):
            raise ValueError("the record is not a JSON object.")
        contract, version = document.get("contract"), document.get("version")
        if contract not in CURVE_CONTRACTS or CURVE_CONTRACTS[contract] != version:
            known = ", ".join(f"{c} {v}" for c, v in CURVE_CONTRACTS.items())
            raise ValueError(f"contract {contract!r} version {version!r} is not a frequency-curve record the plugin "
                             f"reads ({known}).")
        if contract == "stochastics.frequency.curve":
            return FrequencyCurve.from_json(text), contract
        if contract == "stochastics.frequency.tabular":
            return TabularFrequencyCurve.from_json(text), contract
        if contract == "stochastics.recipe.stored-point-mean":
            return StoredPointMean.from_document(document), contract
        return StoredPointMedian.from_document(document), contract


def read_patterns(context: ActionContext) -> dict[str, Any]:
    """Read the grid, units and pattern summary of the run, from the archive or from the two documents.

    Parameters
    ----------
    context : ActionContext
        The action's context: the ``storm_patterns`` input, or the ``pattern_summary`` and ``forcing_units``
        inputs.

    Returns
    -------
    dict
        ``grid``, ``units``, ``patterns`` and ``documents`` (the summary and units documents, for the recipe's
        post-conditions).
    """
    from stochastics.contracts import ForcingUnitsDocument, PatternsArchive, PatternSummaryDocument

    archive = context.optional_input("storm_patterns")
    summary_path = context.optional_input("pattern_summary")
    units_path = context.optional_input("forcing_units")
    if archive is not None and (summary_path is not None or units_path is not None):
        raise ConfigurationError("Give the patterns once: storm_patterns, or pattern_summary with forcing_units.",
                                 data_source="storm_patterns")
    if archive is not None:
        with reading_input("storm_patterns"):
            prepared = PatternsArchive.read(archive).prepared
            producer = {"name": "stochastics-plugin sample-events (patterns archive)"}
            units = ForcingUnitsDocument(prepared.grid, prepared.units, producer)
            summary = PatternSummaryDocument.from_prepared(prepared, producer)
        return {"grid": prepared.grid, "units": prepared.units, "patterns": prepared.summary,
                "documents": (summary, units)}
    if summary_path is None or units_path is None:
        raise ConfigurationError("rainfall-frequency needs the patterns: the storm_patterns archive, or "
                                 "pattern_summary with forcing_units.", data_source="pattern_summary")
    with reading_input("forcing_units"):
        units = ForcingUnitsDocument.read(units_path)
    with reading_input("pattern_summary"):
        summary = PatternSummaryDocument.read(summary_path, units=units)
    return {"grid": summary.grid, "units": units.units, "patterns": summary.summary, "documents": (summary, units)}


def _check_grid(attributes: dict[str, Any], grid: Any) -> None:
    """Refuse payload grid attributes that differ from the pattern documents' grid (contract question 6)."""
    fields = {"time_step_hours": float, "window_steps": int, "critical_duration_hours": float, "anchor_year": int,
              "anchor_day_of_month": int}
    differ = [f"{name} {attributes[name]!r} (grid {getattr(grid, name)!r})" for name, kind in fields.items()
              if name in attributes and kind(attributes[name]) != kind(getattr(grid, name))]
    if attributes["unit_system"] != grid.unit_system:
        differ.append(f"unit_system {attributes['unit_system']!r} (grid {grid.unit_system!r})")
    if differ:
        raise ConfigurationError("The payload's grid attributes differ from the pattern documents' grid: "
                                 + "; ".join(differ) + ".", data_source="pattern_summary")


def _areal_reduction(context: ActionContext, unit_system: str) -> Any:
    from stochastics.frequency.arf_table import ArealReductionFactor, estimate_areal_reduction

    a = context.attributes
    source = a["areal_reduction_source"]
    if source == "none":
        return None
    if source == "supplied":
        with refusals("areal_reduction_factor", parsing=True):
            return ArealReductionFactor.from_dict(dict(a["areal_reduction_factor"]))
    region = a["hydrologic_unit_region"]
    region = int(region) if str(region).isdigit() else region
    with refusals("the NUREG/CR-7271 areal-reduction estimate"):
        factor, warnings = estimate_areal_reduction(float(a["drainage_area"]), region, unit_system)
    context.summary["areal_reduction_warnings"] = list(warnings)
    return factor


def _knowledge_sources(context: ActionContext) -> dict[str, Any]:
    from stochastics.frequency.arf_table import ArealReductionSource
    from stochastics.knowledge.sources import SeasonalitySource

    a = context.attributes
    options: dict[str, Any] = {}
    if "areal_reduction_uncertainty" in a:
        with refusals("areal_reduction_uncertainty", parsing=True):
            options["areal_reduction_uncertainty"] = ArealReductionSource.from_dict(
                dict(a["areal_reduction_uncertainty"]))
    if "seasonality_uncertainty" in a:
        document = dict(a["seasonality_uncertainty"])
        kind = document.pop("type")
        allowed = {"WilsonScore": {"month_counts", "confidence_level"}, "Dirichlet": {"alpha"}}.get(kind, set())
        if set(document) - allowed:
            raise ConfigurationError(f"seasonality_uncertainty {kind!r} takes {sorted(allowed)}; got "
                                     f"{sorted(document)}.")
        with refusals("seasonality_uncertainty"):
            options["seasonality_uncertainty"] = SeasonalitySource(kind, **document)
    return options


def _slots(context: ActionContext) -> Any:
    from stochastics.contracts import RandomSlotsDocument

    path = context.optional_input("random_slots")
    if path is None:
        return None
    with reading_input("random_slots"):
        document = RandomSlotsDocument.read(path)
    declared = context.attributes.get("model_configuration_hash")
    if declared is not None and document.model_configuration_hash not in (None, declared):
        raise ConfigurationError(f"model_configuration_hash {declared} differs from the random_slots document's "
                                 f"{document.model_configuration_hash}.", data_source="random_slots")
    return document


def _level_grids(context: ActionContext) -> Any:
    path = context.optional_input("level_grids")
    if path is None:
        return None
    if context.attributes["uncertainty_mode"] != "FullUncertainty":
        raise ConfigurationError("level_grids belongs to a FullUncertainty recipe (contract question 14).",
                                 data_source="level_grids")
    with reading_input("level_grids"):
        grids = json.loads(path.read_bytes().decode("utf-8"))
        if not isinstance(grids, list):
            raise ValueError("level_grids must be a JSON list of {target, levels}.")
    return grids


def _generate(**arguments: Any) -> Any:
    """Call the generator: refusals and unsupported requests exit 2, an unrepresentable value exit 6.

    An unrepresentable value is a bare ``RuntimeError``; a ``RecursionError`` keeps exit 1.
    """
    from stochastics.recipe.rainfall import generate_rainfall_frequency

    with refusals("the rainfall-frequency recipe"):
        try:
            return generate_rainfall_frequency(**arguments)
        except PluginError:
            raise
        except (ValueError, TypeError, NotImplementedError, RecursionError):
            # A refusal (exit 2), an unsupported request (NotImplementedError, exit 2) and a defect
            # (RecursionError, exit 1) are RuntimeErrors or ValueErrors that are not unrepresentable values.
            raise
        except RuntimeError as error:
            raise NumericalError(f"The rainfall-frequency generator could not represent a value: {error}") \
                from error


def _post_conditions(recipe: Any, documents: tuple[Any, ...]) -> None:
    """The written recipe must bind to its inputs (``check_recipe``); a failure is a defect (exit 1)."""
    for document in documents:
        if document is None:
            continue
        try:
            document.check_recipe(recipe)
        except (ValueError, TypeError) as error:
            raise PluginError(f"The generated recipe does not bind to its {type(document).__name__}: {error}") \
                from error


def run(context: ActionContext) -> Any:
    """Generate the rainfall-frequency recipe of the run (whole run) or of one CC event.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: the validated attributes, the inputs and the ``recipe`` output.

    Returns
    -------
    stochastics.recipe.model.Recipe
        The recipe written to the ``recipe`` output.
    """
    a = context.attributes
    declared = [name for name in SST_INPUTS if name in context.inputs]
    if declared:
        raise ConfigurationError(f"Inputs {', '.join(declared)} belong to the storm-transposition family.",
                                 data_source=declared[0])
    if "event_manifest" in context.outputs:
        raise ConfigurationError("A rainfall-frequency recipe has no event-manifest view (a storm-transposition "
                                 "view); the recipe is the event record (contract question 13).",
                                 data_source="event_manifest")
    curve, contract = read_curve(context.input("frequency_curve"))
    inputs = read_patterns(context)
    grid = inputs["grid"]
    _check_grid(a, grid)
    magnitude = magnitude_of(a)
    events_per_bin = int(a["events_per_magnitude_bin"])
    weights = [float(w) for w in a["seasonality_month_weights"]]
    if not all(math.isfinite(w) for w in weights):
        raise ConfigurationError("seasonality_month_weights must be finite.")
    slots = _slots(context)
    arguments: dict[str, Any] = {
        "curve": curve, "magnitude": magnitude, "grid": grid, "patterns": inputs["patterns"], "units": inputs["units"],
        "events_per_bin": events_per_bin, "seasonality": weights, "areal_reduction": _areal_reduction(context,
                                                                                                    grid.unit_system),
        "scaling_mode": a["pattern_scaling_mode"], "mode": a["uncertainty_mode"],
        "epistemic_scheme": a["epistemic_scheme"], **_knowledge_sources(context)}
    if slots is not None:
        arguments["slots"] = slots
    if "model_configuration_hash" in a:
        arguments["model_configuration_hash"] = a["model_configuration_hash"]
    level_grids = _level_grids(context)
    if level_grids is not None:
        arguments["level_grids"] = level_grids
    arguments["master_seed"] = int(a["master_seed"])
    plan_input = context.optional_input("sampling_plan")
    if plan_input is not None and "sampling_plan" in a:
        raise ConfigurationError("sampling_plan settings and a sampling_plan file cannot both be supplied.")
    if plan_input is not None:
        from stochastics.sampling.plan import SamplingPlan
        with reading_input("sampling_plan"):
            arguments["sampling_plan"] = SamplingPlan.read(plan_input)
    elif "sampling_plan" in a:
        arguments["sampling_plan"] = dict(a["sampling_plan"])
    if "sampling_plan" in context.outputs and "sampling_plan" not in arguments:
        raise ConfigurationError("A sampling_plan output requires plan settings or a plan input.")
    if a["uncertainty_mode"] == "FullUncertainty":
        arguments["realizations"] = int(a["realization_count"])
    recipe = _generate(**arguments)
    _post_conditions(recipe, (*inputs["documents"], slots))
    if "sampling_plan" in arguments:
        from stochastics.sampling.plan import SamplingPlan
        plan = SamplingPlan.from_document(recipe.manifest.inputs["sampling_plan"])
        context.summary["sampling_plan_identity"] = plan.identity
        if "sampling_plan" in context.outputs:
            plan.write(context.output("sampling_plan"))
    context.summary["frequency_curve_contract"] = contract
    inputs_record = dict(recipe.manifest.inputs)
    context.summary["inputs"] = {key: inputs_record[key] for key in (
        "frequency_curve_content_hash", "frequency_ensemble_sha256", "grid_fingerprint", "unit_table_fingerprint",
        "pattern_table_sha256", "slot_table_sha256") if key in inputs_record}
    return recipe

