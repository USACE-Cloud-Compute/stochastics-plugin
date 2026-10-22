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
- ``dss-precipitation`` (an event): ``stochastics.exports.dss.grids_from_extracted_storm``, ``export_storm`` and
  ``write_gage_series``;
- ``netcdf`` (the days of an event's storm, or a day range):
  ``stochastics.exports.rainyday.export_rainyday_archive``.

Names and coordinates are shared, so the files of one event agree with each other: a storm's DSS file is
``hms_grid.storm_file_name(storm_date, duration_hours, source_rank)`` (storm-cloud's
``<YYYYMMDD>_<D>hr_st1_r<rank>.dss``), its grid in the ``.grid`` and the ``Precip Grid Name`` of the ``.met`` are
that name without ``.dss``, and the ``.met`` storm centre is the event's ``storms.csv`` row. A storm's own centre
(the ``.grid`` storm centre) is the centre of its source placement's cell (``Grid.cell_center``); centres are
projected from the catalog grid's CRS onto ``hms_grid.STORM_CENTER_UNITS`` (US survey feet by default) with the
transformation ``storms_rows_from_recipe`` uses.

The SHG grids of a storm are built with ``grids_from_extracted_storm`` from an ``ExtractedStorm`` in millimetres:
re-extracted from the AORC chunks through the domain's sampling map (``dss_grid_source`` ``aorc-cache``, the
default, which also serves the inch catalogs ``stochastics archive catalog`` writes), or wrapped around the catalog
block when the catalog itself holds millimetres on the 4-km SHG grid (``catalog``). The AORC chunks come from the
archive (``stochastics archive fetch`` into the work directory, as ``build-catalog`` does) or from a declared
``aorc_cache`` directory input.

