"""``export-event``: write the runner inputs of one event, one realization or the catalog of a recipe.

Every format is written by a Stochastics function; this module routes the recipe, the catalog and the declared
inputs into them and turns their refusals into the plugin's exit classes.

- ``event-manifest`` (a realization): ``stochastics.recipe.views.to_event_manifest`` and
  ``stochastics.archive.manifest.write_event_manifest``;
- ``event-manifest-row`` (an event): the same, filtered to the row whose ``event_id`` is the event's ``draw_id``;
- ``storms-csv`` (a realization): ``stochastics.exports.storms_csv.storms_rows_from_recipe``, ``crs_sidecar`` and
  ``write_storms_csv``;
- ``hms-grid`` (the catalog): ``stochastics.exports.hms_grid.GridRecord``, ``storm_file_name`` and
  ``write_grid_file``, with ``stochastics.exports.dss.grid_pathname``;
- ``hms-met`` (an event): ``stochastics.exports.hms_met.rewrite_met``, ``rewrite_control``, ``read_control_start``
  and ``time_shift_minutes``;
- ``dss-precipitation`` (an event): ``stochastics.exports.dss.grids_from_extracted_storm``, optionally
  ``grids_from_extracted_temperature`` (``dss_include_temperature``), ``export_storm`` and ``write_gage_series``;
- ``netcdf`` (the days of an event's storm, or a day range):
  ``stochastics.exports.rainyday.export_rainyday_archive``;
- ``hms-bias-grid`` (the catalog): the normal grid HEC-HMS applies as its bias grid, staged unchanged after
  ``stochastics.normalization.require_bias_grid_file`` proves it is the file the catalog was normalized with;
- ``chain-gages`` (a chain recipe's event row) and ``volume-hydrograph`` (a volume-frequency event): the recipes that
  bind no storm catalog, exported alone by ``stochastics_plugin.actions._chain_export``
  (``stochastics.apply.chains.gather_chain``, or ``stochastics.apply.hydrograph.write_volume_event`` and
  ``stochastics.apply.secondaries`` for every source of a volume-frequency event, into
  ``stochastics.exports.dss.write_gage_series`` and ``write_flow_series``, with the gage file of
  ``stochastics.exports.hms_gage.write_gage_file`` and an optional ``hms_met.rewrite_control``);
- ``stac-item`` (an event), written last: the STAC item of the event's storm from the ``catalog_stac`` tree
  ``build-catalog`` wrote, rebuilt by ``stochastics.exports.stac.storm_item_document`` with every file this run
  wrote as an asset carrying its SHA-256 multihash (``file:checksum``) and size (``ExportFile``).

Names and coordinates are shared, so the files of one event agree with each other: a storm's DSS file is
``hms_grid.storm_file_name(storm_date, duration_hours, source_rank)`` (storm-cloud's
``<YYYYMMDD>_<D>hr_st1_r<rank>.dss``), its grid in the ``.grid`` and the ``Precip Grid Name`` of the ``.met`` are
that name without ``.dss``, and the ``.met`` storm centre is the event's ``storms.csv`` row. The rows measure
the centres from the watershed's anchor cell (``stochastics.geometry.watershed_anchor`` of the ``watershed`` input
rasterized on the catalog grid, the anchor of the placements the recipe indexes). A storm's own centre
(the ``.grid`` storm centre) is the centre of its source placement's cell (``Grid.cell_center``); centres are
projected from the catalog grid's CRS onto ``hms_grid.STORM_CENTER_UNITS`` (US survey feet by default) with the
transformation ``storms_rows_from_recipe`` uses.

The SHG grids of a storm are built with ``grids_from_extracted_storm`` from an ``ExtractedStorm`` in millimetres:
re-extracted from the AORC chunks through the domain's sampling map (``dss_grid_source`` ``aorc-cache``, the
default, which also serves the inch catalogs ``stochastics archive catalog`` writes), or wrapped around the catalog
block when the catalog itself holds millimetres on the 4-km SHG grid (``catalog``). The storm's AORC 2-m
temperature (``dss_include_temperature``) is extracted through the same sampling map (``TemperatureExtractor``)
and written in the same file. The AORC chunks come from the chunk cache ``build-catalog`` published (the
``aorc_cache`` input, ``aorc_chunk_source`` ``cache-input``, the default) or, as a fallback, from the archive
(``stochastics archive fetch`` into the work directory, and the engine's ``StoreFetcher`` for temperature); with
``aorc_source`` ``signed-mirror`` the fallback reads a credentialed mirror (``_aorc_source``) through the engine's
``StoreFetcher`` with ``S3ObjectSource``, and the run key is the anonymous route's.

One STAC item per event (not a collection per run): an export-event job is one cloud-compute event that writes one
immutable output directory, and the item lists exactly that directory's files with their checksums; a collection of
every event would need a step that sees all events, which no job of the event-parallel chain does.

The HEC-HMS clock: the ``.control`` starts at the catalog storm's own date and the ``.met`` time shift is zero
(``control_start_rule`` ``storm-start``, the default); the recipe's month anchor stays in ``storms.csv`` as
provenance. ``event-start`` (the recipe's ``event_start``) and ``unchanged`` remain explicit options.

Isopercentile normalization: an event sampled from a catalog that ``prepare`` normalized declares that catalog's
``normalization_record``. With ``applied_by`` ``stochastics`` the DSS storm is scaled cell by cell by the
isopercentile ratio of the event's placement (the engine's ``normalized_shg_grids``, the grid-level twin of
``normalized_storm_block``) and HEC-HMS must apply no bias grid; with ``hec_hms`` the raw
storm is written and ``hms-bias-grid`` stages the normal grid unscaled. ``require_single_application`` refuses a
run whose ``hms_applies_bias_grid`` would apply the ratio twice or never, and a normalized catalog without its
record is refused for DSS.

A study bundle (``study_bundle``, kind ``study-bundle``: the Stochastics study runner's arm folder, read with
``stochastics.recipe.study.read_study_bundle``) replaces the catalog-binding inputs for a recipe composed from it
(``sample-events`` ``transposition_generator: study-recipe``). The recipe's ``configuration.study_recipe`` record lists
the bundle files it was composed from, and the bundle given must be that one; its catalog is the recipe's
(``study_catalog``). The bundle's normalization record and normal grid scale each event's storm for its own move
(``applied_by: stochastics``: no bias grid), its basin geometry gives the placements and the storm-centre anchor, and
its unadjusted source catalog (``catalog/*.catalog``, found by the record's fingerprint) serves ``dss_grid_source:
catalog``. A study recipe exported without its bundle is refused, as are the ``catalog``, ``normalization_record``,
``normal_grid``, ``source_catalog``, ``watershed`` and ``transposition_domain`` inputs beside it.

``temperature_source`` chooses the temperature an event's DSS holds: ``catalog-storm`` (SOP v1; with
``dss_include_temperature``, the storm's AORC temperature) or ``event-lapse`` (SOP v2: the event's own temperature,
transposed to its placement and lapse-adjusted, ``stochastics.exports.dss.export_event``, F part
``EVENT<event_index>``). ``event-lapse`` needs the study bundle and ``storm_naming: hms-runner`` (one storm per
event), and the event grid's temperature block names those records.

The time and grid arithmetic is Stochastics': ``stochastics.identity.datetime_from_ticks`` (the recipe's
``event_start``), ``stochastics.exports.dss.storm_stamps`` and ``storm_grid_start`` (the first record's stamp and the
grid start of the time shift), ``stochastics.archive.mirror.extract.grid_lower_left_cell`` and
``footprint_lower_left`` (the SHG cells of a catalog grid), and ``stochastics.exports.rainyday.storm_days``,
``day_range`` and ``day_windows`` (the RainyDay days and the archive windows that hold them).
A planned cloud-compute run (``recipe_slices``: the plan's recipe directory, of which only the manifest and the side
tables are fetched, and its slices, of which only ``index.json`` and the one slice holding the event job are fetched)
exports the job of event number ``event_index`` (``stochastics.recipe.slices``: the slice index's ``job_of``,
``slice_of_job`` and ``read_job``): its rows are a rows view of the whole recipe, bit for bit the whole run's, so
every format writes what the whole recipe would. A job of several rows (``rows_per_job``, or several chains) writes
each row's (each chain's) files below ``row-<event_index>/``. The realization formats (``event-manifest``,
``event-manifest-row``, whose annual exceedance reads the realization's rows, and ``storms-csv``) read every row of a
realization and take the whole ``recipe`` input.

An engine module or function that this Stochastics build lacks is the documented stub naming the missing function
or module (exit code 2), checked for every requested format before anything is fetched.
The per-event HEC formats of an event the recipe does not route (status other than 0) are not written; the summary
records them, and a notice file stands in when nothing else was written.

``storm_naming: hms-runner`` names each event's own storm ``e<NNNNNN>_<YYYYMMDD>``
(``stochastics.exports.dss.event_storm_name``, no "st", which hms-runner upper-cases in its DSS copy and grid
filter only). The name is used alike by the storms.csv ``storm_path``, the DSS file, the ``.grid`` (``grid_scope:
event``: the event's own precipitation and temperature grids, then the ``model_grid`` input's other grids) and the
``.met``. The ``basin_file_index`` input turns the recipe's ``basin_file`` column into the storms.csv
``basin_path``, and ``numbering`` chooses the event numbers (``exported``: the routed events from 1).
"""

from __future__ import annotations

import csv
import importlib
import io
import json
import logging
import math
import shutil
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

from stochastics_plugin.actions import _chain_export, _rainfall_export
from stochastics_plugin.actions._aorc_source import aorc_object_source, precheck_source
from stochastics_plugin.actions._archive import copy_tree, fetch_scan_chunks, fetch_temperature_chunks, run_archive
from stochastics_plugin.actions._engine import (
    bind_geometry,
    load_catalog,
    normal_grid_margin,
    storm_dates,
    watershed_anchor,
)
from stochastics_plugin.actions._stac import STAC_FORMAT, catalog_stac_item, write_event_item
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["ENGINE_EXPORTERS", "EVENT_FORMATS", "GAGE_EXPORTERS", "HMS_FORMATS", "HMS_RUNNER_FORMATS",
           "NORMALIZATION_EXPORTERS", "QUALIFICATION",
           "CONFIRMED_QUALIFICATION", "CONFIRMED_FORMATS", "SPEC", "Planned", "engine_module", "planned", "precheck",
           "precheck_document", "run"]

log = logging.getLogger("stochastics_plugin.export_event")

ENGINE_EXPORTERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "storms-csv": ("stochastics.exports.storms_csv", ("storms_rows_from_recipe", "crs_sidecar", "write_storms_csv")),
    "hms-grid": ("stochastics.exports.hms_grid", ("GridRecord", "storm_file_name", "write_grid_file",
                                                  "STORM_CENTER_UNITS")),
    "hms-met": ("stochastics.exports.hms_met", ("rewrite_met", "rewrite_control", "read_control_start",
                                                "time_shift_minutes", "control_end")),
    "dss-precipitation": ("stochastics.exports.dss", ("grids_from_extracted_storm", "grids_from_extracted_temperature",
                                                      "export_storm", "write_gage_series", "grid_pathname")),
    "netcdf": ("stochastics.exports.rainyday", ("export_rainyday_archive",)),
    "hms-bias-grid": ("stochastics.normalization", ("require_bias_grid_file", "require_single_application",
                                                    "IsopercentileNormalization")),
    "stac-item": ("stochastics.exports.stac", ("ExportFile", "StormItem", "storm_item_document", "write_storm_item",
                                               "file_checksum", "storm_collection_id", "EXPORT_MEDIA_TYPES")),
    "ffrd-blocks": ("stochastics.exports.ffrd", ("write_blocks_json",)),
    "ffrd-seeds": ("stochastics.exports.ffrd", ("write_seeds_json",)),
    "failure-elevations": ("stochastics.exports.ffrd", ("write_failure_elevations",)),
}
"""Export format to (Stochastics module, the public names the plugin calls)."""

