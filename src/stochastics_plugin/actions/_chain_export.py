"""``export-event`` for the recipes that bind no storm catalog: chain-gathered gage series and volume hydrographs.

- ``chain-gages`` (a chain recipe's event row): the record values the row's chain visits, gathered by
  ``stochastics.apply.chains.gather_chain`` (every series read at the same composed source indices; the record must
  be the one the recipe was decided on, checked by its chain fingerprint), written as HEC-DSS gage series by
  ``stochastics.exports.dss.write_gage_series``: one regular series per entry of ``chain_gage_series``
  (``{series: {variable, location, column?}}``), precipitation and temperature, at the chain's step. A horizon
  row exports its whole horizon (the chain a model simulates continuously); an event window exports the window.
  The writer takes intervals of 1 to 12 hours, the unit labels ``mm``/``in`` (precipitation) and ``K``/``DEG C``
  (temperature), and no flow series: a daily chain, other unit labels and an inflow series are refused (an inflow
  series is the stub of the missing flow gage writer, ``docs/stubs.md``).
- ``volume-hydrograph`` (a volume-frequency event's scaled inflow as an HEC-HMS gage): a stub; the export
  writers write no flow gage series (``stochastics.exports.dss.GAGE_VARIABLES``).

Every computation is a Stochastics call; this module routes the recipe and the record into them.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["CATALOG_FREE_FORMATS", "FLOW_GAGE_ISSUE", "precheck", "requested", "run"]

CATALOG_FREE_FORMATS = ("chain-gages", "volume-hydrograph")
"""The export formats of recipes that bind no storm catalog; they are exported alone."""

FLOW_GAGE_ISSUE = "issue to be assigned"
"""The issue that delivers a flow variable of the DSS gage writer (none is filed yet)."""

_FLOW_GAGES = "a flow variable of stochastics.exports.dss.write_gage_series (GAGE_VARIABLES holds precipitation and " \
              "temperature)"
_GAGE_VARIABLES = ("precipitation", "temperature", "flow")


def requested(attributes: dict[str, Any]) -> bool:
    """Return whether the request exports a catalog-free format.

    Parameters
    ----------
    attributes : dict
        The validated attributes.

    Returns
    -------
    bool
        True when ``export_formats`` names ``chain-gages`` or ``volume-hydrograph``.
    """
    return any(f in CATALOG_FREE_FORMATS for f in attributes["export_formats"])


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a catalog-free request before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes.

    Raises
    ------
    UnsupportedRequestError
        For ``volume-hydrograph`` and an inflow series among ``chain_gage_series`` (no flow gage writer).
    ConfigurationError
        For a catalog-free format beside another format, ``chain-gages`` without ``event_index``,
        ``chain_gage_series`` or ``record_table``, or a malformed series entry.
    """
    formats = list(attributes["export_formats"])
    if len(formats) != 1:
        raise ConfigurationError(f"{', '.join(f for f in formats if f in CATALOG_FREE_FORMATS)} exports a recipe that "
                                 "binds no storm catalog; request it alone.")
    if formats[0] == "volume-hydrograph":
        raise UnsupportedRequestError("volume-hydrograph writes a volume-frequency event's scaled inflow hydrograph as "
                                      "an HEC-HMS gage series.", issue=FLOW_GAGE_ISSUE, missing=_FLOW_GAGES)
    missing = [name for name in ("event_index", "chain_gage_series", "record_table") if name not in attributes]
    if missing:
        raise ConfigurationError(f"chain-gages needs {', '.join(missing)}.")
    series = attributes["chain_gage_series"]
    if not isinstance(series, dict) or not series:
        raise ConfigurationError("chain_gage_series maps each record series to {variable, location, column?}.")
    for name, entry in series.items():
        if not isinstance(entry, dict) or set(entry) - {"variable", "location", "column"} \
                or entry.get("variable") not in _GAGE_VARIABLES or not entry.get("location"):
            raise ConfigurationError(f"chain_gage_series[{name!r}] must be {{variable: precipitation | temperature, "
                                     "location, column?}.")
        if entry["variable"] == "flow":
            raise UnsupportedRequestError(f"chain_gage_series[{name!r}] is an inflow series.", issue=FLOW_GAGE_ISSUE,
                                          missing=_FLOW_GAGES)