The plugin's own arithmetic is limited to unit conversions and lookups: .NET ticks of the recipe's
``event_start`` to a datetime, a window's hours to its stamps and calendar days, and the SHG cell indices of a
catalog grid (``origin / 4000``). An engine module or function that this Stochastics build lacks is the
documented stub of its HYDRO issue (exit code 2), checked for every requested format before anything is fetched.
The per-event HEC formats of an event the recipe does not route (status other than 0) are not written; the summary
records them, and a notice file stands in when nothing else was written.
"""

from __future__ import annotations

import csv
import importlib
import io
import json
import logging
import math
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from typing import Any

from stochastics_plugin.actions._archive import copy_tree, run_archive
from stochastics_plugin.actions._engine import load_catalog, storm_dates
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["ENGINE_EXPORTERS", "EVENT_FORMATS", "SPEC", "engine_module", "precheck", "run"]

log = logging.getLogger("stochastics_plugin.export_event")

ENGINE_EXPORTERS: dict[str, tuple[str, tuple[str, ...], str]] = {
    "storms-csv": ("stochastics.exports.storms_csv", ("storms_rows_from_recipe", "crs_sidecar", "write_storms_csv"),
                   "HYDRO-2362"),
    "hms-grid": ("stochastics.exports.hms_grid", ("GridRecord", "storm_file_name", "write_grid_file",
                                                  "STORM_CENTER_UNITS"), "HYDRO-2362"),
    "hms-met": ("stochastics.exports.hms_met", ("rewrite_met", "rewrite_control", "read_control_start",
                                                "time_shift_minutes"), "HYDRO-2363"),
    "dss-precipitation": ("stochastics.exports.dss", ("grids_from_extracted_storm", "export_storm",
                                                      "write_gage_series", "grid_pathname"), "HYDRO-2361"),
    "netcdf": ("stochastics.exports.rainyday", ("export_rainyday_archive",), "HYDRO-2364"),
}
"""Export format to (Stochastics module, the public names the plugin calls, HYDRO issue)."""

EVENT_FORMATS = ("event-manifest-row", "hms-met", "dss-precipitation")
"""Formats that export one event and need ``event_index`` (``netcdf`` too, unless a day range is given)."""

_ROUTE = 0
_TICKS_EPOCH = datetime(1, 1, 1)
_HOUR = timedelta(hours=1)
_STORMS_TABLE = "storms.csv"


def engine_module(export_format: str) -> ModuleType:
    """Return the Stochastics module that writes a format, or raise its stub.

    Raises
    ------
    UnsupportedRequestError
        When the module, or one of the public names the plugin calls, is absent, naming the HYDRO issue.
    """
    module_name, names, issue = ENGINE_EXPORTERS[export_format]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name not in (module_name, "stochastics.exports"):
            raise
        raise UnsupportedRequestError(f"export-event format {export_format!r} is written by {module_name}, which "
                                      "this Stochastics build does not provide.", issue=issue,
                                      missing=module_name) from None
    absent = [name for name in names if not hasattr(module, name)]
    if absent:
        raise UnsupportedRequestError(f"export-event format {export_format!r}: {module_name} has no "
                                      f"{', '.join(absent)}.", issue=issue,
                                      missing=", ".join(f"{module_name}.{name}" for name in absent))
    return module


def _event_scoped(attributes: dict[str, Any]) -> list[str]:
    """The requested HEC formats that read the event's storm."""
    formats = list(attributes["export_formats"])
    scoped = [f for f in ("hms-met", "dss-precipitation") if f in formats]
    if "netcdf" in formats and "rainyday_first_day" not in attributes:
        scoped.append("netcdf")
    return scoped


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a missing engine module, a stub request and a per-event format without ``event_index``."""
    formats = list(attributes["export_formats"])
    for export_format in formats:
        if export_format in ENGINE_EXPORTERS:
            engine_module(export_format)
    if "netcdf" in formats and ("rainyday_first_day" in attributes) != ("rainyday_last_day" in attributes):
        raise ConfigurationError("Set both rainyday_first_day and rainyday_last_day, or neither (the days of the "
                                 "event's storm window).")
    per_event = [f for f in formats if f == "event-manifest-row"] + _event_scoped(attributes)
    if per_event and "event_index" not in attributes:
        raise ConfigurationError(f"Formats {per_event} export one event; set event_index.")
    if "dss-precipitation" in formats and attributes["dss_include_temperature"]:
        raise UnsupportedRequestError("dss-precipitation with dss_include_temperature writes the event's gridded "
                                      "AORC temperature.", issue="HYDRO-2361",
                                      missing="a gridded AORC temperature extractor (branch o3/temperature-grids)")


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


def _ticks_datetime(ticks: int) -> datetime:
    """Convert naive .NET ticks (100 ns since 0001-01-01) to a datetime (a unit conversion)."""
    return _TICKS_EPOCH + timedelta(microseconds=int(ticks) // 10)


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
    return _Event(event_index, int(columns["realization_id"][row]), int(columns["status"][row]),
                  columns["draw_id"][row] if "draw_id" in columns else None, storm,
                  _ticks_datetime(start) if start > 0 else None)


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
    _names: list[str] | None = None
    _artifacts: dict[str, Path] = field(default_factory=dict)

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

    def event(self) -> _Event:
        """The recipe row of ``event_index``."""
        return _event(self.recipe, int(self.attributes["event_index"]))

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

    def storms_rows(self, realization: int | None, basin_path: str) -> tuple[Any, ...]:
        """The ``storms.csv`` rows of a realization (every realization with None)."""
        storms_csv = engine_module("storms-csv")
        a = self.attributes
        options: dict[str, Any] = {}
        if a["storm_center_rule"] == "grid-center-minus-offset":
            grid = self.catalog.grid
            options = {"storm_centers": self.storm_centers(),
                       "source_placements": [grid.flat_index(storm.source_row, storm.source_column)
                                             for storm in self.catalog.storms]}
        with refusals("the storms.csv rows"):
            return storms_csv.storms_rows_from_recipe(
                self.recipe, grid=self.catalog.grid, storm_paths=self.storm_file_names(), basin_path=basin_path,
                realization=realization, storm_center_unit=a["storm_center_unit"],
                storm_center_rule=a["storm_center_rule"], event_number_offset=int(a["event_number_offset"]),
                **options)

    def domain_artifact(self, path_key: str, suffix: str) -> Path:
        """Copy a ``domain`` input directory to ``domain<suffix>`` (the engine readers check the name)."""
        if path_key not in self._artifacts:
            target = self.context.work_directory / f"domain{suffix}"
            copy_tree(_required_input(self.context, "domain", path_key), target)
            self._artifacts[path_key] = target
        return self._artifacts[path_key]

    def chunk_cache(self, windows: list[tuple[datetime, int]]) -> Path:
        """Return a cache holding the AORC chunks of the windows (start, hours): fetched, or the declared input."""
        context, a = self.context, self.attributes
        if a["aorc_chunk_source"] == "cache-input":
            return _required_input(context, "aorc_cache")
        root = context.work_directory / "aorc-cache"
        for start, hours in windows:
            text = start.strftime("%Y-%m-%dT%H")
            fetch = ["fetch", "--geometry", str(self.domain_artifact("geometry", ".geometry")), "--first-start", text,
                     "--last-start", text, "--duration", str(hours), "--cache-dir", str(root),
                     "--workers", str(context.workers.workers)]
            if "archive_base_url" in a:
                fetch += ["--base-url", a["archive_base_url"]]
            fetch.append("--yes" if a["confirm_archive_download"] else "--budget-only")
            run_archive(fetch)
            if not a["confirm_archive_download"]:
                raise ConfigurationError("export-event needs the AORC chunks of the event: set "
                                         "confirm_archive_download to true to accept the budget logged above, or "
                                         "declare an aorc_cache input with aorc_chunk_source cache-input.")
        return root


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
    rows = study.storms_rows(realization, a["basin_path_template"])
    with refusals("the storms.csv files"):
        sidecar = storms_csv.crs_sidecar(source_crs=study.catalog.grid.crs, storm_center_unit=a["storm_center_unit"],
                                         storm_center_rule=a["storm_center_rule"],
                                         include_weight_columns=a["include_weight_columns"],
                                         event_number_offset=int(a["event_number_offset"]), recipe=study.recipe)
        paths = storms_csv.write_storms_csv(target / _STORMS_TABLE, rows, sidecar=sidecar,
                                            include_weight_columns=a["include_weight_columns"],
                                            write_weights_table=a["write_weights_table"])
    study.context.summary["storms_csv_rows"] = len(rows)
    return [path.name for path in paths if path is not None]


def _modified_time(context: ActionContext) -> datetime:
    """The ``.grid`` modified time: ``grid_modified_time`` (converted to UTC), else the job's start time."""
    text = context.attributes.get("grid_modified_time")
    if text is None:
        if context.started_at is None:
            raise ConfigurationError("Set grid_modified_time: the run has no recorded start time.")
        log.info("hms-grid: no grid_modified_time given; the .grid carries the job's start time %s (UTC)",
                 context.started_at.isoformat())
        return context.started_at
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise ConfigurationError(f"grid_modified_time {text!r} is not an ISO 8601 date and time.") from None
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.replace(microsecond=0)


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
            pathname = dss.grid_pathname("precipitation", storm.storm_date + _HOUR, a["dss_area_name"],
                                         version=a["dss_version"])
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
    a, context = study.attributes, study.context
    storm_index = study.storm_of(event)
    storm = study.catalog.storms[storm_index]
    number = event.index + int(a["event_number_offset"])
    rows = [row for row in study.storms_rows(event.realization, "-") if row.event_number == number]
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
        control = hms_met.rewrite_control(control_text, start=start, end=start + timedelta(hours=hours))
        shift = hms_met.time_shift_minutes(start, storm.storm_date,
                                           additional_minutes=int(a["time_shift_additional_minutes"]))
    grid_name = study.storm_file_names()[storm_index].removesuffix(".dss")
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