NORMALIZATION_EXPORTERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "normalized-dss": ("stochastics.normalization", ("IsopercentileNormalization", "NormalizedCatalog",
                                                     "require_single_application", "read_normal_grid",
                                                     "storm_displacement", "normalized_shg_grids")),
}
"""The normalization functions a normalized catalog's DSS export calls (checked when a record is declared)."""

GAGE_EXPORTERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "flow-series": ("stochastics.exports.dss", ("write_gage_series", "write_flow_series", "GAGE_VARIABLES",
                                              "flow_series_window", "flow_pathname")),
    "hms-gage": ("stochastics.exports.hms_gage", ("GageRecord", "write_gage_file")),
    "secondary-apply": ("stochastics.apply.secondaries", ("secondary_sources", "write_copula_secondary_event",
                                                          "write_seasonal_secondary_event")),
}
"""The writers of the flow series and the HEC-HMS gage file (``volume-hydrograph``, the flows of ``chain-gages``) and
the secondary-source apply kernels (``volume-hydrograph``)."""

EVENT_FORMATS = ("event-manifest-row", "hms-met", "dss-precipitation", "stac-item")
"""Formats that export one event and need ``event_index`` (``netcdf`` too, unless a day range is given)."""

QUALIFICATION = _rainfall_export.QUALIFICATION
"""The qualification of a HEC-HMS export no live run has confirmed: ``provisional-hms-contract``."""

CONFIRMED_QUALIFICATION = "hms-runner-confirmed"
"""The qualification of an export a live run confirmed: hms-runner 6ebfd39 with HEC-HMS 4.13 on the Duwamish model
(25 November 2026) ran these files and every sub-basin's precipitation matched the storm moved by the recorded shift.
It covers ``CONFIRMED_FORMATS`` under ``storm_naming: hms-runner`` (which requires ``grid_scope: event`` and
``grid_schema: hms-4.13``) with ``storm_center_unit: metre``, and ``dss-precipitation`` only with
``dss_include_temperature``: the storm-centre keys in metres, the shift convention, ``NORMALIZE`` on the temperature
block, the basin and control names and their fixed lines, the grid file's line 1, and the per-event storm DSS with
its own temperature. A run that adds any other HEC-HMS format is ``QUALIFICATION`` and lists those formats."""

# The per-event temperature (temperature_source event-lapse) is part of the confirmed route: the live v2 event's
# DSS held its own daily temperature records (F part EVENT1), and HEC-HMS's sub-basin air temperature correlated
# 0.957 with them.
CONFIRMED_FORMATS = ("storms-csv", "hms-grid", "hms-met", "dss-precipitation")
"""The formats the live hms-runner run confirmed. ``hms-bias-grid`` is not among them: the bias-grid rule was
confirmed live, but the file it needs is a GeoTIFF of the normal grid, which this format does not write."""

FFRD_FORMATS = ("ffrd-blocks", "ffrd-seeds", "failure-elevations")
"""The files of the cloud-compute plugins Stochastics replaces, which their readers still read: the seed generator's
``blocks.json`` and ``seeds.json`` (consequences-runner reads the blocks) and the fragility sampler's
``failure_elevations`` (ras-runner and ressim-runner). Each covers every routed event of the run, so each reads the
whole recipe, numbered as ``numbering`` numbers storms.csv."""

HMS_FORMATS = ("storms-csv", "hms-grid", "hms-met", "hms-bias-grid", "dss-precipitation", "hms-gage-dss",
               "hms-specified-hyetograph")
"""The exports HEC-HMS reads, whose run report (and, for ``hms-gage-dss``, its ``delivery.json``) records
``QUALIFICATION``; ``chain-gages`` and ``volume-hydrograph`` record it whenever they write a ``.gage`` file."""

HMS_RUNNER_FORMATS = ("storms-csv", "hms-grid", "hms-met", "hms-bias-grid", "dss-precipitation")
"""The formats of hms-runner's storms-table route (the storms table, the grid file, the mutated ``.met`` and
``.control``, the bias grid and the storm DSS), refused for a rainfall-frequency recipe."""

_ROUTE = 0
_STORMS_TABLE = "storms.csv"


def engine_module(export_format: str) -> ModuleType:
    """Return the Stochastics module that writes a format, or raise its stub.

    Parameters
    ----------
    export_format : str
        A key of ``ENGINE_EXPORTERS``, ``NORMALIZATION_EXPORTERS`` or ``GAGE_EXPORTERS``.

    Returns
    -------
    types.ModuleType
        The imported module, which provides every public name the plugin calls.

    Raises
    ------
    UnsupportedRequestError
        When the module, or one of the public names the plugin calls, is absent, naming it.
    """
    module_name, names = {**ENGINE_EXPORTERS, **NORMALIZATION_EXPORTERS, **GAGE_EXPORTERS}[export_format]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name not in (module_name, "stochastics.exports"):
            raise
        raise UnsupportedRequestError(f"export-event format {export_format!r} is written by {module_name}, which "
                                      "this Stochastics build does not provide.",
                                      missing=module_name) from None
    absent = [name for name in names if not hasattr(module, name)]
    if absent:
        raise UnsupportedRequestError(f"export-event format {export_format!r}: {module_name} has no "
                                      f"{', '.join(absent)}.",
                                      missing=", ".join(f"{module_name}.{name}" for name in absent))
    if export_format == "flow-series" and "flow" not in module.GAGE_VARIABLES:
        raise UnsupportedRequestError("export-event flow-series requires flow support in write_gage_series; "
                                      "this Stochastics build does not provide it.",
                                      missing="stochastics.exports.dss.write_gage_series(variable=flow)")
    return module


