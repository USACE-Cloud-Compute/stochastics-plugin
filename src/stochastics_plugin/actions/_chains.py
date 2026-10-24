"""The nonparametric chain families of ``sample-events``: date-index chain recipes over a supplied record.

``docs/design/chain-input-contract.md`` is the specification:

- ``chain-continuous``: ``stochastics.recipe.chain_drivers.generate_continuous_met`` (design ``chain-continuous``,
  column ``chain__met``), horizons of ``horizon_years`` calendar years over a meteorologic record;
- ``chain-inflow-events``: ``generate_inflow_record_events`` (design ``chain-inflow-events``, column
  ``chain__primary``), event windows (``chain_window_steps`` in the months ``chain_months``) or horizons over an
  inflow record;
- the record is the ``record`` input, a CSV table read with ``read_csv_record`` from the table spec
  ``record_table`` (``stochastics_plugin.actions._records``); the chain settings are attributes: ``chain_method``
  (``block``, ``stationary`` or ``knn``), ``chain_years``, ``block_steps``, ``mean_block_steps``, ``circular``,
  ``neighbour_count``, ``season_window`` and ``variant_season_window`` (``{"kind": "month", "tolerance"}``,
  ``{"kind": "day-of-year", "half_width"}`` or ``{"kind": "none"}``), ``chain_features``,
  ``chain_feature_weights``, ``chain_series``, ``record_uncertainty`` and ``variant_block_steps``;
- the grid is the generator's default (the record step and the chain length) unless the payload gives
  ``time_step_hours``, ``window_steps`` and ``critical_duration_hours`` (with ``anchor_year`` and
  ``anchor_day_of_month``);
- whole run (``master-seed``) only, in any of the three modes: the chain drivers have no cloud-compute layout.

Every computation is a Stochastics call; this module reads the record and routes it.
"""

from __future__ import annotations

from typing import Any

from stochastics_plugin.actions import _records
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, refusals

__all__ = ["CHAIN_ATTRIBUTES", "CHAIN_FAMILIES", "CHAIN_INPUTS", "INFLOW_ONLY", "precheck", "read_record",
           "run", "season_window"]

CHAIN_FAMILIES = ("chain-continuous", "chain-inflow-events")
"""The chain families of ``recipe_design_family``, named as their recipe designs."""

CHAIN_ATTRIBUTES = ("record_table", "chain_method", "chain_years", "horizon_years", "horizon_start_month",
                    "chain_structure", "chain_window_steps", "chain_months", "season_window", "block_steps",
                    "mean_block_steps", "circular", "neighbour_count", "chain_features", "chain_feature_weights",
                    "chain_series", "record_uncertainty", "variant_block_steps", "variant_season_window")
"""The attributes of the chain families."""

INFLOW_ONLY = ("chain_structure", "chain_window_steps", "chain_months", "circular")
"""Chain attributes of ``chain-inflow-events`` only."""

CHAIN_INPUTS = ("record",)
"""The inputs of the chain families."""

_GRID = ("time_step_hours", "window_steps", "critical_duration_hours")