def _extracted_from_catalog(study: _Study, storm_index: int) -> Any:
    """Wrap a millimetre catalog block on the 4-km SHG grid as an ``ExtractedStorm``."""
    import numpy as np
    from stochastics.archive.mirror.extract import SHG_CELL_SIZE, ExtractedStorm

    grid = study.catalog.grid
    storm = study.catalog.storms[storm_index]
    indices = (grid.origin_x / SHG_CELL_SIZE, grid.origin_y / SHG_CELL_SIZE)
    if grid.cell_width != SHG_CELL_SIZE or grid.cell_height != SHG_CELL_SIZE or any(v != int(v) for v in indices):
        raise ConfigurationError(f"dss_grid_source 'catalog' needs a catalog on the 4-km SHG grid (cells of "
                                 f"{SHG_CELL_SIZE:g} m from a whole SHG cell); this catalog's grid has cells of "
                                 f"{grid.cell_width:g} by {grid.cell_height:g} from ({grid.origin_x!r}, "
                                 f"{grid.origin_y!r}). Use dss_grid_source 'aorc-cache'.", data_source="catalog")
    steps, rows, columns = storm.shape
    observed = np.asarray(study.data_valid[storm.footprint_row:storm.footprint_row + rows,
                                           storm.footprint_column:storm.footprint_column + columns], dtype=bool)
    with refusals("the catalog storm block"):
        return ExtractedStorm(start=np.datetime64(storm.storm_date, "s"), depths=storm.block,
                              lower_left_x=int(indices[0]) + storm.footprint_column,
                              lower_left_y=int(indices[1]) + storm.footprint_row, observed=observed,
                              fill_cells=steps * int(np.count_nonzero(~observed)), depth_unit="mm")


