"""``build-domain`` with ``domain_method: slam``: SLAM transposition domains through ``stochastics.domain``.

``stochastics.domain`` is the port of SLAM-SIGSIM and slam-plugin (both MIT licensed; their licence texts ship with
the package in ``stochastics/domain/LICENSES/``). This module routes the plugin's inputs into it; every computation
is a Stochastics call:

1. the watershed GeoJSON is read with ``stochastics.domain.read_watershed``;
2. the AORC record comes through the plugin's existing routes, never a new fetcher: the published chunk cache
   (``aorc_chunk_source: cache-input``, the ``aorc_cache`` input), or the archive (``archive``, the default:
   ``stochastics.archive.fetch.StoreFetcher`` with ``HttpObjectSource`` on the public bucket or ``archive_base_url``,
   or the signed mirror of ``aorc_source: signed-mirror``), into a cache in the work directory, after the budget is
   logged and ``confirm_archive_download`` accepts it;
3. the grid is SLAM's search window (``stochastics.domain.search_window``: the watershed's bounding box widened by
   ``search_buffer_degrees``) over the store's own coordinates, as a ``GeometryGrid``; the chunk keys are the
   engine's ``scan_chunk_keys`` for each year's season;
4. the days are written as a RainyDay archive in the work directory (``export_rainyday_archive``, slam-plugin's
   ``aorc_to_daily_nc``) and read back one at a time (``read_rainyday_day``), optionally coarsened
   (``coarsening_factor``, ``coarsen``);
5. ``build_transposition_domains`` runs SLAM's four stages; the domains are written with ``write_domain_geojson``
   (format ``stochastics.domain.transposition-domain`` 1.0, the run metadata as its ``metadata`` member).

``compatibility`` is ``corrected`` by default (``slam-compatible`` reproduces SLAM's quirks and its fixed bootstrap
seed 42). The corrected bootstrap draws from ``domain_bootstrap_seed``, a run-level attribute: build-domain runs once
per study, so the seed is not a per-event seed.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from stochastics_plugin.actions._aorc_source import aorc_object_source
from stochastics_plugin.actions._archive import _budget_and_fetch
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["METADATA_FORMAT", "precheck", "record_days", "run"]

log = logging.getLogger("stochastics_plugin.slam")

METADATA_FORMAT = "stochastics.plugin.domain-run"
"""The ``format`` member of the run-metadata document (version 1.0)."""

SCAN_ONLY = ("geometry_name", "build_sampling_map")
SLAM_ONLY = ("compatibility", "domain_bootstrap_seed", "domain_mode", "domain_values", "domain_composite",
             "record_first_year", "record_last_year", "season_start", "season_end", "bootstrap_trials",
             "search_buffer_degrees", "coarsen_to_kilometres", "coarsen_reducer", "aorc_chunk_source")


def _mmdd(text: str, name: str) -> tuple[int, int]:
    month, day = int(text[:2]), int(text[2:])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        raise ConfigurationError(f"{name} {text!r} is not a month and day (MMDD).")
    return month, day


def record_days(first_year: int, last_year: int, season_start: str, season_end: str) -> list[Any]:
    """Every calendar day of the record: each year's season, ``season_start`` through ``season_end`` (MMDD)."""
    import numpy as np

    start, end = _mmdd(season_start, "season_start"), _mmdd(season_end, "season_end")
    if end < start:
        raise ConfigurationError("season_end precedes season_start; a SLAM season lies within one calendar year.")
    days = []
    for year in range(first_year, last_year + 1):
        day = np.datetime64(f"{year:04d}-01-01")
        while day < np.datetime64(f"{year + 1:04d}-01-01"):
            month, number = int(str(day)[5:7]), int(str(day)[8:10])
            if start <= (month, number) <= end:
                days.append(day)
            day = day + np.timedelta64(1, "D")
    if not days:
        raise ConfigurationError("The record holds no day of the season.")
    return days