def _event_scoped(attributes: dict[str, Any]) -> list[str]:
    """The requested HEC formats that read the event's storm."""
    formats = list(attributes["export_formats"])
    scoped = [f for f in ("hms-met", "dss-precipitation") if f in formats]
    if "hms-grid" in formats and attributes.get("grid_scope") == "event":
        scoped.append("hms-grid")
    if "netcdf" in formats and "rainyday_first_day" not in attributes:
        scoped.append("netcdf")
    if STAC_FORMAT in formats:
        scoped.append(STAC_FORMAT)
    return scoped


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a missing engine module, a stub request and a per-event format without ``event_index``.

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a request the action refuses (exit 2); a stub is an ``UnsupportedRequestError``.
    """
    if _rainfall_export.requested(attributes):
        _rainfall_export.precheck(attributes)
        _precheck_row(attributes)
        return
    if _chain_export.requested(attributes):
        _chain_export.precheck(attributes)
        _precheck_row(attributes)
        return
    precheck_source(attributes)
    formats = list(attributes["export_formats"])
    for export_format in formats:
        if export_format in ENGINE_EXPORTERS:
            engine_module(export_format)
    if "netcdf" in formats and ("rainyday_first_day" in attributes) != ("rainyday_last_day" in attributes):
        raise ConfigurationError("Set both rainyday_first_day and rainyday_last_day, or neither (the days of the "
                                 "event's storm window).")
    _precheck_hms_runner(attributes, formats)
    per_event = [f for f in formats if f == "event-manifest-row"] + _event_scoped(attributes)
    if per_event and "event_index" not in attributes:
        raise ConfigurationError(f"Formats {per_event} export one event; set event_index.")
    if "event_index" in attributes:
        _precheck_row(attributes)


def _precheck_hms_runner(attributes: dict[str, Any], formats: list[str]) -> None:
    """Refuse a storm-centre format without its unit, and an hms-runner naming request that cannot work."""
    centred = [f for f in ("storms-csv", "hms-grid", "hms-met") if f in formats]
    if centred and "storm_center_unit" not in attributes:
        raise ConfigurationError(f"Formats {centred} write storm centres; set storm_center_unit to 'us-survey-foot' "
                                 "(storm-cloud catalogs) or 'metre' (a model whose centres are SHG coordinates, "
                                 "such as Duwamish). There is no default: a wrong unit misplaces every storm.")
    if attributes["numbering"] == "exported" and "event_number_offset" in attributes:
        raise ConfigurationError("numbering 'exported' numbers the routed events from 1; event_number_offset "
                                 "applies to 'event-index' only.")
    if attributes["temperature_source"] == "event-lapse":
        if attributes["storm_naming"] != "hms-runner":
            raise ConfigurationError("temperature_source 'event-lapse' gives every event its own temperature, so every "
                                     "event is a storm of its own: set storm_naming 'hms-runner'.")
        if attributes["dss_include_temperature"]:
            raise ConfigurationError("temperature_source 'event-lapse' writes the event's own temperature; "
                                     "dss_include_temperature adds the storm's AORC temperature: leave it false.")
    if attributes["storm_naming"] != "hms-runner":
        if attributes["grid_scope"] == "event":
            raise ConfigurationError("grid_scope 'event' names the grid after the event's storm: it needs "
                                     "storm_naming 'hms-runner'.")
        return
    if "hms-grid" in formats:
        if not attributes["dss_include_temperature"] and attributes["temperature_source"] != "event-lapse":
            raise ConfigurationError("hms-runner's meteorologic model needs exactly one gridded temperature block per "
                                     "storm, named after it: set dss_include_temperature true (or temperature_source "
                                     "'event-lapse'), so the event's DSS and grid carry its temperature.")
        if attributes["grid_schema"] != "hms-4.13":
            raise ConfigurationError("hms-runner overwrites lines 0 and 1 of the grid file with the Grid Manager name; "
                                     "set grid_schema 'hms-4.13', whose line 1 is that name, or the Version line is "
                                     "lost.")
        if attributes["grid_scope"] != "event":
            raise ConfigurationError("storm_naming 'hms-runner' names one storm per event, so the grid file holds the "
                                     "event's storm only: set grid_scope 'event'.")


# -- the recipe event, the catalog and the shared names ----------------------------------------------------------


@dataclass(frozen=True)
class _Event:
    """One recipe event: its identity, status and storm."""

    index: int
    realization: int
    status: int
    draw_id: Any
    storm_index: int | None
    event_start: datetime | None
    placement_index: int | None = None
    multiplier: float | None = None


def _ticks_datetime(ticks: int) -> datetime:
    """Convert naive .NET ticks to a datetime (``stochastics.identity.datetime_from_ticks``)."""
    from stochastics.identity import datetime_from_ticks

    return datetime_from_ticks(int(ticks))


def _event(recipe: Any, event_index: int) -> _Event:
    """Return the recipe row of ``event_index``."""
    import numpy as np

    columns = recipe.events().columns
    found = np.flatnonzero(np.asarray(columns["event_index"]) == event_index)
    if found.size == 0:
        raise ConfigurationError(f"The recipe has no event_index {event_index} (it holds "
                                 f"{len(columns['event_index'])} events).")
    row = int(found[0])
    storm = int(columns["storm_index"][row]) if "storm_index" in columns else None
    start = int(columns["event_start"][row]) if "event_start" in columns else 0
    placement = int(columns["placement_index"][row]) if "placement_index" in columns else None
    multiplier = float(columns["multiplier"][row]) if "multiplier" in columns else None
    return _Event(event_index, int(columns["realization_id"][row]), int(columns["status"][row]),
                  columns["draw_id"][row] if "draw_id" in columns else None, storm,
                  _ticks_datetime(start) if start > 0 else None, placement, multiplier)


def _row_index(attributes: dict[str, Any]) -> int:
    """The recipe row of the CC event ``event_index``: the offset ``event_index - first_event_number``.

    ``first_event_number`` defaults to 1, the default of ``sample-events`` and ``assemble-frequency`` and of the
    ``storms.csv`` numbering (``_Study.event_number_offset``), so the row exported for CC event ``n`` carries the
    event number ``n``.
    """
    first = int(attributes.get("first_event_number", 1))
    row = int(attributes["event_index"]) - first
    if row < 0:
        raise ConfigurationError(f"event_index {attributes['event_index']} precedes first_event_number {first}.")
    return row


def _precheck_row(attributes: dict[str, Any]) -> None:
    """Refuse an ``event_index`` before an explicit ``first_event_number`` from the attributes alone.

    Without the attribute the numbering is not known before the inputs are read: a planned run's slice index records
    its first job number, and a whole recipe's row is checked against the default when the export runs.
    """
    if "first_event_number" in attributes:
        _row_index(attributes)


def precheck_document(document: dict[str, Any]) -> None:
    """Refuse an ``event_index`` before the default numbering of a whole recipe, from the validated document.

    A whole ``recipe`` input numbers its CC events from ``first_event_number``, 1 when the attribute is absent, so
    ``event_index`` 0 without the attribute can never be exported; a run numbered from 0 says so with
    ``first_event_number`` 0. A planned run (``recipe_slices``) takes its numbering from its slice index, checked when
    the index is read.

    Parameters
    ----------
    document : dict
        The validated document: ``attributes``, ``inputs`` and ``outputs``.

    Raises
    ------
    ConfigurationError
        For an ``event_index`` below 1 with a whole recipe and no ``first_event_number`` (exit 2).
    """
    attributes = document["attributes"]
    if ("recipe" in document["inputs"] and "event_index" in attributes and "first_event_number" not in attributes
            and int(attributes["event_index"]) < 1):
        raise ConfigurationError(f"event_index {attributes['event_index']} precedes first_event_number 1, the default "
                                 "numbering of a whole recipe's CC events; a run numbered from 0 sets "
                                 "first_event_number 0.")


def _required_input(context: ActionContext, name: str, path_key: str = "default") -> Path:
    """Return a conditionally required input, or refuse its absence as an input error."""
    path = context.optional_input(name, path_key)
    if path is None:
        raise InputError(f"export-event needs input {name}/{path_key} for the requested formats.", data_source=name)
    return path


@dataclass
class _Study:
    """What every format reads: the action, the recipe, the catalog, and the names and artifacts derived once."""

    context: ActionContext
    recipe: Any
    catalog: Any
    header: list[Any]
    data_valid: Any
    blob_path: Path
    normalization: Any = None
    _names: list[str] | None = None
    _artifacts: dict[str, Path] = field(default_factory=dict)
    _loaded: dict[str, Any] = field(default_factory=dict)
    row: int | None = None
    first_job_number: int | None = None
    bundle: Any = None
    study_entry: dict[str, Any] | None = None

    @property
    def attributes(self) -> dict[str, Any]:
        """The validated attributes."""
        return self.context.attributes

    @property
    def duration_hours(self) -> int:
        """The catalog's storm duration, which must be a whole number of hours."""
        value = float(self.catalog.duration_hours)
        if not math.isfinite(value) or value != int(value) or value < 1:
            raise ConfigurationError(f"The catalog's duration ({value!r} h) is not a whole number of hours; the HEC "
                                     "formats name storms by whole hours.", data_source="catalog")
        return int(value)

    def storm_file_names(self) -> list[str]:
        """Each catalog storm's DSS file name (``hms_grid.storm_file_name``, storm-cloud's scheme)."""
        if self._names is None:
            hms_grid = engine_module("hms-grid")
            missing = [index for index, entry in enumerate(self.header) if entry.source_rank is None]
            if missing:
                raise ConfigurationError(f"The catalog records no source rank for storms {missing}; the storm-cloud "
                                         "file names <YYYYMMDD>_<D>hr_st1_r<rank>.dss need one per storm.",
                                         data_source="catalog")
            with refusals("the storm file names"):
                self._names = [hms_grid.storm_file_name(storm.storm_date, self.duration_hours, int(entry.source_rank))
                               for storm, entry in zip(self.catalog.storms, self.header, strict=True)]
        return self._names

    def event_number_offset(self) -> int:
        """``storms.csv event_number - event_index``: the attribute, else the run's first event number, else 1.

        The offset defaults to ``first_event_number`` when that is given (with ``recipe_slices``, the slice index's
        ``first_job_number``), so the row of the recipe's event ``e`` is the CC event ``e + first_event_number`` that
        hms-runner matches, and to 1 (hms-mutator's numbering) otherwise.
        """
        a = self.attributes
        if "event_number_offset" in a:
            return int(a["event_number_offset"])
        if self.first_job_number is not None:
            return self.first_job_number
        return int(a.get("first_event_number", 1))

    def event_number(self, event: _Event) -> int:
        """The storms-table number of an event: its rank among the routed events, or ``event_index + offset``."""
        if self.attributes["numbering"] != "exported":
            return event.index + self.event_number_offset()
        if "exported_numbers" not in self._loaded:
            from stochastics.exports.ffrd import ffrd_event_numbers

            with refusals("the exported event numbers"):
                numbers = ffrd_event_numbers(self.recipe, numbering="exported")
            self._loaded["exported_numbers"] = dict(zip(numbers.event_index.tolist(), numbers.numbers.tolist(),
                                                        strict=True))
        number = self._loaded["exported_numbers"].get(event.index)
        if number is None:
            raise ConfigurationError(f"Event {event.index} is not routed, so the exported numbering gives it no "
                                     "number.")
        return int(number)

    def runner_storm_name(self, event: _Event) -> str:
        """The event's own storm name for hms-runner: ``e<NNNNNN>_<YYYYMMDD>`` (no "st"; one storm per event)."""
        from stochastics.exports.dss import event_storm_name

        storm = self.catalog.storms[self.storm_of(event)]
        with refusals("the event's storm name"):
            return event_storm_name(self.event_number(event), storm.storm_date)

    def basin_paths(self, realization: int | None) -> list[str] | None:
        """The basin path of every routed event of a realization from the basin_file_index input, or None."""
        index_path = self.context.optional_input("basin_file_index")
        if index_path is None:
            return None
        from stochastics.recipe.basin_files import basin_paths, read_basin_index_csv

        with reading_input("basin_file_index"):
            index = read_basin_index_csv(index_path)
        with refusals("the events' basin files"):
            return list(basin_paths(self.recipe, index, realization=realization))

    def event(self) -> _Event:
        """The recipe row this export writes: the job's row, or ``event_index - first_event_number``."""
        return _event(self.recipe, self.row if self.row is not None else _row_index(self.attributes))

    def storm_of(self, event: _Event) -> int:
        """Return the catalog storm of an event, or refuse an event without one."""
        if event.storm_index is None:
            raise ConfigurationError("The recipe events carry no storm_index; the HEC formats need a "
                                     "storm-transposition recipe.")
        if not 0 <= event.storm_index < len(self.catalog.storms):
            raise InputError(f"Event {event.index} names storm {event.storm_index}, outside the catalog's "
                             f"{len(self.catalog.storms)} storms.", data_source="recipe")
        return event.storm_index

    def storm_centers(self) -> list[tuple[float, float]]:
        """Each catalog storm's centre in the grid's coordinates: the centre of its source placement's cell."""
        grid = self.catalog.grid
        return [tuple(float(v) for v in grid.cell_center(storm.source_row, storm.source_column))
                for storm in self.catalog.storms]

    def storms_rows(self, realization: int | None, basin_path: str | None) -> tuple[Any, ...]:
        """The ``storms.csv`` rows of a realization (every realization with None).

        Under ``storm_naming`` ``hms-runner`` each row names the event's own storm (``e<NNNNNN>_<YYYYMMDD>.dss``) and
        carries the catalog storm's date. The basin path comes from the ``basin_file_index`` input when it is given,
        else from ``basin_path_template``.
        """
        storms_csv = engine_module("storms-csv")
        a = self.attributes
        indexed = self.basin_paths(realization)
        if indexed is not None:
            if basin_path is not None:
                raise ConfigurationError("Give basin_path_template or the basin_file_index input, not both.")
            basin_path = indexed
        elif basin_path is None:
            raise ConfigurationError("storms.csv needs basin paths: give the basin_file_index input or "
                                     "basin_path_template.")
        runner = a["storm_naming"] == "hms-runner"
        count = len(self.catalog.storms)
        storm_paths = ["storm.dss"] * count if runner else self.storm_file_names()
        storm_types = ["1"] * count if runner else None
        if "watershed_anchor" not in self._loaded:
            if self.bundle is not None:
                region = self.region()
                self._loaded["watershed_anchor"] = (region.anchor_row, region.anchor_column)
            else:
                self._loaded["watershed_anchor"] = watershed_anchor(self.context, self.catalog)
        options: dict[str, Any] = {"watershed_anchor": self._loaded["watershed_anchor"]}
        if a["storm_center_rule"] == "grid-center-minus-offset":
            options["storm_centers"] = self.storm_centers()
        else:
            grid = self.catalog.grid
            options["source_placements"] = [grid.flat_index(storm.source_row, storm.source_column)
                                            for storm in self.catalog.storms]
        offset = self.event_number_offset() if a["numbering"] == "event-index" else 1
        with refusals("the storms.csv rows"):
            rows = storms_csv.storms_rows_from_recipe(
                self.recipe, grid=self.catalog.grid, storm_paths=storm_paths, basin_path=basin_path,
                realization=realization, storm_center_unit=a["storm_center_unit"],
                storm_center_rule=a["storm_center_rule"], event_number_offset=offset, numbering=a["numbering"],
                storm_types=storm_types, **options)
        if not runner:
            return rows
        import dataclasses

        import numpy as np
        from stochastics.exports.dss import event_storm_name

        events = self.recipe.events()
        selected = np.asarray(events["status"]) == 0
        if realization is not None:
            selected &= np.asarray(events["realization_id"]) == int(realization)
        storms = np.asarray(events["storm_index"], dtype=np.int64)[selected].tolist()
        renamed = []
        with refusals("the events' storm names"):
            for row, storm in zip(rows, storms, strict=True):
                date = self.catalog.storms[storm].storm_date
                renamed.append(dataclasses.replace(row, storm_path=f"{event_storm_name(row.event_number, date)}.dss",
                                                   storm_date=f"{date.year:04d}{date.month:02d}{date.day:02d}"))
        return tuple(renamed)

    def domain_artifact(self, path_key: str, suffix: str) -> Path:
        """Copy a ``domain`` input directory to ``domain<suffix>`` (the engine readers check the name)."""
        if path_key not in self._artifacts:
            target = self.context.work_directory / f"domain{suffix}"
            copy_tree(_required_input(self.context, "domain", path_key), target)
            self._artifacts[path_key] = target
        return self._artifacts[path_key]

    def chunk_cache(self, windows: list[tuple[datetime, int]], temperature: bool = False) -> Path:
        """Return a cache holding the AORC chunks of the windows (start, hours): the declared input, or fetched.

        With ``temperature`` the windows' AORC 2-m temperature chunks are fetched too (the archive fallback); a
        published cache must already hold them (``build-catalog`` ``include_temperature_chunks``).
        """
        context, a = self.context, self.attributes
        if a["aorc_chunk_source"] == "cache-input":
            return _required_input(context, "aorc_cache")
        root = context.work_directory / "aorc-cache"
        fetched = self._loaded.setdefault("fetched", set())
        if (tuple(windows), temperature) in fetched or (temperature is False and (tuple(windows), True) in fetched):
            return root
        source = self.object_source()
        for start, hours in windows:
            text = start.strftime("%Y-%m-%dT%H")
            geometry = self.domain_artifact("geometry", ".geometry")
            if source is not None:
                fetch_scan_chunks(root, geometry, text, text, hours, source=source, workers=context.workers.workers,
                                  confirm=bool(a["confirm_archive_download"]))
                continue
            fetch = ["fetch", "--geometry", str(geometry), "--first-start", text, "--last-start", text,
                     "--duration", str(hours), "--cache-dir", str(root), "--workers", str(context.workers.workers)]
            if "archive_base_url" in a:
                fetch += ["--base-url", a["archive_base_url"]]
            fetch.append("--yes" if a["confirm_archive_download"] else "--budget-only")
            run_archive(fetch)
            if not a["confirm_archive_download"]:
                raise ConfigurationError("export-event needs the AORC chunks of the event: set "
                                         "confirm_archive_download to true to accept the budget logged above, or "
                                         "declare an aorc_cache input with aorc_chunk_source cache-input.")
        if temperature:
            context.summary["temperature_chunks"] = fetch_temperature_chunks(
                root, self.sampling_map(), [start for start, _ in windows], self.duration_hours,
                workers=context.workers.workers, confirm=bool(a["confirm_archive_download"]),
                base_url=a.get("archive_base_url"), source=source)
        fetched.add((tuple(windows), temperature))
        return root

    def object_source(self) -> Any:
        """The signed mirror of the archive fallback, built once, or None for the anonymous route."""
        if "object_source" not in self._loaded:
            source = aorc_object_source(self.attributes, self.context.environment)
            if source is not None:
                self.context.summary["aorc_source"] = {"route": "signed-mirror", "mirror": source.source_identity}
            self._loaded["object_source"] = source
        return self._loaded["object_source"]

    def sampling_map(self) -> Any:
        """The domain's sampling map, checked against the scan geometry the catalog was extracted over."""
        if "sampling_map" not in self._loaded:
            from stochastics.archive.mirror.extract import read_sampling_map
            from stochastics.catalog.blob import read_blob_header

            with reading_input("domain"):
                sampling_map = read_sampling_map(self.domain_artifact("sampling_map", ".shg4k"))
            with reading_input("catalog"):
                recorded = read_blob_header(self.blob_path).provenance.get("geometry_fingerprint")
            if recorded is not None and recorded != sampling_map.geometry_fingerprint:
                raise InputError(f"The sampling map was built for scan geometry {sampling_map.geometry_fingerprint}, "
                                 f"but the catalog was extracted over scan geometry {recorded}.", data_source="domain")
            self._loaded["sampling_map"] = sampling_map
        return self._loaded["sampling_map"]

    def source_catalog(self) -> tuple[Any, Any]:
        """The unadjusted catalog a normalized catalog was produced from: the ``source_catalog`` input, checked."""
        if "source_catalog" not in self._loaded and self.bundle is not None:
            entry = self.study_entry
            if entry is not None and "source_catalog" in entry:
                self._loaded["source_catalog"] = entry["source_catalog"]
            else:
                self._loaded["source_catalog"] = _bundle_source_catalog(self.bundle, self.normalization)
                if entry is not None:
                    entry["source_catalog"] = self._loaded["source_catalog"]
        if "source_catalog" not in self._loaded:
            catalog, _, data_valid = load_catalog(_required_input(self.context, "source_catalog"))
            expected = self.normalization.source_catalog_fingerprint
            if catalog.content_fingerprint != expected:
                raise InputError(f"source_catalog (content fingerprint {catalog.content_fingerprint}) is not the "
                                 f"unadjusted catalog the normalization record names ({expected}).",
                                 data_source="source_catalog")
            self._loaded["source_catalog"] = (catalog, data_valid)
        return self._loaded["source_catalog"]

    def normal_grid(self) -> Any:
        """The record's normal grid, read from the ``normal_grid`` raster onto the catalog grid and checked."""
        if "normal_grid" not in self._loaded and self.bundle is not None:
            self._loaded["normal_grid"] = self.bundle.normal_grid  # its fingerprint checked by read_study_bundle
        if "normal_grid" not in self._loaded:
            from stochastics.normalization import read_normal_grid

            record, a = self.normalization, self.attributes
            margin = normal_grid_margin(a, self.region())
            with reading_input("normal_grid"):
                normal = read_normal_grid(_required_input(self.context, "normal_grid"), self.catalog.grid,
                                          duration_hours=record.duration_hours,
                                          annual_exceedance_probability=record.annual_exceedance_probability,
                                          units=record.normal_grid_units, resampling=a["normal_grid_resampling"],
                                          band=int(a["normal_grid_band"]), margin_cells=margin,
                                          statistic=record.statistic)
            self.context.summary["normal_grid_margin_cells"] = margin
            if normal.fingerprint != record.normal_grid_fingerprint:
                raise InputError("The normal_grid raster, read with normal_grid_resampling, normal_grid_band and "
                                 "the margin, is not the normal grid the normalization record names.",
                                 data_source="normal_grid")
            self._loaded["normal_grid"] = normal
        return self._loaded["normal_grid"]

    def region(self) -> Any:
        """The valid placements of the watershed and transposition_domain inputs on the catalog (bound once)."""
        if "region" not in self._loaded:
            self._loaded["region"] = (self.bundle.geometry.region if self.bundle is not None else
                                      bind_geometry(self.context, (self.catalog, self.data_valid)).region)
        return self._loaded["region"]

    def kernels(self) -> Any:
        """The recipe's kernels from the study bundle: its catalog over its basin geometry.

        The catalog is the one the recipe was decided on (``_study_recipe_catalog``). The masks are the sub-basins,
        or the watershed alone where the SOP v2+ arm's parametric step recorded that the sub-basins do not partition
        it.
        """
        entry = self.study_entry
        if entry is not None and "kernels" in entry:
            return entry["kernels"]
        if "kernels" not in self._loaded:
            from stochastics.transposition.kernels import ResponseKernels

            geometry = self.bundle.geometry
            parametric = (_study_record(self.recipe) or {}).get("parametric") or {}
            masks = [geometry.watershed] if parametric.get("masks") == "watershed" else list(geometry.sub_basins)
            with refusals("the study's kernels"):
                catalog = (entry["recipe_catalog"] if entry is not None
                           else _study_recipe_catalog(self.bundle, self.recipe))
                self._loaded["kernels"] = ResponseKernels(catalog, geometry.watershed, geometry.region,
                                                          masks).prepare()
            if entry is not None:
                entry["kernels"] = self._loaded["kernels"]
        return self._loaded["kernels"]

    def event_temperature_pathname(self, event: _Event, storm_index: int) -> str:
        """The first DSS pathname of the event's own temperature, as ``export_event`` writes it."""
        months = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
        start = self.bundle.temperature.block_start(storm_index)
        size_km = round(self.catalog.grid.cell_width / 1000.0)
        label = f"{start.day:02d}{months[start.month - 1]}{start.year:04d}"
        area = self.attributes["dss_area_name"].upper()
        return f"/SHG{size_km}K/{area}/TEMPERATURE/{label}:0000/{label}:2400/EVENT{event.index}/"

    def displacement(self, event: _Event) -> tuple[int, int]:
        """How far the event's placement moves its storm (``storm_displacement`` over the bound placement region)."""
        from stochastics.normalization import storm_displacement

        if event.placement_index is None:
            raise ConfigurationError("The recipe events carry no placement_index; the isopercentile ratio needs the "
                                     "event's placement.")
        region = self.region()
        if event.placement_index not in {int(value) for value in region.placement_indices}:
            raise InputError(f"Event {event.index} is placed at {event.placement_index}, not a valid placement of the "
                             "watershed and transposition_domain inputs.", data_source="watershed")
        with refusals("the storm displacement"):
            return storm_displacement(region, event.placement_index)


