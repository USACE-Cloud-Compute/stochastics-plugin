"""``export-event`` for the recipes that bind no storm catalog: chain-gathered gage series and volume hydrographs.

- ``chain-gages`` (a chain recipe's event row): the record values the row's chain visits, gathered by
  ``stochastics.apply.chains.gather_chain`` (every series read at the same composed source indices; the record must
  be the one the recipe was decided on, checked by its chain fingerprint), written as HEC-DSS gage series: one
  regular series per entry of ``chain_gage_series`` (``{series: {variable, location, column?, data_type?}}``) at the
  chain's step. Precipitation and temperature go through ``stochastics.exports.dss.write_gage_series`` (intervals of
  1 to 12 hours, the unit labels ``mm``/``in`` and ``K``/``DEG C``); flow, the series of an inflow record, through
  ``write_gage_series(variable="flow")`` (intervals of one minute to one day, cfs or cubic metres per second), as
  ``PER-AVER`` step means by default (the record readers return step means) or ``INST-VAL`` (``data_type``). A
  horizon row exports its whole horizon (the chain a model simulates continuously); an event window exports the
  window.
- ``volume-hydrograph`` (a volume-frequency event): the scaled inflow hydrograph of the recipe's primary source,
  materialized by ``stochastics.apply.hydrograph.write_volume_event`` from the ``hydrograph_patterns`` document the
  recipe was decided on (prepared on the recipe's own grid), written by ``write_gage_series`` as an ``INST-VAL``
  flow series stamped at each step start from the row's ``event_start`` (a prepared step value is the flow at the
  step's start, and HEC-HMS's own flow gages are ``INST-VAL``). Every secondary source the recipe decides is written
  beside it, each at its ``secondary_gages`` location, by ``stochastics.apply.secondaries``: a copula-linked
  secondary's own pattern (``secondary_patterns``, prepared as sample-events prepared it, on the secondary's own
  critical duration) scaled by its recorded factor, and a seasonal secondary's ``record`` series gathered at its
  chain through any record variant (read with ``record_table``, whose chain fingerprint must be the recipe's), each
  stamped like the primary.

Beside the DSS file each format writes the HEC-HMS gage file that names its precipitation and flow series
(``stochastics.exports.hms_gage.write_gage_file``, ``External DSS``, one variant over the window
``flow_series_window`` gives); a source element reads its flow gage through ``Flow Method: GAGE_FLOW``. The gage
file needs ``gage_modified_time`` (byte-stable output), which is required whenever a flow series is written. With a
``control_specification`` input, its start and end are rewritten (``stochastics.exports.hms_met.rewrite_control``)
to the window every written series covers. Temperature gages are not listed in the gage file (no reference shows
their HEC-HMS 4.13 layout); the summary says so.

Every computation is a Stochastics call; this module routes the recipe, the record and the documents into them.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["CATALOG_FREE_FORMATS", "FLOW_DATA_TYPES", "precheck", "requested", "run"]

log = logging.getLogger("stochastics_plugin.export_event")

CATALOG_FREE_FORMATS = ("chain-gages", "volume-hydrograph")
"""The export formats of recipes that bind no storm catalog; they are exported alone."""

FLOW_DATA_TYPES = ("PER-AVER", "INST-VAL")
"""The data types of a chain's flow series: step means (the default) or instantaneous values at each step start."""

_GAGE_VARIABLES = ("precipitation", "temperature", "flow")
_ENTRY_KEYS = {"variable", "location", "column", "data_type"}
_GAGE_SEPARATOR = "\\"
_SECONDARY_GAGE_KEYS = {"location", "series", "scaling_mode"}
_SCALING_MODES = ("entire_pattern", "peak_duration_window")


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


def _flows_requested(attributes: dict[str, Any]) -> bool:
    """Whether the request writes a flow series."""
    if attributes["export_formats"][0] == "volume-hydrograph":
        return True
    return any(entry["variable"] == "flow" for entry in attributes["chain_gage_series"].values())