def precheck(attributes: dict[str, Any]) -> None:
    """The SLAM method's attribute rules (exit 2), before any input is fetched."""
    from stochastics_plugin.actions._aorc_source import precheck_source

    precheck_source(attributes)
    compatible = attributes["compatibility"] == "slam-compatible"
    if compatible and "domain_bootstrap_seed" in attributes:
        raise ConfigurationError("compatibility 'slam-compatible' draws SLAM's bootstrap from its fixed seed 42; "
                                 "domain_bootstrap_seed must not be given.")
    if not compatible and "domain_bootstrap_seed" not in attributes:
        raise ConfigurationError("compatibility 'corrected' needs domain_bootstrap_seed (the run-level seed of the "
                                 "TranspositionDomain:Bootstrap stream).")
    if attributes["domain_mode"] != "none" and not attributes.get("domain_values"):
        raise ConfigurationError(f"domain_mode {attributes['domain_mode']} needs domain_values (SIM size multipliers "
                                 "or SIG significance levels).")
    if attributes["domain_mode"] == "none" and attributes.get("domain_values"):
        raise ConfigurationError("domain_mode 'none' draws no domain; give no domain_values.")
    if int(attributes["record_last_year"]) < int(attributes["record_first_year"]):
        raise ConfigurationError("record_last_year precedes record_first_year.")
    record_days(int(attributes["record_first_year"]), int(attributes["record_last_year"]),
                attributes["season_start"], attributes["season_end"])


def _grid(cache: Any, year: int, bounds: tuple[float, ...], buffer_degrees: float) -> Any:
    """SLAM's search window over a store's coordinates, as the ``GeometryGrid`` the archive readers take."""
    from stochastics.archive.scan_geometry import GeometryGrid
    from stochastics.archive.stamps import read_store_coordinates
    from stochastics.domain import search_window

    with reading_input("aorc_cache"):
        coordinates = read_store_coordinates(cache, year)
    latitude, longitude = coordinates.latitude, coordinates.longitude
    with refusals("the search window"):
        window = search_window(latitude, longitude, bounds, buffer_degrees)
    if window is None:
        raise ConfigurationError("The watershed's bounding box, widened by search_buffer_degrees, misses the AORC "
                                 "grid.", data_source="watershed")
    rows, columns = window
    lat, lon = latitude[rows], longitude[columns]
    if lat.size < 2 or lon.size < 2:
        raise ConfigurationError("The search window holds fewer than two rows or columns.", data_source="watershed")
    # The resolutions of the window's own coordinates, as rioxarray (and SLAM's xarray) compute them.
    with refusals("the search window grid"):
        return GeometryGrid(rows.start, columns.start, int(lat.size), int(lon.size), float(lat[0]), float(lon[0]),
                            float((lon[-1] - lon[0]) / (lon.size - 1)), float((lat[-1] - lat[0]) / (lat.size - 1)))


def _season_ranges(days: list[Any]) -> list[tuple[Any, Any]]:
    """Each year's first and last day."""
    years: dict[int, list[Any]] = {}
    for day in days:
        years.setdefault(int(str(day)[:4]), []).append(day)
    return [(min(group), max(group)) for _, group in sorted(years.items())]


def _require_record(cache: Any, years: list[int], present: list[int], days: list[Any], where: str) -> None:
    """Refuse (exit 3), before any precipitation chunk is fetched, a record the AORC stores do not cover.

    A record year without a store, and a day of which no store's time axis holds a stamp (the 1979 store starts
    on 1979-02-01), would otherwise fail after the other years were fetched and exported. The stores' time axes
    are read from their cached metadata; the stamps of a day are 00:00 to 23:00, as the RainyDay export reads them.
    """
    import numpy as np
    from stochastics.archive.stamps import read_store_coordinates

    absent = [year for year in years if year not in present]
    if absent:
        raise InputError(f"The SLAM record years {', '.join(map(str, absent))} have no AORC store {where}; set "
                         "record_first_year and record_last_year within the stores.", data_source="aorc_cache")
    if not days:
        return
    with reading_input("aorc_cache"):
        held = np.concatenate([read_store_coordinates(cache, year).time for year in present])
    hours = np.arange(24) * np.timedelta64(3600, "s")
    stamps = np.asarray(days, dtype="datetime64[D]").astype("datetime64[s]")[:, None] + hours[None, :]
    unheld = [str(day) for day, row in zip(days, np.isin(stamps, held).any(axis=1), strict=True) if not row]
    if unheld:
        shown = ", ".join(unheld[:3]) + (f" and {len(unheld) - 3} more" if len(unheld) > 3 else "")
        raise InputError(f"No AORC store {where} holds a stamp of the record days {shown}; move season_start, "
                         "season_end or record_first_year inside the stores' time axes.", data_source="aorc_cache")