def _extracted_from_cache(study: _Study, storm_index: int) -> Any:
    """Re-extract a storm in millimetres from the AORC chunks through the domain's sampling map."""
    import numpy as np
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.mirror.extract import SHG_CELL_SIZE, StormExtractor, read_sampling_map
    from stochastics.catalog.blob import read_blob_header

    storm = study.catalog.storms[storm_index]
    with reading_input("domain"):
        sampling_map = read_sampling_map(study.domain_artifact("sampling_map", ".shg4k"))
    with reading_input("catalog"):
        recorded = read_blob_header(study.blob_path).provenance.get("geometry_fingerprint")
    if recorded is not None and recorded != sampling_map.geometry_fingerprint:
        raise InputError(f"The sampling map was built for scan geometry {sampling_map.geometry_fingerprint}, but the "
                         f"catalog was extracted over scan geometry {recorded}.", data_source="domain")
    root = study.chunk_cache([(storm.storm_date, study.duration_hours)])
    with refusals("the storm extraction"):
        with StormExtractor(ChunkCache(root), sampling_map, duration_hours=study.duration_hours, depth_unit="mm",
                            workers=study.context.workers.workers) as extractor:
            extracted = extractor.extract(np.datetime64(storm.storm_date, "s"))
    grid = study.catalog.grid
    footprint = extracted.footprint(round(grid.origin_x / SHG_CELL_SIZE), round(grid.origin_y / SHG_CELL_SIZE))
    if footprint != (storm.footprint_row, storm.footprint_column) or extracted.steps != storm.steps:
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
    if a["dss_grid_source"] == "catalog":
        extracted = _extracted_from_catalog(study, storm_index)
    else:
        extracted = _extracted_from_cache(study, storm_index)
    numbers = {"rank": int(rank), "duration_hours": study.duration_hours} if layout == "storm-cloud" else {}
    with refusals("the SHG grids of the storm"):
        grids = dss.grids_from_extracted_storm(extracted)
        path = dss.export_storm(target, area_name=a["dss_area_name"], precipitation=grids, layout=layout,
                                version=a["dss_version"], **numbers)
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
                              "grid_source": a["dss_grid_source"]}
    return written