def _modified_time(attributes: dict[str, Any]) -> datetime | None:
    """The gage file's modified time: ``gage_modified_time`` converted to UTC in whole seconds, or None."""
    text = attributes.get("gage_modified_time")
    if text is None:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise ConfigurationError(f"gage_modified_time {text!r} is not an ISO 8601 date and time.") from None
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(microsecond=0)


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a catalog-free request before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes.

    Raises
    ------
    UnsupportedRequestError
        When this Stochastics build lacks the flow-series or gage-file writer, or the secondary apply kernels, the
        request needs.
    ConfigurationError
        For a catalog-free format beside another format; ``chain-gages`` without ``event_index``,
        ``chain_gage_series`` or ``record_table``, or with a malformed series entry; ``volume-hydrograph`` without
        ``event_index``; a flow series without ``gage_modified_time``; or a modified time that is not ISO 8601.
    """
    from stochastics_plugin.actions.export_event import engine_module

    formats = list(attributes["export_formats"])
    if len(formats) != 1:
        raise ConfigurationError(f"{', '.join(f for f in formats if f in CATALOG_FREE_FORMATS)} exports a recipe that "
                                 "binds no storm catalog; request it alone.")
    if formats[0] == "volume-hydrograph":
        if "event_index" not in attributes:
            raise ConfigurationError("volume-hydrograph needs event_index.")
        engine_module("secondary-apply")
        gages = attributes.get("secondary_gages", {})
        for token, entry in (gages.items() if isinstance(gages, dict) else [("", None)]):
            if not isinstance(entry, dict) or set(entry) - _SECONDARY_GAGE_KEYS or not entry.get("location") \
                    or entry.get("scaling_mode", "entire_pattern") not in _SCALING_MODES:
                raise ConfigurationError(f"secondary_gages[{token!r}] must be {{location, series?, scaling_mode?: "
                                         "entire_pattern | peak_duration_window}.")
    elif "secondary_gages" in attributes:
        raise ConfigurationError("secondary_gages names the secondary sources of volume-hydrograph.")
    else:
        missing = [name for name in ("event_index", "chain_gage_series", "record_table") if name not in attributes]
        if missing:
            raise ConfigurationError(f"chain-gages needs {', '.join(missing)}.")
        series = attributes["chain_gage_series"]
        if not isinstance(series, dict) or not series:
            raise ConfigurationError("chain_gage_series maps each record series to {variable, location, column?, "
                                     "data_type?}.")
        for name, entry in series.items():
            if not isinstance(entry, dict) or set(entry) - _ENTRY_KEYS or entry.get("variable") not in _GAGE_VARIABLES \
                    or not entry.get("location"):
                raise ConfigurationError(f"chain_gage_series[{name!r}] must be {{variable: precipitation | temperature "
                                         "| flow, location, column?, data_type?}.")
            if "data_type" in entry and (entry["variable"] != "flow" or entry["data_type"] not in FLOW_DATA_TYPES):
                raise ConfigurationError(f"chain_gage_series[{name!r}]: data_type is one of {FLOW_DATA_TYPES} and "
                                         "belongs to a flow series only.")
    modified = _modified_time(attributes)
    if _flows_requested(attributes):
        engine_module("flow-series")
        engine_module("hms-gage")
        if modified is None:
            raise ConfigurationError(f"{formats[0]} writes the HEC-HMS gage file that names its flow series: give "
                                     "gage_modified_time (the file is byte-stable only with a given time).")
    elif modified is not None:
        engine_module("hms-gage")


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


def _chain_values(gathered: Any, chosen: dict[str, Any], variable: str) -> tuple[Any, str]:
    """The stacked series of one variable's entries and their one unit label."""
    import numpy as np

    units = {gathered.units[name] for name in chosen}
    if len(units) != 1:
        raise ConfigurationError(f"The {variable} series of chain_gage_series carry different units "
                                 f"({', '.join(sorted(units))}); one DSS write takes one unit.")
    values = np.stack([np.asarray(gathered.series(name, entry.get("column")), dtype=np.float64)
                       for name, entry in chosen.items()])
    return values, units.pop()