def season_window(spec: Any, name: str) -> Any:
    """Return the ``stochastics.chains.SeasonWindow`` of ``{"kind", ...}``.

    Parameters
    ----------
    spec : Any
        ``{"kind": "month", "tolerance": int}``, ``{"kind": "day-of-year", "half_width": int}`` or
        ``{"kind": "none"}``.
    name : str
        The attribute, named in errors.

    Returns
    -------
    stochastics.chains.SeasonWindow
        The window.

    Raises
    ------
    ConfigurationError
        For an unknown kind or key, or a width the engine refuses (exit 2).
    """
    from stochastics.chains import SeasonWindow

    kinds = {"month": "tolerance", "day-of-year": "half_width", "none": None}
    if not isinstance(spec, dict) or spec.get("kind") not in kinds:
        raise ConfigurationError(f"{name} must be {{kind: month | day-of-year | none, ...}}.")
    width = kinds[spec["kind"]]
    stray = sorted(set(spec) - {"kind"} - ({width} if width else set()))
    if stray:
        raise ConfigurationError(f"{name} of kind {spec['kind']!r} does not take {', '.join(stray)}.")
    with refusals(name):
        if spec["kind"] == "none":
            return SeasonWindow.none()
        factory = SeasonWindow.month if spec["kind"] == "month" else SeasonWindow.day_of_year
        return factory(int(spec[width])) if width in spec else factory()


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a chain request before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For ``seed_source`` ``seeds-json``, an attribute of another family, an inflow-only attribute on
        ``chain-continuous``, a partial grid, a missing chain method or horizon, or a malformed season window.
    """
    from stochastics_plugin.actions import _mode1, _mode2, _secondaries

    family = attributes["recipe_design_family"]
    if attributes["seed_source"] != "master-seed":
        raise ConfigurationError("The chain drivers draw a whole run in the engine layouts; they have no "
                                 "cloud-compute layout, so they run with seed_source 'master-seed' only.")
    foreign = _mode2.SST_ONLY + _mode2.MODE2_ONLY + _mode1.MODE1_ATTRIBUTES + _secondaries.SECONDARY_ATTRIBUTES
    given = _mode2.set_attributes(attributes, tuple(n for n in foreign if n not in ("anchor_year",
                                                                                    "anchor_day_of_month")))
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to another family; a {family} payload must not set them.")
    if family == "chain-continuous":
        given = _mode2.set_attributes(attributes, INFLOW_ONLY)
        if given:
            raise ConfigurationError(f"{', '.join(given)} belong to chain-inflow-events; chain-continuous simulates "
                                     "horizons.")
        if "horizon_years" not in attributes:
            raise ConfigurationError("chain-continuous needs horizon_years, the calendar years of one horizon.")
    elif "chain_method" not in attributes:
        raise ConfigurationError("chain-inflow-events needs chain_method (block, stationary or knn).")
    grid = [name for name in _GRID if name in attributes]
    if grid and len(grid) != len(_GRID):
        raise ConfigurationError(f"A chain grid needs all of {', '.join(_GRID)}; got {', '.join(grid)}.")
    for name in ("season_window", "variant_season_window"):
        if name in attributes:
            season_window(attributes[name], name)


def read_record(context: ActionContext) -> Any:
    """Read the ``record`` input with the ``record_table`` spec.

    Parameters
    ----------
    context : ActionContext
        The action's context.

    Returns
    -------
    stochastics.records.RecordSeries
        The record.

    Raises
    ------
    ConfigurationError
        Without ``record_table`` (exit 2).
    """
    if "record_table" not in context.attributes:
        raise ConfigurationError("The record input is read with the record_table spec (step_hours, units, "
                                 "time_basis, ...); give record_table.", data_source="record")
    return _records.read_record(context.input("record"), dict(context.attributes["record_table"]), "record")


def _grid(attributes: dict[str, Any]) -> Any:
    """The payload's chain grid, or None for the generator's default."""
    from stochastics.recipe import GridDeclaration

    a = attributes
    if "time_step_hours" not in a:
        return None
    options = {name: int(a[name]) for name in ("anchor_year", "anchor_day_of_month") if name in a}
    with refusals("the model grid"):
        return GridDeclaration(float(a["time_step_hours"]), int(a["window_steps"]), float(a["critical_duration_hours"]),
                               unit_system=a["unit_system"], **options)


def _options(attributes: dict[str, Any]) -> dict[str, Any]:
    """The generator keywords the attributes set (the generator's defaults otherwise)."""
    a = attributes
    options: dict[str, Any] = {"years": int(a["chain_years"]), "master_seed": int(a["master_seed"]),
                               "mode": a["uncertainty_mode"], "unit_system": a["unit_system"]}
    if a["uncertainty_mode"] == "FullUncertainty":
        options["realizations"] = int(a["realization_count"])
    names = {"chain_method": "method", "horizon_years": "horizon_years", "horizon_start_month": "horizon_start_month",
             "chain_structure": "structure", "chain_window_steps": "window_steps", "block_steps": "block_steps",
             "neighbour_count": "k", "variant_block_steps": "variant_block_steps"}
    for attribute, keyword in names.items():
        if attribute in a:
            options[keyword] = a[attribute] if attribute in ("chain_method", "chain_structure") else int(a[attribute])
    if "mean_block_steps" in a:
        options["mean_block_steps"] = float(a["mean_block_steps"])
    if "circular" in a:
        options["circular"] = bool(a["circular"])
    if "record_uncertainty" in a:
        options["record_uncertainty"] = bool(a["record_uncertainty"])
    if "chain_months" in a:
        options["months"] = [int(m) for m in a["chain_months"]]
    for attribute, keyword in (("chain_features", "features"), ("chain_series", "series")):
        if attribute in a:
            options[keyword] = list(a[attribute])
    if "chain_feature_weights" in a:
        options["feature_weights"] = [float(w) for w in a["chain_feature_weights"]]
    for attribute, keyword in (("season_window", "season_window"), ("variant_season_window", "variant_window")):
        if attribute in a:
            options[keyword] = season_window(a[attribute], attribute)
    grid = _grid(a)
    if grid is not None:
        options["grid"] = grid
    return options


def run(context: ActionContext) -> Any:
    """Generate the chain recipe of the run.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: the ``record`` input and the ``recipe`` output.

    Returns
    -------
    stochastics.recipe.model.Recipe
        The recipe written to the ``recipe`` output.
    """
    from stochastics.recipe.chain_drivers import generate_continuous_met, generate_inflow_record_events

    a = context.attributes
    from stochastics_plugin.actions import _mode1, _mode2, _secondaries

    foreign = [name for name in _mode2.SST_INPUTS + _mode1.MODE1_INPUTS + ("storm_patterns", "level_grids")
               + _secondaries.SECONDARY_INPUTS if name in context.inputs]
    if foreign:
        raise ConfigurationError(f"Inputs {', '.join(foreign)} belong to another family.", data_source=foreign[0])
    if "event_manifest" in context.outputs:
        raise ConfigurationError("A chain recipe has no event-manifest view (a storm-transposition view); the recipe "
                                 "and its chain table are the event record.", data_source="event_manifest")
    record = read_record(context)
    options = _options(a)
    generate = generate_continuous_met if a["recipe_design_family"] == "chain-continuous" else \
        generate_inflow_record_events
    with refusals(f"the {a['recipe_design_family']} recipe"):
        recipe = generate(record, **options)
    context.summary["record"] = {"record_id": record.record_id, "step_hours": record.step_hours,
                                 "length": record.length, "series": list(record.names),
                                 "fingerprints": dict(recipe.manifest.inputs.get("record_fingerprints", {}))}
    return recipe