# -- formats -----------------------------------------------------------------------------------------------------


def _event_manifests(study: _Study, directory: Path, formats: list[str]) -> list[str]:
    """Write the event-manifest view of a realization and the row of one event."""
    if "event-manifest" not in formats and "event-manifest-row" not in formats:
        return []
    import pyarrow.compute as pc
    from stochastics.archive.manifest import write_event_manifest
    from stochastics.recipe.views import to_event_manifest

    a, catalog, recipe = study.attributes, study.catalog, study.recipe
    dates = storm_dates(catalog)
    stem = a["output_stem"]
    written: list[str] = []
    if "event-manifest" in formats:
        with refusals("the event-manifest view"):
            table, metadata = to_event_manifest(recipe, storm_dates=dates, grid_columns=catalog.grid.columns,
                                                realization=int(a["realization"]))
            paths = write_event_manifest(directory / f"{stem}-realization-{a['realization']}", table, metadata)
        written.extend(p.name for p in paths)
    if "event-manifest-row" in formats:
        event = study.event()
        if event.draw_id is None:
            raise ConfigurationError(f"Event {event.index} has no draw identity; its design has no event-manifest "
                                     "view.")
        with refusals("the event-manifest view"):
            table, metadata = to_event_manifest(recipe, storm_dates=dates, grid_columns=catalog.grid.columns,
                                                realization=event.realization)
            row = table.filter(pc.equal(table["event_id"], event.draw_id))
            if row.num_rows != 1:
                raise ConfigurationError(f"The event-manifest view holds {row.num_rows} rows for the draw of event "
                                         f"{event.index}; expected one.")
            paths = write_event_manifest(directory / f"{stem}-event-{event.index}", row, metadata)
        written.extend(p.name for p in paths)
    return written


def _storms_csv(study: _Study, target: Path) -> list[str]:
    """Write ``storms.csv``, ``storms.weights.csv`` and ``storms.crs.json`` of a realization (or of all)."""
    storms_csv = engine_module("storms-csv")
    a = study.attributes
    realization = None if a["storms_table_all_realizations"] else int(a["realization"])
    rows = study.storms_rows(realization, a.get("basin_path_template"))
    offset = study.event_number_offset() if a["numbering"] == "event-index" else 1
    with refusals("the storms.csv files"):
        sidecar = storms_csv.crs_sidecar(source_crs=study.catalog.grid.crs, storm_center_unit=a["storm_center_unit"],
                                         storm_center_rule=a["storm_center_rule"],
                                         include_weight_columns=a["include_weight_columns"],
                                         event_number_offset=offset, recipe=study.recipe, numbering=a["numbering"])
        paths = storms_csv.write_storms_csv(target / _STORMS_TABLE, rows, sidecar=sidecar,
                                            include_weight_columns=a["include_weight_columns"],
                                            write_weights_table=a["write_weights_table"])
    study.context.summary["storms_csv_rows"] = len(rows)
    return [path.name for path in paths if path is not None]


def _ffrd(study: _Study, target: Path, export_format: str) -> list[str]:
    """Write one of the FFRD files over every routed event of the recipe, numbered as storms.csv is."""
    ffrd = engine_module(export_format)
    a, recipe = study.attributes, study.recipe
    numbering = a["numbering"]
    if numbering == "event-index" and study.event_number_offset() != 1:
        raise ConfigurationError(f"{export_format} numbers events event_index + 1 under numbering 'event-index', but "
                                 f"storms.csv here is numbered from an offset of {study.event_number_offset()}; use "
                                 "numbering 'exported' so both name each event alike.")
    if export_format == "ffrd-seeds":
        seed = recipe.manifest.seeds.master_seed
        if seed is None:
            raise ConfigurationError("ffrd-seeds derives every plugin's seeds from the recipe's master seed, and this "
                                     "recipe records none.", data_source="recipe")
        with refusals("seeds.json"):
            path = ffrd.write_seeds_json(recipe, list(a["ffrd_plugins"]), target / "seeds.json",
                                         master_seed=int(seed), numbering=numbering)
        study.context.summary["ffrd_seeds"] = {"plugins": sorted(a["ffrd_plugins"]), "master_seed": int(seed)}
        return [path.name]
    if export_format == "ffrd-blocks":
        with refusals("blocks.json"):
            path = ffrd.write_blocks_json(recipe, target / "blocks.json", numbering=numbering)
        return [path.name]
    from stochastics.apply.fragility import failure_elevations

    if "no_failure_values" in a:
        values = dict(a["no_failure_values"])
        if a["no_failure"] == "refuse":
            raise ConfigurationError("no_failure_values gives each structure's no-failure elevation, which "
                                     "no_failure 'refuse' forbids; give one or the other.")
        unknown = sorted(set(values) - set(a["fragility_locations"]))
        if unknown:
            raise ConfigurationError(f"no_failure_values names structures {unknown} not in fragility_locations.")
        rule = values
    else:
        rule = a["no_failure"]
    with refusals("the failure elevations"):
        table = failure_elevations(recipe, dict(a["fragility_locations"]), no_failure=rule)
        files = ffrd.write_failure_elevations(target, recipe, table, numbering=numbering)
    study.context.summary["failure_elevations"] = {"events": len(files.event_files), "locations": list(table.locations),
                                                   "no_failure_events": int(table.no_failure.sum())}
    return [p.relative_to(target).as_posix() for p in (files.table, files.sidecar, *files.event_files)]