def _write(path: Path, gathered: Any, entries: dict[str, Any], variable: str, attributes: dict[str, Any],
           append: bool) -> list[dict[str, Any]]:
    """Write the gathered precipitation or temperature series (``write_gage_series``); return the written series."""
    from stochastics.exports.dss import write_gage_series
    from stochastics.identity import datetime_from_ticks

    chosen = {name: entry for name, entry in entries.items() if entry["variable"] == variable}
    if not chosen:
        return []
    values, unit = _chain_values(gathered, chosen, variable)
    step = gathered.step_hours
    if not float(step).is_integer():
        raise ConfigurationError(f"The chain step ({step} hours) is not a whole number of hours; the DSS gage writer "
                                 "takes intervals of 1 to 12 hours.")
    output = None
    if variable == "precipitation" and "gage_output_unit" in attributes:
        output = attributes["gage_output_unit"]
    start = datetime_from_ticks(int(gathered.start_ticks))
    locations = [entry["location"] for entry in chosen.values()]
    with refusals(f"the {variable} gage series"):
        pathnames = write_gage_series(
            path, window_start=start, values=values, locations=locations, variable=variable, value_unit=unit,
            output_unit=output, basin=attributes["gage_basin_name"], version=attributes["gage_version"],
            interval_hours=int(step), append=append)
    window = _period_window(start, values.shape[1], float(step)) if variable == "precipitation" else None
    return [{"variable": variable, "location": location, "pathname": pathname, "window": window}
            for location, pathname in zip(locations, pathnames, strict=True)]


def _period_window(start: datetime, steps: int, step_hours: float) -> tuple[datetime, datetime]:
    """The window of period data (a PER-CUM depth covers its whole step, as a PER-AVER flow does)."""
    from stochastics.exports.dss import flow_series_window

    with refusals("the gage window"):
        return flow_series_window(start, steps, interval_hours=step_hours, data_type="PER-AVER")


def _write_flows(path: Path, gathered: Any, entries: dict[str, Any], attributes: dict[str, Any],
                 append: bool) -> list[dict[str, Any]]:
    """Write gathered flows through the shared gage API, grouped by data type; return the written series."""
    from stochastics.exports.dss import flow_series_window, write_gage_series
    from stochastics.identity import datetime_from_ticks

    start = datetime_from_ticks(int(gathered.start_ticks))
    written: list[dict[str, Any]] = []
    for data_type in FLOW_DATA_TYPES:
        chosen = {name: entry for name, entry in entries.items()
                  if entry["variable"] == "flow" and entry.get("data_type", FLOW_DATA_TYPES[0]) == data_type}
        if not chosen:
            continue
        values, unit = _chain_values(gathered, chosen, "flow")
        locations = [entry["location"] for entry in chosen.values()]
        with refusals("the flow series"):
            pathnames = write_gage_series(
                path, variable="flow", window_start=start, values=values, locations=locations,
                value_unit=unit, data_type=data_type,
                basin=attributes["gage_basin_name"], version=attributes["gage_version"],
                interval_hours=float(gathered.step_hours), append=append or bool(written))
            window = flow_series_window(start, values.shape[1], interval_hours=float(gathered.step_hours),
                                        data_type=data_type)
        written += [{"variable": "flow", "location": location, "pathname": pathname, "window": window,
                     "data_type": data_type} for location, pathname in zip(locations, pathnames, strict=True)]
    return written


