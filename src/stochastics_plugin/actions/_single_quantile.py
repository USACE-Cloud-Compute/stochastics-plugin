"""The rainfall single-quantile family of ``sample-events``: R events at one AEP.

``stochastics.recipe.single_quantile.generate_rainfall_single_quantile`` places every event at one annual exceedance
probability, ``single_quantile_aep``: each at its realization's quantile of the depth curve. It shares the
rainfall-frequency inputs (``frequency_curve``, the patterns, the areal reduction and the seasonality,
``stochastics_plugin.actions._mode2``) and none of its sampling design:

- R, the number of events, is ``events_per_magnitude_bin`` in ``PointEstimate`` (the one bin is the one quantile)
  and ``realization_count`` in ``FullUncertainty`` (one event per realization);
- the magnitude stratification, the seasonality uncertainty, the sampling plan, the epistemic scheme, the random
  slots and the level grids are refused (exit 2), as is a curve other than a ``stochastics.frequency.curve`` record;
- an R outside the RRFT sampling range (Stochastics' ``RrftBoundsWarning``) is logged and recorded in the summary,
  never refused.

The run's frequency is not a curve but a distribution: ``assemble-frequency`` summarizes its responses as one
(``stochastics.postprocess.distribution.summarize_single_quantile``). Exit codes as the Mode 2 family: refusals 2,
unreadable inputs 3, an unrepresentable quantile 6, a recipe that does not bind to its documents 1.
"""

from __future__ import annotations

import logging
import math
import warnings
from typing import Any

from stochastics_plugin.actions import _mode2
from stochastics_plugin.errors import ConfigurationError, NumericalError, PluginError
from stochastics_plugin.runtime import ActionContext, refusals

__all__ = ["FAMILY", "SINGLE_QUANTILE_ATTRIBUTES", "precheck", "run"]

log = logging.getLogger(__name__)

FAMILY = "rainfall-single-quantile"
"""The ``recipe_design_family`` value."""

SINGLE_QUANTILE_ATTRIBUTES = ("single_quantile_aep",)
"""The family's own attributes."""

_NOT_TAKEN = ("magnitude_stratification", "seasonality_uncertainty", "areal_reduction_uncertainty",
              "pattern_scaling_mode", "epistemic_scheme", "model_configuration_hash", "sampling_plan")
"""Rainfall-frequency attributes the single-quantile generator does not take."""

_NOT_TAKEN_INPUTS = ("random_slots", "level_grids", "sampling_plan")
"""Rainfall-frequency inputs the single-quantile generator does not take."""


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a single-quantile request before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a storm-transposition attribute, an attribute of the rainfall-frequency design, inconsistent
        areal-reduction attributes, or an event count given in the wrong attribute for the mode.
    """
    if attributes["uncertainty_mode"] not in ("PointEstimate", "FullUncertainty"):
        raise ConfigurationError(f"A {FAMILY} run is PointEstimate or FullUncertainty; with one event per realization "
                                 f"Predictive is FullUncertainty (uncertainty_mode is "
                                 f"{attributes['uncertainty_mode']}).")
    _mode2.precheck_shared(attributes, FAMILY)
    given = _mode2.set_attributes(attributes, _NOT_TAKEN)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to the rainfall-frequency design; a {FAMILY} run places "
                                 "every event at single_quantile_aep.")
    if attributes["uncertainty_mode"] == "FullUncertainty":
        if "events_per_magnitude_bin" in attributes:
            raise ConfigurationError(f"A FullUncertainty {FAMILY} run holds one event per realization: "
                                     "realization_count gives the events; events_per_magnitude_bin does not apply.")
    elif "events_per_magnitude_bin" not in attributes:
        raise ConfigurationError(f"A {attributes['uncertainty_mode']} {FAMILY} run needs events_per_magnitude_bin, its "
                                 "number of events at the one quantile.")


def run(context: ActionContext) -> Any:
    """Generate the single-quantile recipe of the run.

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
    declared = [name for name in _mode2.SST_INPUTS + _NOT_TAKEN_INPUTS if name in context.inputs]
    if declared:
        raise ConfigurationError(f"Inputs {', '.join(declared)} do not apply to a {FAMILY} run.",
                                 data_source=declared[0])
    if "event_manifest" in context.outputs:
        raise ConfigurationError(f"A {FAMILY} recipe has no event-manifest view; the recipe is the event record.",
                                 data_source="event_manifest")
    curve, contract = _mode2.read_curve(context.input("frequency_curve"))
    if contract != "stochastics.frequency.curve":
        raise ConfigurationError(f"A {FAMILY} run reads a stochastics.frequency.curve record (the generator takes a "
                                 f"FrequencyCurve); frequency_curve is {contract}.", data_source="frequency_curve")
    inputs = _mode2.read_patterns(context)
    grid = inputs["grid"]
    _mode2._check_grid(a, grid)
    seasonality = None
    if "seasonality_month_weights" in a:
        seasonality = [float(w) for w in a["seasonality_month_weights"]]
        if not all(math.isfinite(w) for w in seasonality):
            raise ConfigurationError("seasonality_month_weights must be finite.")
    mode = a["uncertainty_mode"]
    events = int(a["realization_count"]) if mode == "FullUncertainty" else int(a["events_per_magnitude_bin"])
    arguments = {"curve": curve, "aep": float(a["single_quantile_aep"]), "realizations": events,
                 "patterns": inputs["patterns"], "grid": grid, "units": inputs["units"],
                 "master_seed": int(a["master_seed"]), "mode": mode, "seasonality": seasonality,
                 "areal_reduction": _mode2._areal_reduction(context, grid.unit_system)}
    recipe = _generate(context, **arguments)
    _mode2._post_conditions(recipe, inputs["documents"])
    context.summary["frequency_curve_contract"] = contract
    context.summary["single_quantile_aep"] = arguments["aep"]
    return recipe


def _generate(context: ActionContext, **arguments: Any) -> Any:
    """Call the generator: refusals exit 2, an unrepresentable value exit 6; RRFT bound warnings are logged."""
    from stochastics.recipe.single_quantile import generate_rainfall_single_quantile

    caught: list[warnings.WarningMessage] = []
    try:
        with refusals(f"the {FAMILY} recipe"), warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            try:
                return generate_rainfall_single_quantile(**arguments)
            except PluginError:
                raise
            except (ValueError, TypeError, NotImplementedError, RecursionError):
                raise
            except RuntimeError as error:
                raise NumericalError(f"The {FAMILY} generator could not represent a value: {error}") from error
    finally:
        notes = [str(item.message) for item in caught if type(item.message).__name__ == "RrftBoundsWarning"]
        for note in notes:
            log.warning("%s", note)
        if notes:
            context.summary["rrft_bounds_warnings"] = notes
        for item in caught:  # every other warning reaches the caller as the generator raised it
            if type(item.message).__name__ != "RrftBoundsWarning":
                warnings.warn_explicit(item.message, item.category, item.filename, item.lineno)
