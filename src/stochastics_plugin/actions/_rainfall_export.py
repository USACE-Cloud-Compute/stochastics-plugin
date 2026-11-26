"""Deliver decided Mode 2 precipitation through a checked gage meteorologic model.

The delivery is provisional: the HEC-HMS export contract awaits confirmation by HEC, so the run report and every
``delivery.json`` record the qualification ``provisional-hms-contract``.

``specified_hyetograph_met`` is the library helper of on-ramp D (Mode 2 through hms-runner, whose model need not
carry a meteorologic model): it writes a recipe's Specified-Hyetograph meteorologic model from nothing, every
sub-basin bound to its gage, one that ``run``'s checks accept. ``export-event``'s ``hms-specified-hyetograph``
format calls it (wired by that action).
"""

import json
import re
from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["GAGE_ROUTE_FORMATS", "QUALIFICATION", "precheck", "requested", "run", "specified_hyetograph_met"]

QUALIFICATION = "provisional-hms-contract"
"""The qualification the run report and ``delivery.json`` record: the HEC-HMS export contract awaits confirmation by
HEC (``export_event.QUALIFICATION``)."""

GAGE_ROUTE_FORMATS = ("hms-gage-dss", "hms-specified-hyetograph")
"""The Mode 2 gage formats: the gage DSS, ``.gage`` file, control and ``delivery.json``, with the meteorologic model
supplied (``hms-gage-dss``, the ``meteorologic_model`` input) or written (``hms-specified-hyetograph``,
``specified_hyetograph_met`` as ``<hms_met_name>.met``)."""


def specified_hyetograph_met(recipe: Any, rainfall_gages: dict[str, str], *, name: str, modified: datetime,
                             basin_models: Sequence[str] = ()) -> str:
    """Write the Specified-Hyetograph meteorologic model of a rainfall-frequency recipe.

    Every forcing unit's sub-basin (the recipe's unit ``name``) takes the gage ``rainfall_gages`` assigns its
    ``unit_id``, in the recipe's unit order, in the recipe's unit system, with depth overrides off
    (``stochastics.exports.hms_met.write_specified_hyetograph_met``). The text is the meteorologic model ``run``
    checks, so the gage DSS, the gage file and this model deliver the event together.

    Parameters
    ----------
    recipe : stochastics.recipe.model.Recipe
        The rainfall-frequency recipe.
    rainfall_gages : dict
        Every recipe ``unit_id`` (as text) to its gage name (the ``rainfall_gages`` attribute).
    name : str
        The meteorologic model's name.
    modified : datetime.datetime
        The modified date and time written on every block (``gage_modified_time``), so the file is deterministic.
    basin_models : sequence of str, optional
        The basin models the model is used with (``Use Basin Model`` lines).

    Returns
    -------
    str
        The file text, CRLF line endings (write it as bytes).

    Raises
    ------
    InputError
        If ``rainfall_gages`` does not name every recipe forcing unit exactly once (exit 3).
    ConfigurationError
        If Stochastics refuses a name (a line break, no sub-basin; exit 2).
    """
    from stochastics.exports.hms_met import write_specified_hyetograph_met

    units = recipe.units
    if set(rainfall_gages) != {str(unit) for unit in units["unit_id"]}:
        raise InputError("rainfall_gages must name every recipe forcing unit exactly once.",
                         data_source="rainfall_gages")
    subbasins = {str(subbasin): rainfall_gages[str(unit)]
                 for subbasin, unit in zip(units["name"], units["unit_id"], strict=True)}
    unit_system = "Metric" if recipe.manifest.grid.unit_system == "Metric" else "English"
    with refusals("the Specified-Hyetograph meteorologic model"):
        return write_specified_hyetograph_met(name, subbasins, modified=modified, unit_system=unit_system,
                                              basin_models=tuple(basin_models))