def _cache(context: ActionContext, years: list[int], bounds: tuple[float, ...], days: list[Any]) -> tuple[Any, Any]:
    """The chunk cache holding the record over the search window, and the window's grid."""
    import numpy as np
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.fetch import HttpObjectSource, StoreFetcher
    from stochastics.archive.scan import scan_chunk_keys

    a = context.attributes
    buffer = float(a["search_buffer_degrees"])
    if a["aorc_chunk_source"] == "cache-input":
        path = context.optional_input("aorc_cache")
        if path is None:
            raise InputError("aorc_chunk_source 'cache-input' needs the aorc_cache input.", data_source="aorc_cache")
        cache = ChunkCache(path)
        with reading_input("aorc_cache"):
            snapshot = cache.read_snapshot()
        present = sorted(year for year in years if snapshot.get(year) is not None)
        _require_record(cache, years, present, days, "in the aorc_cache input")
        return cache, _grid(cache, present[0], bounds, buffer)
    cache = ChunkCache(context.work_directory / "aorc-cache")
    source = aorc_object_source(a, context.environment)
    if source is None:
        source = HttpObjectSource(a["archive_base_url"]) if "archive_base_url" in a else HttpObjectSource()
    else:
        context.summary["aorc_source"] = {"route": "signed-mirror", "mirror": source.source_identity}
    fetcher = StoreFetcher(cache, source, max_workers=context.workers.workers)
    snapshot = fetcher.probe_stores(years)
    present = sorted(year for year, entry in snapshot.items() if entry is not None)
    if not present:
        raise InputError(f"No AORC store of the record years {years[0]} to {years[-1]} exists at the source.",
                         data_source="aorc_cache")
    _require_record(cache, years, present, [], "at the source")
    for year in present:
        fetcher.ensure_metadata(year)
    _require_record(cache, years, present, days, "at the source")
    grid = _grid(cache, present[0], bounds, buffer)
    keys: dict[int, list[str]] = {}
    hour = np.timedelta64(1, "h")
    for first, last in _season_ranges(days):
        # The 24-hour window that starts at 23:00 of the day before holds a day's stamps 00 through 23.
        planned = scan_chunk_keys(cache, grid.window, first.astype("datetime64[s]") - hour,
                                  last.astype("datetime64[s]") - hour, 24)
        for year, names in planned.items():
            keys.setdefault(year, [])
            keys[year] = sorted(set(keys[year]) | set(names))
    result = _budget_and_fetch(fetcher, keys, "precipitation", bool(a["confirm_archive_download"]))
    context.summary["precipitation_chunks"] = {
        "objects_required": sum(len(names) for names in keys.values()), "objects_fetched": result.fetched,
        "objects_absent": result.absent, "objects_already_cached": result.skipped, "stores": present}
    return cache, grid


def _reader(directory: Path, factor: int, reducer: str) -> Any:
    """``read_day`` of the pipeline: one RainyDay day, coarsened by ``factor`` when it is above 1."""
    import numpy as np
    from stochastics.domain import coarsen
    from stochastics.exports.rainyday import day_file_name, read_rainyday_day

    def read_day(day: Any) -> Any:
        rainfall = read_rainyday_day(directory / day_file_name("AORC", day))
        if factor == 1:
            return rainfall
        values = np.array(rainfall.rainrate, copy=True)
        values[values == values.dtype.type(getattr(rainfall, "fill_value", -9999.0))] = np.nan
        coarse, latitude, longitude = coarsen(values, rainfall.latitude, rainfall.longitude, factor, reducer)
        return SimpleNamespace(rainrate=coarse, latitude=latitude, longitude=longitude, fill_value=np.nan)

    return read_day


