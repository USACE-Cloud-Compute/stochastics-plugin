"""The volume-frequency (Mode 1) family of ``sample-events``, as its input contract specifies it.

``docs/design/mode1-input-contract.md`` is the specification:

- the frequency curve is the ``frequency_curve`` record (``stochastics.frequency.curve`` 1.0,
  ``FrequencyCurve.from_json``) of the maximum average flow or volume over the critical duration, in the grid's
  unit system; a tabular curve or a stored point table is refused (``generate_volume_frequency`` takes a
  ``FrequencyCurve``);
- the hydrograph patterns are the ``hydrograph_patterns`` document (``stochastics-plugin.hydrograph-patterns`` 1.0,
  prepared on the payload's grid for ``primary_source`` by ``stochastics.hydrograph_preparation``;
  ``stochastics_plugin.actions._records``) or the ``pattern_summary`` and ``forcing_units`` documents a pattern
  holder exported (kind ``hydrograph``, one ``source`` unit), whose grid is the generator's;
- the magnitude stratification, the events per bin, the seasonality and its uncertainty, the scaling mode and the
  epistemic scheme are attributes, the model's slots the optional ``random_slots`` document;
- the generator is ``stochastics.recipe.volume.generate_volume_frequency`` in any of its three modes, whole run
  (``master-seed``) only: it has no cloud-compute layout.

Exit codes as the Mode 2 family: refusals 2, unreadable inputs 3, an unrepresentable quantile or scale factor (the
generator's bare ``RuntimeError``) 6, a recipe that does not bind to its documents 1.

Every computation is a Stochastics call; this module reads the records and routes them.
"""

from __future__ import annotations

import math
from typing import Any

from stochastics_plugin.actions import _mode2, _records
from stochastics_plugin.errors import ConfigurationError, NumericalError, PluginError
from stochastics_plugin.runtime import ActionContext, refusals

__all__ = ["MODE1_ATTRIBUTES", "MODE1_INPUTS", "precheck", "read_patterns", "run"]

MODE1_ATTRIBUTES = ("magnitude_stratification", "events_per_magnitude_bin", "seasonality_month_weights",
                    "seasonality_uncertainty", "pattern_scaling_mode", "epistemic_scheme", "model_configuration_hash",
                    "anchor_year", "anchor_day_of_month", "primary_source")
"""The attributes of the volume-frequency family beyond the shared run, seed and grid attributes."""

MODE1_INPUTS = ("frequency_curve", "hydrograph_patterns", "pattern_summary", "forcing_units", "random_slots")
"""The inputs of the volume-frequency family."""

_MODE2_ONLY = ("areal_reduction_source", "drainage_area", "hydrologic_unit_region", "areal_reduction_factor",
               "areal_reduction_uncertainty")
"""Rainfall-frequency attributes a volume-frequency payload must not set: a flow curve has no areal reduction."""

_GRID = ("time_step_hours", "window_steps", "critical_duration_hours")


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a volume-frequency request before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For an attribute of another family, ``seed_source`` ``seeds-json``, or a stratification ``from_dict``
        refuses.
    """
    given = _mode2.set_attributes(attributes, _mode2.SST_ONLY + _MODE2_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to another family; a volume-frequency payload must not "
                                 "set them.")
    if attributes["seed_source"] != "master-seed":
        raise ConfigurationError("The volume-frequency generator draws a whole run in the engine layouts; it has no "
                                 "cloud-compute layout, so it runs with seed_source 'master-seed' only.")
    _mode2.magnitude_of(attributes)


def _grid(context: ActionContext) -> Any:
    """The routing grid of a ``hydrograph_patterns`` document: the payload's grid attributes, zero offset."""
    from stochastics.recipe import GridDeclaration

    a = context.attributes
    missing = [name for name in _GRID if name not in a]
    if missing:
        raise ConfigurationError(f"hydrograph_patterns are prepared on the payload's grid: give {', '.join(missing)}.",
                                 data_source="hydrograph_patterns")
    options = {name: int(a[name]) for name in ("anchor_year", "anchor_day_of_month") if name in a}
    with refusals("the model grid"):
        return GridDeclaration(float(a["time_step_hours"]), int(a["window_steps"]),
                               float(a["critical_duration_hours"]), antecedent_offset_steps=0,
                               unit_system=a["unit_system"], **options)