def requested(attributes: dict[str, Any]) -> bool:
    """Return whether the request names the catalog-free Mode 2 profile.

    Parameters
    ----------
    attributes : dict
        Validated export attributes.

    Returns
    -------
    bool
        Whether the format list contains hms-gage-dss or hms-specified-hyetograph.
    """
    return any(f in GAGE_ROUTE_FORMATS for f in attributes["export_formats"])


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse ambiguous formats, gage assignments and forced clocks before fetching.

    Parameters
    ----------
    attributes : dict
        Validated export attributes, with defaults.

    Raises
    ------
    ConfigurationError
        For missing required attributes, duplicate gages or invalid forced dates.
    """
    formats = list(attributes["export_formats"])
    if len(formats) != 1 or formats[0] not in GAGE_ROUTE_FORMATS:
        raise ConfigurationError(f"{' or '.join(GAGE_ROUTE_FORMATS)} must be requested alone; got {formats}.")
    required = ("event_index", "rainfall_gages", "gage_modified_time")
    if formats[0] == "hms-specified-hyetograph":
        required += ("hms_met_name",)
    for name in required:
        if name not in attributes:
            raise ConfigurationError(f"{formats[0]} requires {name}.")
    names = list(attributes["rainfall_gages"].values())
    if (
        not names
        or len(set(names)) != len(names)
        or any(not n.strip() or any(c in n for c in "\r\n/\\") for n in names)
    ):
        raise ConfigurationError("rainfall_gages must assign distinct nonempty gage names.")
    from stochastics_plugin.actions._chain_export import _modified_time

    _modified_time(attributes)
    if "hms_forced_start" in attributes:
        try:
            start = datetime.fromisoformat(attributes["hms_forced_start"])
        except ValueError:
            raise ConfigurationError("hms_forced_start must be an ISO datetime.") from None
        if start.tzinfo is not None or start.minute or start.second or start.microsecond:
            raise ConfigurationError("hms_forced_start must be a naive whole-hour source wall clock.")


def run(context: ActionContext, plan: Any) -> None:
    """Export recipe rows and preserve source dates unless a forced clock is declared.

    Parameters
    ----------
    context : ActionContext
        The recipe, pattern archive, meteorologic model, control and output bindings.
    plan : stochastics_plugin.actions.export_event.Planned
        The whole recipe or the job's explicitly selected rows.

    Raises
    ------
    ConfigurationError
        For an incompatible recipe, interval or materialization request.
    InputError
        For inconsistent input identities, mappings or meteorologic conventions.
    """
    from stochastics.apply.materialized import rainfall_event
    from stochastics.contracts.patterns import PatternsArchive
    from stochastics.exports.dss import write_gage_series
    from stochastics.exports.hms_gage import GageRecord, write_gage_file
    from stochastics.exports.hms_met import rewrite_control
    from stochastics.identity import datetime_from_ticks

    from stochastics_plugin.actions._chain_export import _modified_time
    from stochastics_plugin.actions.export_event import _event, _read_text, _row_index

    a, recipe = context.attributes, plan.recipe
    export_format = a["export_formats"][0]
    if not recipe.manifest.grid.time_step_hours.is_integer():
        raise ConfigurationError(f"{export_format} requires an integral-hour precipitation interval.")
    if recipe.manifest.design == "rainfall-single-quantile":
        raise ConfigurationError(f"{export_format} cannot deliver a rainfall-single-quantile recipe yet: Stochastics "
                                 "materializes rainfall-frequency events only "
                                 "(stochastics.apply.write_rainfall_event). "
                                 "Route its events with the model's own forcing, and give assemble-frequency the "
                                 "responses.")
    if "catalog" in context.inputs or recipe.manifest.design != "rainfall-frequency":
        raise ConfigurationError(f"{export_format} requires a rainfall-frequency recipe and no catalog.")
    with reading_input("rainfall_patterns"):
        patterns = PatternsArchive.read(context.input("rainfall_patterns")).prepared
    units = recipe.units
    mapping = a["rainfall_gages"]
    if set(mapping) != set(units["unit_id"]):
        raise InputError("rainfall_gages must name every recipe forcing unit exactly once.")
    if export_format == "hms-specified-hyetograph":
        if "meteorologic_model" in context.inputs:
            raise ConfigurationError("hms-specified-hyetograph writes the meteorologic model; give no "
                                     "meteorologic_model input (hms-gage-dss delivers a supplied one).",
                                     data_source="meteorologic_model")
        met = specified_hyetograph_met(recipe, mapping, name=a["hms_met_name"], modified=_modified_time(a),
                                       basin_models=tuple(a.get("hms_basin_models", ())))
        met_name, met_bytes = f"{a['hms_met_name']}.met", met.encode("utf-8")
    else:
        met_path = context.input("meteorologic_model")
        met = _read_text(met_path, "meteorologic_model")
        met_name, met_bytes = met_path.name, met_path.read_bytes()
    pairs = re.findall(r"^Subbasin: ([^\r\n]+)\r?\n(?:(?!^End:).)*?^\s*Gage: ([^\r\n]+)", met, re.M | re.S)
    expected = [(str(name), mapping[str(unit)]) for name, unit in zip(units["name"], units["unit_id"], strict=True)]
    unit_system = "Metric" if recipe.manifest.grid.unit_system == "Metric" else "English"
    if (
        len(pairs) != len(expected)
        or dict(pairs) != dict(expected)
        or "Precipitation Method: Specified Average" not in met
        or f"Unit System: {unit_system}" not in met
    ):
        raise InputError("The meteorologic model must bind every recipe subbasin to its declared gage and unit system.")
    if re.search(r"^\s*Allow Depth Override:\s*(?!No\s*$)\S+", met, flags=re.MULTILINE | re.IGNORECASE):
        raise InputError("The meteorologic model must disable depth overrides to preserve the sampled rainfall.")
    control_path = context.input("control_specification")
    control = _read_text(control_path, "control_specification")
    rows = plan.rows if plan.rows is not None else [_row_index(a)]
    summaries = []
    for row in rows:
        target = context.output("event_products")
        if len(rows) > 1:
            target = target / f"row-{row}"
        target = target / export_format
        target.mkdir(parents=True, exist_ok=True)
        stem = f"{a['output_stem']}-event-{row}"
        stored_plan = recipe.manifest.inputs.get("sampling_plan")
        event = _event(recipe, row)
        if event.status != 0:
            notice = {"event_index": row, "status": event.status, "formats": [export_format]}
            path = target / (stem + ".not-routed.json")
            path.write_text(json.dumps(notice, sort_keys=True, indent=2) + "\n", encoding="utf-8")
            summaries.append(
                dict(
                    formats=[export_format],
                    files=[f"{export_format}/{path.name}"],
                    not_routed=notice,
                    recipe_fingerprint=recipe.manifest.fingerprint,
                    event_row=row,
                    sampling_plan_identity=None if stored_plan is None else stored_plan["identity"],
                )
            )
            continue
        with refusals("Mode 2 materialization"):
            forcing = rainfall_event(recipe, row, patterns)
        grid = recipe.manifest.grid
        source_start = datetime_from_ticks(int(forcing.time_bounds[0, 0]))
        start = datetime.fromisoformat(a["hms_forced_start"]) if "hms_forced_start" in a else source_start
        end = start + timedelta(hours=grid.time_step_hours * grid.window_steps)
        locations = [mapping[str(unit)] for unit in units["unit_id"]]
        with refusals("Mode 2 gage delivery"):
            paths = write_gage_series(
                target / (stem + ".dss"),
                window_start=start,
                values=forcing.values,
                locations=locations,
                variable="precipitation",
                value_unit=grid.depth_unit,
                basin=a["gage_basin_name"],
                version=a["gage_version"],
                interval_hours=int(grid.time_step_hours),
            )
            window = (start + timedelta(hours=grid.time_step_hours), end)
            gages = [
                GageRecord(
                    name=name,
                    gage_type="Precipitation",
                    dss_file_name=a["gage_dss_directory"] + "\\" + stem + ".dss",
                    dss_pathname=path,
                    windows=[window],
                )
                for name, path in zip(locations, paths, strict=True)
            ]
            gage = write_gage_file(
                gages, manager_name=a.get("gage_manager_name", a["output_stem"]), modified=_modified_time(a)
            )
            # HMS initializes at start; gage stamps instead mark interval ends.
            rewritten = rewrite_control(control, start=start, end=end)
        (target / (a["output_stem"] + ".gage")).write_bytes(gage.encode("utf-8"))
        (target / met_name).write_bytes(met_bytes)
        (target / control_path.name).write_bytes(rewritten.encode("utf-8"))
        stored_plan = recipe.manifest.inputs.get("sampling_plan")
        summary = dict(
            qualification=QUALIFICATION,
            formats=[export_format],
            recipe_fingerprint=recipe.manifest.fingerprint,
            sampling_plan_identity=None if stored_plan is None else stored_plan["identity"],
            event_row=row,
            source_start=source_start.isoformat(),
            delivered_start=start.isoformat(),
            delivered_end=end.isoformat(),
            pathnames=list(paths),
            materialized_fingerprint=forcing.fingerprint,
            files=[
                f"{export_format}/{name}"
                for name in (stem + ".dss", a["output_stem"] + ".gage", met_name, control_path.name)
            ],
        )
        (target / "delivery.json").write_text(json.dumps(summary, sort_keys=True, indent=2) + "\n", encoding="utf-8")
        summary["files"].append(f"{export_format}/delivery.json")
        summaries.append(summary)
    context.summary.update(
        summaries[0] if len(rows) == 1 else {"formats": [export_format], "events": summaries, "rows": rows}
    )
    context.summary["qualification"] = QUALIFICATION
    if plan.job is not None:
        context.summary["job"] = {"job": plan.job, "rows": plan.rows, "first_job_number": plan.first_job_number}