def _hec_text(context: ActionContext, target: Path, dss_path: Path, written: list[dict[str, Any]]) -> list[str]:
    """Write the gage file of the written series and, with a ``control_specification``, the rewritten control."""
    a = context.attributes
    files: list[str] = []
    modified = _modified_time(a)
    listed = [entry for entry in written if entry["variable"] in ("precipitation", "flow")]
    if modified is not None and listed:
        from stochastics.exports.hms_gage import GageRecord, write_gage_file

        with refusals("the gage file"):
            records = [GageRecord(name=entry["location"],
                                  gage_type="Flow" if entry["variable"] == "flow" else "Precipitation",
                                  dss_file_name=f"{a['gage_dss_directory']}{_GAGE_SEPARATOR}{dss_path.name}",
                                  dss_pathname=entry["pathname"], windows=[entry["window"]]) for entry in listed]
            text = write_gage_file(records, manager_name=a.get("gage_manager_name", a["output_stem"]),
                                   modified=modified, filepath_separator=_GAGE_SEPARATOR)
        gage = target / f"{dss_path.stem}.gage"
        gage.write_bytes(text.encode("utf-8"))
        files.append(gage.name)
        # HEC-HMS reads the gage file, so the export carries the provisional HEC-HMS contract qualification.
        from stochastics_plugin.actions._rainfall_export import QUALIFICATION

        context.summary["qualification"] = QUALIFICATION
        omitted = [entry["location"] for entry in written if entry["variable"] == "temperature"]
        if omitted:
            context.summary["gage_file_omits_temperature"] = omitted
    control_path = context.optional_input("control_specification")
    if control_path is not None:
        from stochastics.exports.hms_met import rewrite_control

        from stochastics_plugin.actions.export_event import _read_text

        windows = [entry["window"] for entry in written if entry["window"] is not None]
        if not windows:
            raise ConfigurationError("The control specification is rewritten to the window of the precipitation and "
                                     "flow series; this export writes neither.", data_source="control_specification")
        start, end = max(w[0] for w in windows), min(w[1] for w in windows)
        with refusals("the control specification"):
            control = rewrite_control(_read_text(control_path, "control_specification"), start=start, end=end)
        (target / control_path.name).write_bytes(control.encode("utf-8"))
        files.append(control_path.name)
        context.summary["control"] = {"start": start.isoformat(), "end": end.isoformat()}
    return files