def _gathered(context: ActionContext, recipe: Any, row: int, names: list[str]) -> Any:
    """Gather the row's chain over the ``record`` input (``gather_chain``)."""
    from stochastics.apply.chains import gather_chain

    from stochastics_plugin.actions._records import read_record

    a = context.attributes
    record = read_record(context.input("record"), dict(a["record_table"]), "record")
    options: dict[str, Any] = {}
    for attribute, keyword in (("chain_features", "features"), ("chain_series", "series")):
        if attribute in a:
            options[keyword] = list(a[attribute])
    with reading_input("record"):
        return gather_chain(recipe, record, row, names=names, **options)


def _write(path: Path, gathered: Any, entries: dict[str, Any], variable: str, attributes: dict[str, Any],
           append: bool) -> list[str]:
    """Write the gathered series of one variable (``write_gage_series``); return the pathnames."""
    import numpy as np
    from stochastics.exports.dss import write_gage_series
    from stochastics.identity import datetime_from_ticks

    chosen = {name: entry for name, entry in entries.items() if entry["variable"] == variable}
    if not chosen:
        return []
    units = {gathered.units[name] for name in chosen}
    if len(units) != 1:
        raise ConfigurationError(f"The {variable} series of chain_gage_series carry different units "
                                 f"({', '.join(sorted(units))}); one DSS write takes one unit.")
    values = np.stack([np.asarray(gathered.series(name, entry.get("column")), dtype=np.float64)
                       for name, entry in chosen.items()])
    step = gathered.step_hours
    if not float(step).is_integer():
        raise ConfigurationError(f"The chain step ({step} hours) is not a whole number of hours; the DSS gage writer "
                                 "takes intervals of 1 to 12 hours.")
    output = None
    if variable == "precipitation" and "gage_output_unit" in attributes:
        output = attributes["gage_output_unit"]
    with refusals(f"the {variable} gage series"):
        return list(write_gage_series(
            path, window_start=datetime_from_ticks(int(gathered.start_ticks)), values=values,
            locations=[entry["location"] for entry in chosen.values()], variable=variable, value_unit=units.pop(),
            output_unit=output, basin=attributes["gage_basin_name"], version=attributes["gage_version"],
            interval_hours=int(step), append=append))


def run(context: ActionContext) -> None:
    """Write the ``chain-gages`` series of the requested event row.

    Parameters
    ----------
    context : ActionContext
        The ``export-event`` context: the ``recipe`` and ``record`` inputs and the ``event_products`` output.
    """
    from stochastics.recipe.parquet import read_recipe

    a = context.attributes
    if "catalog" in context.inputs:
        raise ConfigurationError("chain-gages exports a chain recipe, which binds no storm catalog.",
                                 data_source="catalog")
    if "record" not in context.inputs:
        raise ConfigurationError("chain-gages gathers the record the recipe was decided on: give the record input.",
                                 data_source="record")
    with reading_input("recipe"):
        recipe = read_recipe(context.input("recipe"))
    design = recipe.manifest.design
    if not design.startswith("chain-"):
        raise InputError(f"chain-gages exports a chain recipe; the recipe's design is {design!r}.",
                         data_source="recipe")
    from stochastics_plugin.actions.export_event import _row_index

    row = _row_index(a)
    if row >= recipe.manifest.counts.realizations * recipe.manifest.counts.events_per_realization:
        raise ConfigurationError(f"Event row {row} lies outside the recipe.")
    entries = dict(a["chain_gage_series"])
    gathered = _gathered(context, recipe, row, sorted(entries))
    target = context.output("event_products") / "chain-gages"
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{a['output_stem']}-event-{row}.dss"
    names = _write(path, gathered, entries, "precipitation", a, append=False)
    names += _write(path, gathered, entries, "temperature", a, append=bool(names))
    context.summary.update({
        "formats": ["chain-gages"], "files": [f"chain-gages/{path.name}"], "pathnames": names,
        "recipe_fingerprint": recipe.manifest.fingerprint, "event_row": row,
        "chain": {"chain_id": gathered.group.chain_id, "steps": gathered.steps, "step_hours": gathered.step_hours,
                  "rows": [int(i) for i in gathered.group.event_indices]}})