def run(context: ActionContext) -> None:
    """Draw the transposition domains of the watershed and write them with the run metadata."""
    from stochastics.domain import (
        TRANSPOSITION_DOMAIN_FORMAT,
        TRANSPOSITION_DOMAIN_VERSION,
        build_transposition_domains,
        coarsening_factor,
        read_watershed,
        write_domain_geojson,
    )
    from stochastics.exports.rainyday import export_rainyday_archive

    a = context.attributes
    if not context.has_output("domain", "transposition_domains"):
        raise ConfigurationError("domain_method 'slam' writes the domain output's transposition_domains path.",
                                 data_source="domain")
    with reading_input("watershed"):
        watershed = read_watershed(context.input("watershed"))
    days = record_days(int(a["record_first_year"]), int(a["record_last_year"]), a["season_start"], a["season_end"])
    years = sorted({int(str(day)[:4]) for day in days})
    cache, grid = _cache(context, years, tuple(watershed.bounds), days)
    archive = context.work_directory / "rainyday"
    with reading_input("aorc_cache"):
        written = export_rainyday_archive(cache, grid, days, archive)
    unseen = sum(len(day.unseen_stamps) for day in written)
    if unseen:
        log.warning("slam: %d stamps no AORC store holds were written as missing", unseen)
    with refusals("the coarsening factor"):
        import numpy as np

        latitude = grid.lat_first + np.arange(grid.rows) * grid.resolution_y
        factor = coarsening_factor(latitude, a.get("coarsen_to_kilometres"))
    options: dict[str, Any] = {"duration_hours": int(a["storm_duration_hours"]), "mode": a["domain_mode"],
                               "values": [float(v) for v in a.get("domain_values", [])],
                               "composite": a["domain_composite"], "season_start": a["season_start"],
                               "season_end": a["season_end"], "trials": int(a["bootstrap_trials"]),
                               "compatibility": a["compatibility"]}
    if "domain_bootstrap_seed" in a:
        options["seed"] = int(a["domain_bootstrap_seed"])
    with refusals("the SLAM transposition-domain run"):
        result = build_transposition_domains(days, _reader(archive, factor, a["coarsen_reducer"]), watershed,
                                             **options)
    domains = list(result.similarity) if a["domain_mode"] == "SIM" else (
        list(result.significance.domains) if result.significance is not None else [])
    metadata = dict(result.metadata)
    target = context.output("domain", "transposition_domains")
    with refusals("writing the transposition domains"):
        write_domain_geojson(target, domains, metadata=metadata)
    document = {
        "format": METADATA_FORMAT, "format_version": "1.0",
        "domain_format": TRANSPOSITION_DOMAIN_FORMAT, "domain_format_version": TRANSPOSITION_DOMAIN_VERSION,
        "run": metadata, "domains": len(domains),
        "record": {"first_year": int(a["record_first_year"]), "last_year": int(a["record_last_year"]),
                   "season_start": a["season_start"], "season_end": a["season_end"], "days": len(days),
                   "unseen_stamps": unseen, "aorc_chunk_source": a["aorc_chunk_source"]},
        "grid": {"lat_index0": grid.lat_index0, "lon_index0": grid.lon_index0, "rows": grid.rows,
                 "columns": grid.columns, "lat_first": grid.lat_first, "lon_first": grid.lon_first,
                 "resolution_x": grid.resolution_x, "resolution_y": grid.resolution_y,
                 "search_buffer_degrees": float(a["search_buffer_degrees"]), "coarsening_factor": factor},
        "watershed_area_square_kilometres": float(result.watershed_area_square_kilometres),
        "filled_days": {key: int(value) for key, value in result.filled_days.items()},
    }
    if context.has_output("domain", "run_metadata"):
        context.output("domain", "run_metadata").write_text(json.dumps(document, indent=2, sort_keys=True) + "\n",
                                                            encoding="utf-8", newline="\n")
    context.summary.update({"domain_method": "slam", "domains": len(domains), "compatibility": a["compatibility"],
                            "bootstrap": metadata.get("bootstrap"), "days": len(days), "coarsening_factor": factor,
                            "dropped_years": metadata.get("dropped_years")})