def _modified_time(context: ActionContext) -> datetime:
    """The ``.grid`` modified time: the required ``grid_modified_time``, converted to UTC, in whole seconds.

    The time is an attribute, never the clock, so the ``.grid`` of a rerun is byte-identical (cc-standards
    STD-DET-008).
    """
    text = context.attributes.get("grid_modified_time")
    if text is None:
        raise ConfigurationError("hms-grid needs grid_modified_time (the .grid is byte-stable only with a given "
                                 "time).")
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise ConfigurationError(f"grid_modified_time {text!r} is not an ISO 8601 date and time.") from None
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(microsecond=0)


def _model_grid_blocks(text: str) -> list[str]:
    """The blocks of the model's own grid file that are neither its manager block nor a storm's grids.

    hms-runner keeps every grid that is not a precipitation or temperature grid (the snow-state grids, a
    ``-Normal`` bias grid) whatever its name, so an event's grid file carries the model's blocks of those kinds
    beside the event's own two grids.
    """
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in text.lstrip("\ufeff").replace("\r\n", "\n").split("\n"):
        if not current and not line.strip():
            continue
        current.append(line)
        if line.strip().startswith("End:"):
            blocks.append(current)
            current = []
    kept = []
    for block in blocks:
        if block[0].startswith("Grid Manager:"):
            continue
        kind = next((line.split(":", 1)[1].strip() for line in block if line.strip().startswith("Grid Type:")), "")
        if kind == "Temperature" or (kind.startswith("Precipitation") and "-Normal" not in kind):
            continue
        kept.append("\n".join(block))
    return kept


def _event_grid(study: _Study, target: Path, event: _Event) -> list[str]:
    """Write the event's grid file for hms-runner: its own precipitation and temperature grids, then the model's."""
    hms_grid = engine_module("hms-grid")
    dss = engine_module("dss-precipitation")
    from pyproj import Transformer

    a = study.attributes
    storm_index = study.storm_of(event)
    storm = study.catalog.storms[storm_index]
    name = study.runner_storm_name(event)
    with refusals("the storm-centre projection"):
        transformer = Transformer.from_crs(study.catalog.grid.crs,
                                           hms_grid.STORM_CENTER_UNITS[a["storm_center_unit"]], always_xy=True)
        x, y = transformer.transform(*study.storm_centers()[storm_index])
    first = dss.storm_stamps(storm.storm_date, 1)[0]
    with refusals("the .grid records"):
        precipitation = [dss.grid_pathname("precipitation", first, a["dss_area_name"], version=a["dss_version"])]
        if a["temperature_source"] == "event-lapse":
            temperature = [study.event_temperature_pathname(event, storm_index)]
        elif a["dss_include_temperature"]:
            temperature = [dss.grid_pathname("temperature", first, a["dss_area_name"], version=a["dss_version"])]
        else:
            temperature = None
        records = hms_grid.storm_grid_records([name], precipitation_pathnames=precipitation,
                                              temperature_pathnames=temperature, storm_centers=[(float(x), float(y))],
                                              dss_directory=a["grid_dss_directory"])
        text = hms_grid.write_grid_file(records, manager_name=a["grid_manager_name"],
                                        modified=_modified_time(study.context), schema="hms-4.13")
    model = study.context.optional_input("model_grid")
    if model is not None:
        blocks = _model_grid_blocks(_read_text(model, "model_grid"))
        if blocks:
            text = text + "\r\n\r\n" + "\r\n\r\n".join(block.replace("\n", "\r\n") for block in blocks)
    path = target / f"{a['output_stem']}.grid"
    path.write_bytes(text.encode("utf-8"))
    study.context.summary["hms_grid"] = {"scope": "event", "storm_name": name,
                                         "model_blocks": 0 if model is None else len(blocks)}
    return [path.name]


def _hms_grid(study: _Study, target: Path) -> list[str]:
    """Write the Grid Manager file of the catalog: one precipitation grid per storm, in catalog order."""
    hms_grid = engine_module("hms-grid")
    dss = engine_module("dss-precipitation")
    from pyproj import Transformer

    a = study.attributes
    with refusals("the storm-centre projection"):
        transformer = Transformer.from_crs(study.catalog.grid.crs,
                                           hms_grid.STORM_CENTER_UNITS[a["storm_center_unit"]], always_xy=True)
    records = []
    with refusals("the .grid records"):
        for storm, name, (x, y) in zip(study.catalog.storms, study.storm_file_names(), study.storm_centers(),
                                       strict=True):
            projected_x, projected_y = transformer.transform(x, y)
            pathname = dss.grid_pathname("precipitation", dss.storm_stamps(storm.storm_date, 1)[0],
                                         a["dss_area_name"], version=a["dss_version"])
            records.append(hms_grid.GridRecord(name=name.removesuffix(".dss"), grid_type="Precipitation",
                                               dss_file_name=f"{a['grid_dss_directory']}/{name}",
                                               dss_pathname=pathname, storm_center_x=float(projected_x),
                                               storm_center_y=float(projected_y)))
        text = hms_grid.write_grid_file(records, manager_name=a["grid_manager_name"],
                                        modified=_modified_time(study.context), schema=a["grid_schema"])
    path = target / f"{a['output_stem']}.grid"
    path.write_bytes(text.encode("utf-8"))
    return [path.name]


def _read_text(path: Path, name: str) -> str:
    """Read a HEC-HMS text file with its line endings kept."""
    with reading_input(name):
        return path.read_bytes().decode("utf-8")


def _hms_met(study: _Study, target: Path, event: _Event) -> list[str]:
    """Write the event's meteorologic model and control specification."""
    hms_met = engine_module("hms-met")
    from stochastics.exports.dss import storm_grid_start

    a, context = study.attributes, study.context
    storm_index = study.storm_of(event)
    storm = study.catalog.storms[storm_index]
    number = study.event_number(event)
    template = None if study.context.optional_input("basin_file_index") is not None else "-"
    rows = [row for row in study.storms_rows(event.realization, template) if row.event_number == number]
    if len(rows) != 1:
        raise ConfigurationError(f"The storms.csv rows of realization {event.realization} hold {len(rows)} rows for "
                                 f"event number {number}; expected one.")
    met_path = _required_input(context, "meteorologic_model")
    control_path = _required_input(context, "control_specification")
    met_text = _read_text(met_path, "meteorologic_model")
    control_text = _read_text(control_path, "control_specification")
    rule = a["control_start_rule"]
    if rule == "event-start" and event.event_start is None:
        raise ConfigurationError(f"Event {event.index} carries no event_start; use control_start_rule storm-start or "
                                 "unchanged.")
    with refusals("the control specification"):
        if rule == "event-start":
            start = event.event_start
        elif rule == "storm-start":
            start = storm.storm_date
        else:
            start = hms_met.read_control_start(control_text)
        hours = int(a.get("simulation_duration_hours", study.duration_hours))
        control = hms_met.rewrite_control(control_text, start=start, end=hms_met.control_end(start, hours))
        shift = hms_met.time_shift_minutes(start, storm_grid_start(storm.storm_date),
                                           additional_minutes=int(a["time_shift_additional_minutes"]))
    grid_name = (study.runner_storm_name(event) if a["storm_naming"] == "hms-runner"
                 else study.storm_file_names()[storm_index].removesuffix(".dss"))
    with refusals("the meteorologic model"):
        met = hms_met.rewrite_met(met_text, precipitation_grid_name=grid_name, storm_center_x=rows[0].x,
                                  storm_center_y=rows[0].y,
                                  normalize_time_shift=a["time_shift_method"] == "NORMALIZE",
                                  time_shift_minutes=shift, shift_temperature=a["shift_temperature"])
    written = []
    for source, text in ((met_path, met), (control_path, control)):
        (target / source.name).write_bytes(text.encode("utf-8"))
        written.append(source.name)
    context.summary["hms_met"] = {"precipitation_grid_name": grid_name, "time_shift_minutes": shift,
                                  "control_start": start.isoformat(), "storm_center": [rows[0].x, rows[0].y]}
    return written


def _extracted_from_catalog(study: _Study, storm_index: int, catalog: Any, data_valid: Any,
                            depths: Any = None) -> Any:
    """Wrap a millimetre catalog block on the 4-km SHG grid (or ``depths`` on its footprint) as an extraction."""
    import numpy as np
    from stochastics.archive.mirror.extract import SHG_CELL_SIZE, ExtractedStorm, footprint_lower_left

    grid = catalog.grid
    storm = catalog.storms[storm_index]
    try:
        lower_left_x, lower_left_y = footprint_lower_left(grid, storm.footprint_row, storm.footprint_column)
    except ValueError:
        raise ConfigurationError(f"dss_grid_source 'catalog' needs a catalog on the 4-km SHG grid (cells of "
                                 f"{SHG_CELL_SIZE:g} m from a whole SHG cell); this catalog's grid has cells of "
                                 f"{grid.cell_width:g} by {grid.cell_height:g} from ({grid.origin_x!r}, "
                                 f"{grid.origin_y!r}). Use dss_grid_source 'aorc-cache'.",
                                 data_source="catalog") from None
    steps, rows, columns = storm.shape
    observed = np.asarray(data_valid[storm.footprint_row:storm.footprint_row + rows,
                                     storm.footprint_column:storm.footprint_column + columns], dtype=bool)
    with refusals("the catalog storm block"):
        return ExtractedStorm(start=np.datetime64(storm.storm_date, "s"),
                              depths=storm.block if depths is None else depths,
                              lower_left_x=lower_left_x, lower_left_y=lower_left_y, observed=observed,
                              fill_cells=steps * int(np.count_nonzero(~observed)), depth_unit="mm")


def _whole_window(extractor: Any, extracted: Any, storm: Any, storm_index: int) -> Any:
    """The catalog storm's hours from the start of ``extracted``, an hour without data in any cell read as dry.

    The counts are ``grid_counts``'s, the read Stochastics' POT build makes, and a fill count is dry (depth 0.0) the way
    that build reads it; every other count decodes as ``extract`` decodes it, ``float32(k * SCALE_FACTOR)`` millimetres,
    so the hours before the first hour without data are ``extracted``'s. A fill depth is marked missing (the DSS writes
    it undefined) as ``extract`` marks it, except in an hour without data in any cell: a DSS record needs data, so
    there the cells observed in the storm hold the catalog's 0.0 and only the never-observed cells stay missing.

    The catalog storm must be dry in every such hour: an hour the archive holds no data in but the catalog holds rain
    in is a cache that is not the catalog's (a chunk recorded absent, another snapshot), refused as ``extract``'s
    shorter block was.
    """
    import numpy as np
    from stochastics.archive.conventions import FILL_VALUE, SCALE_FACTOR
    from stochastics.archive.mirror.extract import ExtractedStorm

    stamps, counts = extractor.grid_counts(extracted.start, storm.steps)
    missing = counts == FILL_VALUE
    if np.any((counts < 0) & ~missing):
        raise ValueError(f"The window starting {extracted.start} holds a negative precipitation count other than the "
                         "fill value.")
    empty = missing.all(axis=(1, 2))
    wet = [str(stamp) for stamp, block in zip(stamps[empty], np.asarray(storm.block)[empty], strict=True)
           if np.any(block != 0.0)]
    if wet:
        raise InputError(f"The AORC chunks hold no data at {', '.join(wet[:3])}{' ...' if len(wet) > 3 else ''}, where "
                         f"catalog storm {storm_index} ({storm.storm_date}) holds rain; the cache is not the one the "
                         "catalog was built from.", data_source="aorc_cache")
    depths = np.where(missing, 0.0, counts.astype(np.float64) * SCALE_FACTOR).astype(np.float32)
    observed = ~missing.all(axis=0)
    missing[empty] = ~observed
    whole = ExtractedStorm(start=extracted.start, depths=depths, lower_left_x=extracted.lower_left_x,
                           lower_left_y=extracted.lower_left_y, observed=observed,
                           fill_cells=int(np.count_nonzero(missing)), depth_unit="mm",
                           missing_observed_values=int(np.count_nonzero(missing[:, observed])), missing_mask=missing)
    if not np.array_equal(whole.depths[:extracted.steps], extracted.depths):
        raise RuntimeError(f"The window starting {extracted.start} read twice gives two depths before its first hour "
                           "without data.")
    return whole