def _days(first: datetime, last: datetime) -> list[datetime]:
    """Every calendar day from ``first`` to ``last``, inclusive."""
    days, day = [], first
    while day <= last:
        days.append(day)
        day += timedelta(days=1)
    return days


def _midnight(value: datetime) -> datetime:
    return value.replace(hour=0, minute=0, second=0, microsecond=0)


def _netcdf(study: _Study, target: Path, event: _Event | None) -> list[str]:
    """Write the RainyDay archive of the event storm's days (or of the given day range)."""
    rainyday = engine_module("netcdf")
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.scan_geometry import read_geometry

    a = study.attributes
    if event is None:
        try:
            first = _midnight(datetime.fromisoformat(a["rainyday_first_day"]))
            last = _midnight(datetime.fromisoformat(a["rainyday_last_day"]))
        except ValueError as error:
            raise ConfigurationError(f"rainyday_first_day and rainyday_last_day must be dates: {error}") from None
        if last < first:
            raise ConfigurationError("rainyday_last_day precedes rainyday_first_day.")
        days = _days(first, last)
    else:
        storm = study.catalog.storms[study.storm_of(event)]
        # The storm's stamps run from one hour after its start to the end of its last step.
        last_stamp = storm.storm_date + timedelta(hours=storm.steps * float(storm.step_hours))
        days = _days(_midnight(storm.storm_date + _HOUR), _midnight(last_stamp))
    # The 24-hour window that starts at 23:00 of the day before holds a day's stamps 00 through 23.
    root = study.chunk_cache([(day - _HOUR, 24) for day in days])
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


def run(context: ActionContext) -> None:
    """Write every requested format."""
    a = context.attributes
    precheck(a)
    formats = list(a["export_formats"])
    from stochastics.recipe.parquet import read_recipe

    with reading_input("recipe"):
        recipe = read_recipe(context.input("recipe"))
    catalog, header, data_valid = load_catalog(context.input("catalog"))
    recorded = recipe.manifest.inputs.get("catalog_fingerprint")
    if recorded is not None and recorded != catalog.content_fingerprint:
        raise InputError(f"The catalog (content fingerprint {catalog.content_fingerprint}) is not the catalog the "
                         f"recipe was decided on ({recorded}).", data_source="catalog")
    study = _Study(context, recipe, catalog, header, data_valid, context.input("catalog"))
    directory = context.output("event_products")
    written = _event_manifests(study, directory, formats)

    scoped = _event_scoped(a)
    event = study.event() if scoped else None
    skipped = scoped if event is not None and event.status != _ROUTE else []
    for export_format in [f for f in formats if f in ENGINE_EXPORTERS and f not in skipped]:
        target = directory / export_format
        target.mkdir(parents=True, exist_ok=True)
        if export_format == "storms-csv":
            names = _storms_csv(study, target)
        elif export_format == "hms-grid":
            names = _hms_grid(study, target)
        elif export_format == "hms-met":
            names = _hms_met(study, target, event)
        elif export_format == "dss-precipitation":
            names = _dss(study, target, event)
        else:
            names = _netcdf(study, target, event if "netcdf" in scoped else None)
        written.extend(f"{export_format}/{name}" for name in names)
    if skipped:
        notice = {"event_index": event.index, "status": event.status, "formats": skipped}
        log.warning("event %d is not routed (status %d): %s not written", event.index, event.status,
                    ", ".join(skipped))
        context.summary["not_routed"] = notice
        if not written:
            path = directory / f"{a['output_stem']}-event-{event.index}.not-routed.json"
            path.write_text(json.dumps(notice, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
            written.append(path.name)
    context.summary.update({"formats": formats, "files": written, "recipe_fingerprint": recipe.manifest.fingerprint})


SPEC = ActionSpec("export-event", "Write the runner inputs of one event, one realization or the catalog of a recipe.",
                  "HYDRO-4005", run, precheck)