def read_patterns(context: ActionContext) -> dict[str, Any]:
    """Read the grid, the unit table and the hydrograph pattern summaries of the run.

    Parameters
    ----------
    context : ActionContext
        The action's context: ``hydrograph_patterns``, or ``pattern_summary`` with ``forcing_units``.

    Returns
    -------
    dict
        ``grid``, ``units``, ``patterns`` (the summary table), ``documents`` (for the recipe's post-conditions)
        and ``prepared`` (the prepared flows of a ``hydrograph_patterns`` document, else None).

    Raises
    ------
    ConfigurationError
        For both pattern forms, neither, or the storm patterns archive.
    """
    document = context.optional_input("hydrograph_patterns")
    if "storm_patterns" in context.inputs:
        raise ConfigurationError("storm_patterns holds storm patterns; a volume-frequency run scales hydrographs "
                                 "(hydrograph_patterns, or pattern_summary with forcing_units).",
                                 data_source="storm_patterns")
    if document is not None:
        if "pattern_summary" in context.inputs or "forcing_units" in context.inputs:
            raise ConfigurationError("Give the hydrographs once: hydrograph_patterns, or pattern_summary with "
                                     "forcing_units.", data_source="hydrograph_patterns")
        grid = _grid(context)
        prepared = _records.prepared_hydrographs(document, "hydrograph_patterns", grid,
                                                 context.attributes["primary_source"])
        return {"grid": grid, "units": prepared.units, "patterns": prepared.summary, "documents": (),
                "prepared": prepared}
    if _mode2.set_attributes(context.attributes, ("primary_source",)):
        raise ConfigurationError("primary_source names the source a hydrograph_patterns document feeds; the "
                                 "forcing_units document names it otherwise.", data_source="forcing_units")
    inputs = _mode2.read_patterns(context)
    _mode2._check_grid(context.attributes, inputs["grid"])
    return {**inputs, "prepared": None}


def _curve(context: ActionContext) -> Any:
    """The ``frequency_curve`` record: a ``stochastics.frequency.curve`` record only."""
    curve, contract = _mode2.read_curve(context.input("frequency_curve"))
    if contract != "stochastics.frequency.curve":
        raise ConfigurationError(f"A volume-frequency run reads a stochastics.frequency.curve record (an average-flow "
                                 f"or volume curve); frequency_curve is {contract}.", data_source="frequency_curve")
    return curve


def _generate(**arguments: Any) -> Any:
    """Call the generator: refusals exit 2, an unrepresentable value exit 6."""
    from stochastics.recipe.volume import generate_volume_frequency

    with refusals("the volume-frequency recipe"):
        try:
            return generate_volume_frequency(**arguments)
        except PluginError:
            raise
        except (ValueError, TypeError, NotImplementedError, RecursionError):
            raise
        except RuntimeError as error:
            raise NumericalError(f"The volume-frequency generator could not represent a value: {error}") from error


def run(context: ActionContext) -> Any:
    """Generate the volume-frequency recipe of the run.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context.

    Returns
    -------
    stochastics.recipe.model.Recipe
        The recipe written to the ``recipe`` output.
    """
    a = context.attributes
    declared = [name for name in _mode2.SST_INPUTS + ("level_grids",) if name in context.inputs]
    if declared:
        raise ConfigurationError(f"Inputs {', '.join(declared)} belong to another family.", data_source=declared[0])
    if "event_manifest" in context.outputs:
        raise ConfigurationError("A volume-frequency recipe has no event-manifest view (a storm-transposition view); "
                                 "the recipe is the event record.", data_source="event_manifest")
    curve = _curve(context)
    inputs = read_patterns(context)
    weights = [float(w) for w in a["seasonality_month_weights"]]
    if not all(math.isfinite(w) for w in weights):
        raise ConfigurationError("seasonality_month_weights must be finite.")
    slots = _mode2._slots(context)
    arguments: dict[str, Any] = {
        "curve": curve, "magnitude": _mode2.magnitude_of(a), "grid": inputs["grid"], "patterns": inputs["patterns"],
        "units": inputs["units"], "events_per_bin": int(a["events_per_magnitude_bin"]),
        "master_seed": int(a["master_seed"]), "seasonality": weights, "scaling_mode": a["pattern_scaling_mode"],
        "mode": a["uncertainty_mode"], "epistemic_scheme": a["epistemic_scheme"]}
    if a["uncertainty_mode"] == "FullUncertainty":
        arguments["realizations"] = int(a["realization_count"])
    if slots is not None:
        arguments["slots"] = slots
    if "model_configuration_hash" in a:
        arguments["model_configuration_hash"] = a["model_configuration_hash"]
    if "seasonality_uncertainty" in a:
        arguments.update(_mode2._knowledge_sources(context))
    recipe = _generate(**arguments)
    _mode2._post_conditions(recipe, (*inputs["documents"], slots))
    context.summary["frequency_curve_variable"] = str(curve.variable.value)
    record = dict(recipe.manifest.inputs)
    context.summary["inputs"] = {key: record[key] for key in (
        "frequency_curve_content_hash", "frequency_ensemble_sha256", "grid_fingerprint", "unit_table_fingerprint",
        "pattern_table_sha256", "slot_table_sha256") if key in record}
    return recipe