def _extracted_from_cache(study: _Study, storm_index: int) -> Any:
    """Re-extract a storm in millimetres from the AORC chunks through the domain's sampling map."""
    import numpy as np
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.mirror.extract import StormExtractor, grid_lower_left_cell

    storm = study.catalog.storms[storm_index]
    sampling_map = study.sampling_map()
    root = study.chunk_cache([(storm.storm_date, study.duration_hours)],
                             temperature=study.attributes["dss_include_temperature"])
    with reading_input("aorc_cache"), refusals("the storm extraction"):
        with StormExtractor(ChunkCache(root), sampling_map, duration_hours=study.duration_hours, depth_unit="mm",
                            workers=study.context.workers.workers) as extractor:
            extracted = extractor.extract(np.datetime64(storm.storm_date, "s"))
            if extracted.steps < storm.steps <= study.duration_hours:
                # extract stops at the first hour without data in any cell, as a stormhub build does; a catalog built
                # over fixed windows (Stochastics' POT build) kept the hours after it, so its own window is read.
                extracted = _whole_window(extractor, extracted, storm, storm_index)
    grid = study.catalog.grid
    footprint = extracted.footprint(*grid_lower_left_cell(grid))
    if footprint != (storm.footprint_row, storm.footprint_column) or extracted.depths.shape != storm.shape:
        expected = (storm.footprint_row, storm.footprint_column)
        raise InputError(f"The storm extracted at {storm.storm_date} (footprint {footprint}, {extracted.steps} steps) "
                         f"is not catalog storm {storm_index} (footprint {expected}, {storm.steps} steps).",
                         data_source="domain")
    return extracted


def _hyetographs(path: Path) -> tuple[list[str], Any]:
    """Read the sub-basin hyetographs: a header of sub-basin names, then one row of depths per interval."""
    import numpy as np

    with reading_input("sub_basin_hyetographs"):
        rows = [row for row in csv.reader(io.StringIO(path.read_bytes().decode("utf-8"))) if row]
        if len(rows) < 2:
            raise ValueError("the table needs a header of sub-basin names and at least one interval.")
        names = [name.strip() for name in rows[0]]
        if any(len(row) != len(names) for row in rows[1:]):
            raise ValueError(f"every row must hold {len(names)} values, one per sub-basin.")
        values = np.array([[float(cell) if cell.strip() else math.nan for cell in row] for row in rows[1:]],
                          dtype=np.float64)
    return names, values.T


def _extracted(study: _Study, storm_index: int) -> Any:
    """The event storm's unadjusted depths in millimetres on its SHG cells (re-extracted, or a catalog block)."""
    record = study.normalization
    if record is None and study.catalog.climatology_adjustment is not None:
        raise ConfigurationError("The catalog carries a climatology adjustment (a normalized catalog); declare its "
                                 "normalization_record so the exported storm is normalized exactly once.",
                                 data_source="normalization_record")
    if study.attributes["dss_grid_source"] != "catalog":
        return _extracted_from_cache(study, storm_index)
    if record is None:
        data_valid = study.data_valid
        if data_valid is None:  # a study bundle's blob: its validity grid, read once a process
            entry = study.study_entry
            if entry is None or entry.get("data_valid") is None:
                data_valid = _on_demand_blob(study.blob_path, study.catalog.content_fingerprint)[1]
                if entry is not None:
                    entry["data_valid"] = data_valid
            else:
                data_valid = entry["data_valid"]
        return _extracted_from_catalog(study, storm_index, study.catalog, data_valid)
    # A normalized catalog holds blocks divided by the normal grid: the storm comes from the unadjusted source.
    source, data_valid = study.source_catalog()
    return _extracted_from_catalog(study, storm_index, source, data_valid)


def _precipitation(study: _Study, storm_index: int, event: _Event) -> Any:
    """The storm's precipitation grids, scaled by the engine when this package applies the isopercentile ratio.

    ``grids_from_extracted_storm`` rebuilds the unadjusted grids; with ``applied_by`` stochastics
    ``normalized_shg_grids`` scales them by the ratio of the event's move (``storm_displacement``), the grid-level
    twin of ``normalized_storm_block``. An event that carries a ``multiplier`` (a parametric design scales the entire
    pattern) then has every cell multiplied by it, in binary64, so the written binary32 cell is cast once; the
    temperature is never scaled.
    """
    dss = engine_module("dss-precipitation")
    extracted = _extracted(study, storm_index)
    with refusals("the SHG grids of the storm"):
        grids = dss.grids_from_extracted_storm(extracted)
    record = study.normalization
    if record is not None and record.applied_by == "stochastics":
        normalization = engine_module("normalized-dss")
        displacement = study.displacement(event)
        with refusals("the normalized SHG grids"):
            grids = normalization.normalized_shg_grids(grids, study.catalog, storm_index, displacement,
                                                       study.normal_grid(), record,
                                                       outside_grid=study.attributes["normalization_outside_grid"])
    if event.multiplier is None or event.multiplier == 1.0:
        return grids
    import dataclasses

    if not (event.multiplier > 0.0):
        raise InputError(f"Event {event.index} carries multiplier {event.multiplier}; a storm is scaled by a positive "
                         "multiplier.", data_source="recipe")
    return dataclasses.replace(grids, values=grids.values * event.multiplier)


def _temperature(study: _Study, storm_index: int) -> Any:
    """The event storm's AORC 2-m temperature grids, extracted through the domain's sampling map."""
    import numpy as np
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.mirror.extract import TemperatureExtractor

    dss = engine_module("dss-precipitation")
    storm = study.catalog.storms[storm_index]
    root = study.chunk_cache([(storm.storm_date, study.duration_hours)], temperature=True)
    with reading_input("aorc_cache"), refusals("the storm temperature extraction"):
        with TemperatureExtractor(ChunkCache(root), study.sampling_map(), duration_hours=study.duration_hours,
                                  workers=study.context.workers.workers) as extractor:
            field = extractor.extract(np.datetime64(storm.storm_date, "s"))
        return dss.grids_from_extracted_temperature(field)


def _dss(study: _Study, target: Path, event: _Event) -> list[str]:
    """Write the event storm's SHG grids as DSS, and the sub-basin gage series when hyetographs are given."""
    dss = engine_module("dss-precipitation")
    a, context = study.attributes, study.context
    storm_index = study.storm_of(event)
    storm = study.catalog.storms[storm_index]
    layout = a["dss_layout"]
    rank = study.header[storm_index].source_rank
    if layout == "storm-cloud" and rank is None:
        raise ConfigurationError("The storm-cloud layout names files by source rank; the catalog records none.",
                                 data_source="catalog")
    grids = _precipitation(study, storm_index, event)
    temperature = _temperature(study, storm_index) if a["dss_include_temperature"] else None
    numbers = {"rank": int(rank), "duration_hours": study.duration_hours} if layout == "storm-cloud" else {}
    runner_name = study.runner_storm_name(event) if a["storm_naming"] == "hms-runner" else None
    if a["temperature_source"] == "event-lapse":
        path = _event_lapse_dss(study, target / f"{runner_name}.dss", event, grids)
    else:
        with refusals("the SHG grids of the storm"):
            path = dss.export_storm(target, area_name=a["dss_area_name"], precipitation=grids,
                                    temperature=temperature, layout=layout, version=a["dss_version"], **numbers)
    if runner_name is not None and path.name != f"{runner_name}.dss":
        # hms-runner copies the file storms.csv names and filters the grids on that name.
        renamed = path.with_name(f"{runner_name}.dss")
        path.replace(renamed)
        path = renamed
    written = [path.name]
    hyetographs = context.optional_input("sub_basin_hyetographs")
    if hyetographs is not None:
        names, values = _hyetographs(hyetographs)
        gages = target / f"{a['output_stem']}.gages.dss"
        with refusals("the sub-basin gage series"):
            dss.write_gage_series(gages, window_start=storm.storm_date, values=values, locations=names,
                                  variable="precipitation", value_unit=a["hyetograph_depth_unit"],
                                  output_unit=a.get("gage_output_unit"), basin=a["gage_basin_name"],
                                  version=a["gage_version"], interval_hours=int(a["gage_interval_hours"]))
        written.append(gages.name)
    context.summary["dss"] = {"storm_index": storm_index, "file": path.name, "steps": int(grids.steps),
                              "grid_source": a["dss_grid_source"],
                              "temperature": temperature is not None or a["temperature_source"] == "event-lapse",
                              "temperature_source": a["temperature_source"],
                              "normalized_by": None if study.normalization is None else
                              study.normalization.applied_by, "multiplier": event.multiplier}
    return written


EVENT_LAPSE_ARMS = ("sop-v2", "sop-v2plus")
"""The study arms whose events take their own transposed, lapse-adjusted temperature (``event-lapse``)."""


def _check_event_lapse(attributes: dict[str, Any], bundle: Any) -> None:
    """Refuse ``temperature_source: event-lapse`` without a SOP v2 study bundle whose catalog carries temperature.

    Checked once, before any format: the event grid names the event's temperature records and the DSS writes them.
    """
    if attributes["temperature_source"] != "event-lapse":
        return
    if bundle is None:
        raise ConfigurationError("temperature_source 'event-lapse' transposes the study's temperature: give the "
                                 "study_bundle input.", data_source=BUNDLE_INPUT)
    if bundle.arm not in EVENT_LAPSE_ARMS:
        raise ConfigurationError(f"temperature_source 'event-lapse' is the per-event temperature of the arms "
                                 f"{list(EVENT_LAPSE_ARMS)}; this bundle is {bundle.arm}, whose events take the "
                                 "storm's own temperature (catalog-storm).", data_source=BUNDLE_INPUT)
    if bundle.temperature is None:
        raise ConfigurationError("temperature_source 'event-lapse' transposes the study's temperature blocks, and "
                                 "this bundle's catalog carries no temperature.", data_source=BUNDLE_INPUT)


def _event_lapse_dss(study: _Study, path: Path, event: _Event, grids: Any) -> Path:
    """Write the event's DSS through ``export_event``: its storm's precipitation, then its own temperature."""
    dss = engine_module("dss-precipitation")
    bundle, a = study.bundle, study.attributes
    lapse = bool(_study_record(study.recipe)["temperature"]["lapse_adjusted"])
    with refusals("the event's DSS"):
        written = dss.export_event(path, study.recipe, study.kernels(), bundle.temperature, event_id=event.index,
                                   precipitation=grids, area_name=a["dss_area_name"],
                                   elevation=bundle.elevation if lapse else None,
                                   lapse_rate=bundle.lapse_rate if lapse else None, version=a["dss_version"])
    study.context.summary["event_temperature"] = {"records": len(written.temperature), "lapse_adjusted": lapse,
                                                  "first": written.temperature[0]}
    return written.path