def _summary_series(written: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The written series as summary entries (windows as ISO text)."""
    return [{**entry, "window": None if entry["window"] is None else
             [entry["window"][0].isoformat(), entry["window"][1].isoformat()]} for entry in written]


def _run_chain(context: ActionContext, recipe: Any, row: int, root: Path, summary: dict[str, Any]) -> None:
    """Write the ``chain-gages`` series of the requested event row below ``root``, its fields into ``summary``."""
    a = context.attributes
    if "record" not in context.inputs:
        raise ConfigurationError("chain-gages gathers the record the recipe was decided on: give the record input.",
                                 data_source="record")
    design = recipe.manifest.design
    if not design.startswith("chain-"):
        raise InputError(f"chain-gages exports a chain recipe; the recipe's design is {design!r}.",
                         data_source="recipe")
    entries = dict(a["chain_gage_series"])
    gathered = _gathered(context, recipe, row, sorted(entries))
    target = root / "chain-gages"
    target.mkdir(parents=True, exist_ok=True)
    path = target / f"{a['output_stem']}-event-{row}.dss"
    written = _write(path, gathered, entries, "precipitation", a, append=False)
    written += _write(path, gathered, entries, "temperature", a, append=bool(written))
    written += _write_flows(path, gathered, entries, a, append=bool(written))
    files = [f"chain-gages/{path.name}"] + [f"chain-gages/{name}"
                                            for name in _hec_text(context, target, path, written)]
    summary.update({
        "formats": ["chain-gages"], "files": files, "pathnames": [entry["pathname"] for entry in written],
        "series": _summary_series(written), "recipe_fingerprint": recipe.manifest.fingerprint, "event_row": row,
        "chain": {"chain_id": gathered.group.chain_id, "steps": gathered.steps, "step_hours": gathered.step_hours,
                  "rows": [int(i) for i in gathered.group.event_indices]}})


def _secondary_inflows(context: ActionContext, recipe: Any, row: int, decided: dict[str, str]) -> list[Any]:
    """Each decided secondary's inflow of the row (``stochastics.apply.secondaries``), in declaration order."""
    import json

    import numpy as np
    from stochastics.apply.secondaries import write_copula_secondary_event, write_seasonal_secondary_event

    from stochastics_plugin.actions._records import chain_record, prepare_document, read_record
    from stochastics_plugin.actions.export_event import _required_input

    a = context.attributes
    gages = dict(a.get("secondary_gages") or {})
    missing, extra = sorted(set(decided) - set(gages)), sorted(set(gages) - set(decided))
    if missing or extra:
        raise ConfigurationError(f"secondary_gages names each secondary the recipe decides once: missing "
                                 f"{missing or 'none'}, not decided {extra or 'none'}.")
    seasonal = [token for token, option in decided.items() if option != "copula-linked"]
    if "record" in context.inputs and not seasonal:
        raise ConfigurationError("volume-hydrograph reads a record only for seasonal secondaries; this recipe has "
                                 "none.", data_source="record")
    grid = recipe.manifest.grid
    unit = recipe.patterns["value_unit"][0]
    record = series_record = None
    if seasonal:
        if "record_table" not in a:
            raise ConfigurationError("The seasonal secondaries gather the secondary record: give record_table, the "
                                     "spec sample-events read it with.")
        series_record = read_record(_required_input(context, "record"), dict(a["record_table"]), "record")
        record = chain_record(series_record, dict(a["record_table"]), "record")
    documents = None
    inflows = []
    for token, option in decided.items():
        entry = gages[token]
        inflow = np.empty(grid.window_steps, dtype=np.float64)
        if option == "copula-linked":
            if documents is None:
                with reading_input("secondary_patterns"):
                    documents = json.loads(_required_input(context, "secondary_patterns").read_text(encoding="utf-8"))
                    if not isinstance(documents, dict):
                        raise ValueError("secondary_patterns must map each content token to a hydrograph patterns "
                                         "document.")
            if token not in documents:
                raise InputError(f"secondary_patterns holds no hydrograph patterns for {token!r}.",
                                 data_source="secondary_patterns")
            # Prepared as sample-events prepared them for the decision (the recipe's grid at the secondary's own
            # critical duration, as the engine prepares a secondary pattern set), so the pattern table binds.
            duration = recipe.manifest.configuration["secondaries"]["declarations"][token]["critical_duration_hours"]
            with refusals(f"secondary {token}: critical_duration_hours"):
                own = replace(grid, critical_duration_hours=float(duration))
            prepared = prepare_document(documents[token], "secondary_patterns", own, token)
            with refusals(f"secondary {token}"):
                write_copula_secondary_event(recipe, row, token, prepared, inflow,
                                             scaling_mode=entry.get("scaling_mode", "entire_pattern"))
        else:
            names = list(series_record.names)
            name = entry.get("series", names[0] if len(names) == 1 else None)
            if name not in names:
                raise ConfigurationError(f"secondary_gages[{token!r}].series names the record series this secondary "
                                         f"gathers; the record holds {names}.")
            if series_record.units[name] != unit:
                raise ConfigurationError(f"secondary_gages[{token!r}]: the record series {name!r} is in "
                                         f"{series_record.units[name]}; the grid's flows are in {unit}.")
            values = np.ascontiguousarray(series_record.values[name], dtype=np.float64)
            with refusals(f"secondary {token}"):
                write_seasonal_secondary_event(recipe, row, token, values, inflow, record=record)
        inflows.append((entry["location"], token, option, inflow))
    return inflows


def _run_volume(context: ActionContext, recipe: Any, row: int, root: Path, summary: dict[str, Any]) -> None:
    """Write the ``volume-hydrograph`` flow series of the requested event row (the primary and every secondary) below
    ``root``, its fields into ``summary``."""
    import json

    import numpy as np
    from stochastics.apply.hydrograph import write_volume_event
    from stochastics.apply.secondaries import secondary_sources
    from stochastics.exports.dss import flow_series_window, write_gage_series
    from stochastics.hydrograph_preparation import flow_unit

    from stochastics_plugin.actions._records import prepared_hydrographs
    from stochastics_plugin.actions.export_event import _event, _required_input

    a = context.attributes
    manifest = recipe.manifest
    if manifest.design != "volume-frequency":
        raise InputError(f"volume-hydrograph exports a volume-frequency recipe; the recipe's design is "
                         f"{manifest.design!r}.", data_source="recipe")
    with refusals("the recipe's secondaries"):
        decided = secondary_sources(recipe)
    event = _event(recipe, row)
    target = root / "volume-hydrograph"
    target.mkdir(parents=True, exist_ok=True)
    if event.status != 0:
        notice = {"event_index": row, "status": event.status, "formats": ["volume-hydrograph"]}
        log.warning("event %d is not routed (status %d): volume-hydrograph not written", row, event.status)
        path = target / f"{a['output_stem']}-event-{row}.not-routed.json"
        path.write_text(json.dumps(notice, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        summary.update({"formats": ["volume-hydrograph"], "files": [f"volume-hydrograph/{path.name}"],
                        "not_routed": notice, "recipe_fingerprint": manifest.fingerprint, "event_row": row})
        return
    grid = manifest.grid
    source = str(recipe.units["name"][0])
    prepared = prepared_hydrographs(_required_input(context, "hydrograph_patterns"), "hydrograph_patterns", grid,
                                    source)
    inflow = np.empty(grid.window_steps, dtype=np.float64)
    with refusals("the volume-frequency event"):
        write_volume_event(recipe, row, prepared, inflow)
    sources = [(a.get("gage_location", source), None, "primary", inflow)]
    sources += _secondary_inflows(context, recipe, row, decided)
    locations = [location for location, *_ in sources]
    if len(set(locations)) != len(locations):
        raise ConfigurationError(f"Every source needs its own gage location; got {locations}.")
    unit = flow_unit(grid.unit_system)
    path = target / f"{a['output_stem']}-event-{row}.dss"
    with refusals("the flow series"):
        pathnames = write_gage_series(path, variable="flow", window_start=event.event_start,
                                      values=np.stack([values for *_, values in sources]), locations=locations,
                                      value_unit=unit, data_type="INST-VAL", basin=a["gage_basin_name"],
                                      version=a["gage_version"], interval_hours=grid.time_step_hours)
        window = flow_series_window(event.event_start, grid.window_steps, interval_hours=grid.time_step_hours)
    written = [{"variable": "flow", "location": location, "pathname": pathname, "window": window,
                "data_type": "INST-VAL", "source": "primary" if token is None else token, "option": option}
               for (location, token, option, _), pathname in zip(sources, pathnames, strict=True)]
    files = [f"volume-hydrograph/{path.name}"] + [f"volume-hydrograph/{name}"
                                                   for name in _hec_text(context, target, path, written)]
    summary.update({
        "formats": ["volume-hydrograph"], "files": files, "pathnames": list(pathnames),
        "series": _summary_series(written), "recipe_fingerprint": manifest.fingerprint, "event_row": row,
        "primary_source": source, "flow_unit": unit, "steps": grid.window_steps, "step_hours": grid.time_step_hours})


def run(context: ActionContext, plan: Any) -> None:
    """Write the ``chain-gages`` or ``volume-hydrograph`` export of the requested row or of the planned job's rows.

    Parameters
    ----------
    context : ActionContext
        The ``export-event`` context: the ``recipe`` (or ``recipe_slices``) input, the ``record`` input
        (``chain-gages``, and the seasonal secondaries of ``volume-hydrograph``), the ``hydrograph_patterns`` and
        ``secondary_patterns`` inputs (``volume-hydrograph``), the optional ``control_specification``, and the
        ``event_products`` output.
    plan : stochastics_plugin.actions.export_event.Planned
        The recipe (or the event job's rows view) and the rows to export.
    """
    from stochastics_plugin.actions.export_event import _row_index

    a = context.attributes
    export_format = a["export_formats"][0]
    if "catalog" in context.inputs:
        raise ConfigurationError(f"{export_format} exports a recipe that binds no storm catalog.",
                                 data_source="catalog")
    recipe = plan.recipe
    root = context.output("event_products")
    if plan.rows is None:
        row = _row_index(a)
        if row >= recipe.manifest.counts.realizations * recipe.manifest.counts.events_per_realization:
            raise ConfigurationError(f"Event row {row} lies outside the recipe.")
        units = [(row, root)]
    elif len(plan.rows) == 1:
        units = [(plan.rows[0], root)]
    else:
        units = [(row, root / f"row-{row}") for row in plan.rows]
    write = _run_volume if export_format == "volume-hydrograph" else _run_chain
    summaries = []
    for row, directory in units:
        summary: dict[str, Any] = {}
        write(context, recipe, row, directory, summary)
        summaries.append(summary)
    if len(units) == 1:
        context.summary.update(summaries[0])
    else:
        context.summary.update({"formats": [export_format], "rows": plan.rows, "events": summaries,
                                "recipe_fingerprint": recipe.manifest.fingerprint})
    if plan.job is not None:
        context.summary["job"] = {"job": plan.job, "rows": plan.rows, "first_job_number": plan.first_job_number}