def _bias_grid(study: _Study, target: Path) -> list[str]:
    """Stage the normal grid HEC-HMS applies as its bias grid: the very file the catalog was normalized with."""
    normalization = engine_module("hms-bias-grid")
    if study.bundle is not None:
        raise ConfigurationError("hms-bias-grid stages a normal grid for HEC-HMS to apply as its bias grid. A study "
                                 "bundle's catalog is scaled by the package (applied_by stochastics), so HEC-HMS gets "
                                 "no bias grid, and the bundle's normal grid (.npz) is not a file HEC-HMS reads.",
                                 data_source="study_bundle")
    if study.normalization is None:
        raise ConfigurationError("hms-bias-grid stages the normal grid of a normalized catalog; declare its "
                                 "normalization_record.", data_source="normalization_record")
    path = _required_input(study.context, "normal_grid")
    with reading_input("normal_grid"), refusals("the HEC-HMS bias grid"):
        normalization.require_bias_grid_file(study.normalization, path)
    shutil.copyfile(path, target / path.name)
    study.context.summary["hms_bias_grid"] = {"file": path.name,
                                              "sha256": study.normalization.normal_grid_file_sha256}
    return [path.name]


BUNDLE_INPUT = "study_bundle"
"""The study-bundle input (kind ``study-bundle``)."""

BUNDLE_REPLACES = ("catalog", "normalization_record", "normal_grid", "source_catalog", "watershed",
                   "transposition_domain")
"""The inputs a study bundle replaces, refused beside it."""


def _study_recipe_catalog(bundle: Any, recipe: Any) -> Any:
    """The catalog a study recipe was decided on.

    The SOP v2+ arm (the study's parametric design) draws on the parametric fit's catalog: the bundle's catalog at its
    law and rate, without temperature, re-rated to the parent's arrival rate (Stochastics' composer,
    ``stochastics.recipe.study``). Every other arm draws on ``study_catalog``, temperature attached.
    """
    from stochastics.recipe.study import _law_catalog, study_catalog

    record = _study_record(recipe) or {}
    if record.get("parametric") is not None:
        rate = float(record["parametric"]["parent"]["arrival_rate"])
        return _law_catalog(bundle).with_arrival_rate(rate, "user_specified")
    return study_catalog(bundle, recipe.manifest.grid.unit_system)


def _study_record(recipe: Any) -> dict[str, Any] | None:
    """The recipe's ``configuration.study_recipe`` record, or None for a recipe not composed from a study bundle."""
    from stochastics.recipe.study import STUDY_RECIPE

    record = dict(recipe.manifest.configuration).get(STUDY_RECIPE)
    return None if record is None else dict(record)


_STUDY_CACHE: dict[str, Any] = {}
"""The one study a process exported last: its bundle, the recipe's catalog and its prepared kernels.

A study's catalog is gigabytes; hashing a catalog derived from it (the recipe's catalog: re-rated, weights or
temperature attached) and loading its blob each cost minutes. A process that exports many events of one study (a
batch driver) does that once: the entry is reused only for the same bundle folder, whose files' SHA-256 (read every
time) are the same, and the same recipe catalog. Nothing in it is mutated, so every event computes what a fresh
process would."""


def _read_bundle(context: ActionContext, recipe: Any) -> dict[str, Any]:
    """Read the study bundle and check it is the recipe's.

    Returns the study's entry: the bundle, its catalog, header, validity and blob path, and the recipe's catalog
    (``recipe_catalog``, the one object the fingerprint check, the kernels and the temperature export share, so it is
    hashed once). The entry is the process's cached one when it serves the same bundle and recipe catalog.
    """
    from stochastics.recipe.study import read_study_bundle

    beside = [name for name in BUNDLE_REPLACES if name in context.inputs]
    if beside:
        raise ConfigurationError(f"The study_bundle input replaces the inputs {beside}: the bundle holds the catalog, "
                                 "its normalization, the normal grid, the source catalog and the basin geometry.",
                                 data_source=BUNDLE_INPUT)
    record = _study_record(recipe)
    if record is None:
        raise ConfigurationError("The study_bundle input serves a recipe composed from it (sample-events "
                                 "study-recipe); this recipe records no study composition.", data_source="recipe")
    folder = context.input(BUNDLE_INPUT)
    with reading_input(BUNDLE_INPUT):
        bundle = read_study_bundle(folder)
    if dict(record.get("bundle") or {}) != dict(bundle.files):
        raise InputError("The study_bundle is not the bundle the recipe was composed from: its files' SHA-256 "
                         "differ from those the recipe's study_recipe record lists.", data_source=BUNDLE_INPUT)
    parametric = record.get("parametric") or {}
    key = json.dumps([str(Path(folder).resolve()), sorted(bundle.files.items()),
                      recipe.manifest.inputs.get("catalog_fingerprint"), recipe.manifest.grid.unit_system,
                      parametric.get("parent"), parametric.get("masks")], sort_keys=True, default=str)
    entry = _STUDY_CACHE.get(key)
    if entry is None:
        from stochastics.catalog.blob import read_blob_header

        # The bundle's catalog is the reader's on-demand load: each storm is decoded when an event reads it, through a
        # bounded cache, never the whole catalog (gigabytes) at once.
        recorded = recipe.manifest.inputs.get("catalog_fingerprint")
        with refusals("the study catalog"):
            recipe_catalog = _study_recipe_catalog(bundle, recipe)
            if recorded is not None:
                # The recipe's catalog is derived from the bundle files the recipe's record lists, SHA-256 for SHA-256
                # (checked above), the way the composer derives it (tests/test_export_study_bundle.py holds the two
                # equal for every arm), so its fingerprint is bound, not recomputed (load_blob's verified_fingerprint
                # seam for export-event jobs). Under the seasonal law Stochastics' re-rating still hashes the weighted
                # intermediate once a process, through the on-demand cache (bounded memory).
                recipe_catalog = recipe_catalog.with_verified_fingerprints(recorded)
        blob = next(k for k, value in bundle.files.items() if str(value).startswith("content_fingerprint:"))
        with reading_input(BUNDLE_INPUT):
            header = list(read_blob_header(folder / blob).storms)
        entry = {"bundle": bundle, "catalog": bundle.catalog, "header": header, "data_valid": None,
                 "blob_path": folder / blob, "recipe_catalog": recipe_catalog}
        _STUDY_CACHE.clear()  # one study at a time: a catalog is gigabytes
        _STUDY_CACHE[key] = entry
    context.summary["study_bundle"] = {"arm": entry["bundle"].arm, "files": dict(entry["bundle"].files)}
    return entry


def _on_demand_blob(path: Path, fingerprint: str) -> tuple[Any, Any]:
    """A blob whose content fingerprint is known, loaded with its storms decoded on demand: (catalog, validity)."""
    from stochastics.catalog.blob import load_blob

    with reading_input(BUNDLE_INPUT):
        catalog, _, data_valid = load_blob(path, mapped=True, verified_fingerprint=fingerprint)
    return catalog, data_valid


def _bundle_source_catalog(bundle: Any, record: Any) -> tuple[Any, Any]:
    """The unadjusted catalog a bundle's catalog was normalized from: its ``catalog/*.catalog`` of that fingerprint."""
    from stochastics.catalog.blob import read_blob_header

    expected = record.source_catalog_fingerprint
    for path in sorted((bundle.root / "catalog").glob("*.catalog")):
        with reading_input(BUNDLE_INPUT):
            fingerprint = read_blob_header(path).content_fingerprint
        if fingerprint == expected:
            return _on_demand_blob(path, expected)
    raise InputError(f"The study_bundle holds no source catalog of content fingerprint {expected} under catalog/; "
                     "dss_grid_source 'catalog' scales that catalog's storms. Index the source catalog with the "
                     "bundle, "
                     "or use dss_grid_source 'aorc-cache'.", data_source=BUNDLE_INPUT)


def _bundle_normalization(context: ActionContext, bundle: Any) -> Any:
    """The bundle's normalization record, applied exactly once (``require_single_application``)."""
    record = bundle.normalization
    if record is None:
        return None
    engine_module("normalized-dss")
    from stochastics.normalization import require_single_application

    with refusals("the normalization of the HEC-HMS run"):
        require_single_application(record, hms_applies_bias=bool(context.attributes["hms_applies_bias_grid"]))
    context.summary["normalization"] = {"applied_by": record.applied_by, "source": BUNDLE_INPUT,
                                        "hms_applies_bias_grid": context.attributes["hms_applies_bias_grid"]}
    return record


def _normalization(context: ActionContext, catalog: Any) -> Any:
    """Read the normalization record, check it names the catalog and that the ratio is applied exactly once."""
    path = context.optional_input("normalization_record")
    if path is None:
        return None
    engine_module("normalized-dss")
    from stochastics.normalization import IsopercentileNormalization, NormalizedCatalog, require_single_application

    with reading_input("normalization_record"):
        record = IsopercentileNormalization.from_dict(json.loads(path.read_bytes().decode("utf-8")))
    try:
        NormalizedCatalog(catalog, record)
    except ValueError as error:
        raise InputError(f"The catalog (content fingerprint {catalog.content_fingerprint}) is not the normalized "
                         f"catalog the normalization record names: {error}", data_source="catalog") from None
    with refusals("the normalization of the HEC-HMS run"):
        require_single_application(record, hms_applies_bias=bool(context.attributes["hms_applies_bias_grid"]))
    context.summary["normalization"] = {"applied_by": record.applied_by,
                                        "hms_applies_bias_grid": context.attributes["hms_applies_bias_grid"]}
    return record


def _netcdf(study: _Study, target: Path, event: _Event | None) -> list[str]:
    """Write the RainyDay archive of the event storm's days (or of the given day range)."""
    rainyday = engine_module("netcdf")
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.scan_geometry import read_geometry
    from stochastics.exports.rainyday import day_range, day_windows, storm_days

    a = study.attributes
    if event is None:
        try:
            first = datetime.fromisoformat(a["rainyday_first_day"])
            last = datetime.fromisoformat(a["rainyday_last_day"])
        except ValueError as error:
            raise ConfigurationError(f"rainyday_first_day and rainyday_last_day must be dates: {error}") from None
        try:
            days = day_range(first, last)
        except ValueError:
            raise ConfigurationError("rainyday_last_day precedes rainyday_first_day.") from None
    else:
        storm = study.catalog.storms[study.storm_of(event)]
        with refusals("the RainyDay days of the storm"):
            days = storm_days(storm.storm_date, storm.steps, step_hours=float(storm.step_hours))
    root = study.chunk_cache(day_windows(days))
    with reading_input("domain"):
        geometry = read_geometry(study.domain_artifact("geometry", ".geometry"))
    with refusals("the RainyDay archive"):
        written = rainyday.export_rainyday_archive(ChunkCache(root), geometry, [day.date().isoformat() for day in days],
                                                   target, a["rainyday_file_prefix"],
                                                   compression_level=int(a["rainyday_compression_level"]))
    unseen = sum(len(day.unseen_stamps) for day in written)
    if unseen:
        log.warning("netcdf: %d stamps that no AORC store holds were written as the fill value", unseen)
    study.context.summary["netcdf"] = {"days": [day.date().isoformat() for day in days], "unseen_stamps": unseen}
    return [day.path.name for day in written]


def _stac_item(study: _Study, directory: Path, event: _Event, written: list[str]) -> str:
    """Write the event's STAC item: its storm's catalog item with every file of this run as a checksummed asset."""
    engine_module(STAC_FORMAT)
    storm_index = study.storm_of(event)
    storm = study.catalog.storms[storm_index]
    rank = study.header[storm_index].source_rank
    if rank is None:
        raise ConfigurationError("The catalog records no source rank for the event's storm; STAC items are identified "
                                 "by rank.", data_source="catalog")
    blobs = {"catalog": study.blob_path}
    if study.normalization is not None:
        # A normalized catalog is not the blob build-catalog described: its unadjusted source is, when declared.
        source = study.context.optional_input("source_catalog")
        blobs = {}
        if source is not None:
            study.source_catalog()
            blobs = {"source_catalog": source}
    item, collection = catalog_stac_item(_required_input(study.context, "catalog_stac"), study.duration_hours,
                                         int(rank), storm.storm_date, blobs)
    name = write_event_item(directory, item, written, f"{study.attributes['output_stem']}-event-{event.index}.json")
    study.context.summary["stac_item"] = {"file": name, "rank": int(rank), "collection": collection,
                                          "assets": len(written)}
    return name


@dataclass(frozen=True)
class Planned:
    """The recipe an export reads and the rows it writes.

    Parameters
    ----------
    recipe : Any
        The whole recipe (``recipe`` input), or the rows view of one event job (``recipe_slices``).
    rows : list of int or None
        The rows of the job, one per exported unit (a row, or a chain's first row); None for the whole recipe,
        whose row is ``event_index - first_event_number``.
    first_job_number : int or None
        The slice index's number of job 0 (``recipe_slices``), else None.
    job : int or None
        The job (``recipe_slices``), else None.
    """

    recipe: Any
    rows: list[int] | None = None
    first_job_number: int | None = None
    job: int | None = None


def planned(context: ActionContext) -> Planned:
    """Read the recipe of the export: the whole ``recipe`` input, or the one event job of ``recipe_slices``.

    Parameters
    ----------
    context : ActionContext
        The ``export-event`` context.

    Returns
    -------
    Planned
        The recipe (or the job's rows view) and the rows to export.

    Raises
    ------
    ConfigurationError
        Unless exactly one of the inputs is given, for ``recipe_slices`` without ``event_index``, an event number
        outside the run, or a ``first_event_number`` that is not the slice index's (exit 2).
    InputError
        For a recipe, index or slice that does not read or check (exit 3).
    """
    from stochastics.recipe.parquet import read_recipe

    given = [name for name in ("recipe", "recipe_slices") if name in context.inputs]
    if len(given) != 1:
        raise ConfigurationError("Give exactly one of the inputs recipe (the whole recipe) and recipe_slices (a "
                                 "planned run's recipe and slices).", data_source="recipe")
    if given[0] == "recipe":
        if "seeds_json" in context.inputs:
            raise ConfigurationError("seeds_json selects jobs of recipe_slices; it cannot accompany recipe.")
        with reading_input("recipe"):
            return Planned(read_recipe(context.input("recipe")))
    from stochastics.recipe.slices import read_job, read_slice_index, slice_file_name

    a = context.attributes
    if "event_index" not in a:
        raise ConfigurationError("A planned run exports one event job: set event_index to its CC event number.")
    with reading_input("recipe_slices"):
        tables = read_recipe(context.input("recipe_slices", "recipe"), events=False)
        index = read_slice_index(context.input("recipe_slices", "slices"))
    if "first_event_number" in a and int(a["first_event_number"]) != index.first_job_number:
        raise ConfigurationError(f"first_event_number {a['first_event_number']} is not the planned run's "
                                 f"({index.first_job_number}, the slice index's first_job_number).")
    with refusals("the event job"):
        job = index.job_of(int(a["event_index"]))
        number = index.slice_of_job(job)
    assignments = None
    if "seeds_json" in context.inputs:
        from stochastics.sampling.jobs import JobAssignments

        with reading_input("seeds_json"):
            assignments = JobAssignments.read(context.input("seeds_json"))
            assigned = assignments.assignment(int(a["event_index"]), recipe=tables, index=index)
        context.summary["job_assignment"] = {
            "identity": assignments.identity, "sample_id": assigned["sample_id"],
            "event_number": assigned["event_number"], "event_index": assigned["event_index"]}
    context.fetch_deferred("recipe_slices", "slices", slice_file_name(number))
    with reading_input("recipe_slices"):
        if assignments is None:
            rows = read_job(context.input("recipe_slices", "slices"), job, recipe=tables, index=index)
        else:
            rows = assignments.read_job(context.input("recipe_slices", "slices"), int(a["event_index"]),
                                        recipe=tables, index=index)
    events = rows.events()
    if rows.manifest.design.startswith("chain-"):
        from stochastics.apply.chains import chain_groups

        with refusals("the chains of the event job"):
            units = [int(group.event_indices[0]) for group in chain_groups(rows)]
    else:
        units = [int(i) for i in events["event_index"]]
    return Planned(rows, units, index.first_job_number, job)


def run(context: ActionContext) -> None:
    """Write every requested format.

    Parameters
    ----------
    context : ActionContext
        The ``export-event`` context: the ``recipe`` (or ``recipe_slices``) and ``catalog`` inputs, the inputs of
        each format, and the ``event_products`` output.
    """
    a = context.attributes
    precheck(a)
    plan = planned(context)
    _refuse_rainfall_hms_runner(plan.recipe, list(a["export_formats"]))
    if _rainfall_export.requested(a):
        _rainfall_export.run(context, plan)
        return
    if _chain_export.requested(a):
        _chain_export.run(context, plan)
        return
    formats = list(a["export_formats"])
    recipe = plan.recipe
    if plan.rows is not None and a["numbering"] == "exported":
        raise ConfigurationError("numbering 'exported' ranks the routed events of the whole run, which one event job's "
                                 "slice does not hold; use numbering 'event-index' with recipe_slices.",
                                 data_source="recipe_slices")
    if plan.rows is not None:
        realization = [f for f in formats if f in ("event-manifest", "event-manifest-row", "storms-csv",
                                                   *FFRD_FORMATS)]
        if realization:
            raise ConfigurationError(f"Formats {realization} read every row of a realization; export them from the "
                                     "whole recipe input, not from one event job's slice.", data_source="recipe_slices")
    bundle = study_entry = None
    if BUNDLE_INPUT in context.inputs:
        study_entry = _read_bundle(context, recipe)
        bundle, catalog, header = study_entry["bundle"], study_entry["catalog"], study_entry["header"]
        data_valid, blob_path = study_entry["data_valid"], study_entry["blob_path"]
        _check_event_lapse(a, bundle)
        normalization = _bundle_normalization(context, bundle)
    else:
        _check_event_lapse(a, None)
        if _study_record(recipe) is not None:
            raise ConfigurationError("The recipe was composed from a study bundle (sample-events study-recipe): give "
                                     "that bundle as the study_bundle input, whose catalog, normalization and normal "
                                     "grid scale each event's storm.", data_source=BUNDLE_INPUT)
        blob_path = context.input("catalog")
        catalog, header, data_valid = load_catalog(blob_path)
        recorded = recipe.manifest.inputs.get("catalog_fingerprint")
        if recorded is not None and recorded != catalog.content_fingerprint:
            raise InputError(f"The catalog (content fingerprint {catalog.content_fingerprint}) is not the catalog "
                             f"the recipe was decided on ({recorded}).", data_source="catalog")
        normalization = _normalization(context, catalog)
    root = context.output("event_products")
    if plan.rows is None or len(plan.rows) == 1:
        units = [(None if plan.rows is None else plan.rows[0], root)]
    else:
        units = [(row, root / f"row-{row}") for row in plan.rows]
    summaries = []
    for row, directory in units:
        directory.mkdir(parents=True, exist_ok=True)
        study = _Study(context, recipe, catalog, header, data_valid, blob_path, normalization,
                       row=row, first_job_number=plan.first_job_number, bundle=bundle, study_entry=study_entry)
        summaries.append(_export(study, directory, formats))
    if len(units) == 1:
        context.summary.update(summaries[0])
    else:
        context.summary.update({"formats": formats, "rows": plan.rows, "events": summaries,
                                "recipe_fingerprint": recipe.manifest.fingerprint})
    if plan.job is not None:
        context.summary["job"] = {"job": plan.job, "rows": plan.rows, "first_job_number": plan.first_job_number}
    hms = [f for f in formats if f in HMS_FORMATS]
    if hms:
        # The live run had the hms-runner names, storm centres in metres and each storm's temperature in its DSS.
        confirmed = a["storm_naming"] == "hms-runner" and a.get("storm_center_unit") == "metre"
        provisional = [f for f in hms if not (confirmed and f in CONFIRMED_FORMATS)
                       or (f == "dss-precipitation" and not a["dss_include_temperature"]
                           and a["temperature_source"] != "event-lapse")]
        context.summary["qualification"] = QUALIFICATION if provisional else CONFIRMED_QUALIFICATION
        if provisional:
            context.summary["provisional_formats"] = provisional


RAINFALL_DESIGNS = ("rainfall-frequency", "rainfall-single-quantile")
"""The Mode 2 recipe designs, whose events carry no storm and so never take hms-runner's storms-table route."""


def _refuse_rainfall_hms_runner(recipe: Any, formats: list[str]) -> None:
    """Refuse hms-runner's storms-table formats for a Mode 2 recipe (exit 2).

    The storms-table route carries storm-transposition events only, the events the live hms-runner run confirmed,
    so a rainfall-frequency or rainfall-single-quantile recipe is not handed to that route; its precipitation is
    exported with ``hms-gage-dss`` or ``hms-specified-hyetograph``.
    """
    design = recipe.manifest.design
    if design not in RAINFALL_DESIGNS:
        return
    routed = [f for f in formats if f in HMS_RUNNER_FORMATS]
    if routed:
        advice = ("Export the recipe's precipitation with hms-gage-dss or hms-specified-hyetograph."
                  if design == "rainfall-frequency" else
                  "Route its events with the model's own forcing, and give assemble-frequency the responses.")
        raise ConfigurationError(
            f"A {design} recipe is not routed through hms-runner's storms-table route: formats {routed} belong to "
            "that route, which carries storm-transposition events only: the live hms-runner run confirmed it for "
            f"those, not for Mode 2 events. {advice}", data_source="recipe")


def _export(study: _Study, directory: Path, formats: list[str]) -> dict[str, Any]:
    """Write every requested format of one recipe row (or of the catalog) into ``directory``; return the summary."""
    a, recipe = study.attributes, study.recipe
    summary: dict[str, Any] = {}
    written = _event_manifests(study, directory, formats)

    scoped = _event_scoped(a)
    event = study.event() if scoped else None
    skipped = scoped if event is not None and event.status != _ROUTE else []
    for export_format in [f for f in formats if f in ENGINE_EXPORTERS and f not in skipped and f != STAC_FORMAT]:
        target = directory / export_format
        target.mkdir(parents=True, exist_ok=True)
        if export_format == "storms-csv":
            names = _storms_csv(study, target)
        elif export_format == "hms-grid":
            names = _event_grid(study, target, event) if a["grid_scope"] == "event" else _hms_grid(study, target)
        elif export_format == "hms-met":
            names = _hms_met(study, target, event)
        elif export_format == "dss-precipitation":
            names = _dss(study, target, event)
        elif export_format == "hms-bias-grid":
            names = _bias_grid(study, target)
        elif export_format in FFRD_FORMATS:
            names = _ffrd(study, target, export_format)
        else:
            names = _netcdf(study, target, event if "netcdf" in scoped else None)
        written.extend(f"{export_format}/{name}" for name in names)
    if STAC_FORMAT in formats and STAC_FORMAT not in skipped:
        written.append(_stac_item(study, directory, event, list(written)))
    if skipped:
        notice = {"event_index": event.index, "status": event.status, "formats": skipped}
        log.warning("event %d is not routed (status %d): %s not written", event.index, event.status,
                    ", ".join(skipped))
        summary["not_routed"] = notice
        if not written:
            path = directory / f"{a['output_stem']}-event-{event.index}.not-routed.json"
            path.write_text(json.dumps(notice, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
            written.append(path.name)
    summary.update({"formats": formats, "files": written, "recipe_fingerprint": recipe.manifest.fingerprint})
    return summary


SPEC = ActionSpec("export-event", "Write the runner inputs of one event, one realization or the catalog of a recipe.",
                  run, precheck, precheck_document)
