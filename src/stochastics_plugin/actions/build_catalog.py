"""``build-catalog``: build a storm catalog blob (contract ``pyhydrologics.forcing.catalog-blob``).

``catalog_source`` ``aorc-archive`` runs the archive data plane over the build-domain artifacts:
``stochastics archive fetch`` (the AORC chunks the windows read, into a cache in the work directory), ``stats``
(the stormhub storm statistics of every candidate window), ``rank`` (the stormhub ranking) and ``catalog`` (the
blob of the ``storm_count`` top-ranked storms, extracted through the sampling map). The statistics, ranking and
flag tables are the optional ``reports`` output.

Forced storm dates (``forced_dates``, ``forced_mode``, ``forced_arrival_rate``) are passed to ``stochastics archive
catalog`` (``--forced-dates`` and its options): in ``enter`` mode every forced storm enters and the ranking fills
the rest, in ``replace-candidates`` mode only the windows the dates admit are ranked (storm-cloud's
``specific_dates``). The command writes the forced-storms record (contract ``stochastics.forcing.forced-storms``
1.0, ``<name>.catalog-forced.json``) beside the blob; it is the ``forced_storms`` output.

The chunk cache the run filled is published once as the optional ``aorc_cache`` output, so ``export-event`` reads
the storms' chunks from it instead of downloading them per event. With ``include_temperature_chunks`` the AORC 2-m
temperature chunks of the catalog storms' windows are fetched into it first (``fetch_temperature_chunks``), for the
DSS temperature grids.

``aorc_source`` ``signed-mirror`` reads the chunks from a credentialed mirror (``stochastics.archive.s3``; credentials
from the ``AORC`` credentials profile or the job role, ``_aorc_source``) instead of the public bucket; the cache, and
so the catalog and the run key, are the same as on the anonymous route.

The optional ``stac`` output is the catalog's STAC tree as a stormhub build publishes it
(``stochastics.exports.stac.write_storm_catalog``; ``_stac.write_catalog_stac``): the domains from the
``watershed`` and ``transposition_domain`` GeoJSON inputs and the scan geometry, one item per catalog storm from the
blob and ``storm-stats.csv``, ``ranked-storms.csv``, and the blob itself as a checksummed collection asset.

``stormhub-tree`` reads a stormhub event tree (a zip archive of its numbered rank directories, each with a STAC
item and a DSS file) with ``stochastics.catalog.readers.read_stormhub_catalog`` and writes it with
``stochastics.catalog.blob.write_catalog_blob``, recording the source ranks and the data-validity grid.
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path, PurePosixPath
from typing import Any

from stochastics_plugin.actions._aorc_source import aorc_object_source, precheck_source
from stochastics_plugin.actions._archive import (
    copy_tree,
    fetch_scan_chunks,
    fetch_temperature_chunks,
    publish_chunk_cache,
    run_archive,
)
from stochastics_plugin.actions._stac import write_catalog_stac
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["SPEC", "precheck", "run"]

_AORC_ONLY = ("forced_dates", "forced_arrival_rate")


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse the archive-only options with a stormhub event tree, and a rate rule the forced mode ignores.

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a request the action refuses (exit 2); a stub is an ``UnsupportedRequestError``.
    """
    precheck_source(attributes)
    if attributes["catalog_source"] != "aorc-archive":
        if attributes["aorc_source"] != "noaa-anonymous":
            raise ConfigurationError("aorc_source applies to catalog_source 'aorc-archive' only.")
        given = [name for name in _AORC_ONLY if name in attributes]
        if attributes["include_temperature_chunks"]:
            given.append("include_temperature_chunks")
        if given:
            raise ConfigurationError(f"{', '.join(given)} apply to catalog_source 'aorc-archive' only.")
    if "forced_arrival_rate" in attributes:
        if "forced_dates" not in attributes:
            raise ConfigurationError("forced_arrival_rate applies only with forced_dates.")
        if attributes["forced_mode"] != "enter":
            raise ConfigurationError("forced_arrival_rate applies to forced_mode 'enter'; 'replace-candidates' keeps "
                                     "the record-count rate.")


def _forced_arguments(attributes: dict[str, Any]) -> list[str]:
    """The ``stochastics archive catalog`` options of the forced storm dates (none without ``forced_dates``)."""
    if "forced_dates" not in attributes:
        return []
    arguments = ["--forced-dates", json.dumps(list(attributes["forced_dates"])), "--forced-mode",
                 attributes["forced_mode"], "--rank-threshold", repr(float(attributes["ranking_minimum_mean_inches"])),
                 "--rank-buffer", str(attributes["ranking_buffer_hours"])]
    if "forced_arrival_rate" in attributes:
        arguments += ["--forced-arrival-rate", attributes["forced_arrival_rate"]]
    return arguments


def _aorc(context: ActionContext) -> Path:
    """Run fetch, stats, rank and catalog; return the written blob."""
    a = context.attributes
    if "domain" not in context.inputs:
        raise ConfigurationError("catalog_source 'aorc-archive' needs the domain input (geometry and sampling_map).",
                                 data_source="domain")
    work = context.work_directory
    geometry = work / "domain.geometry"
    sampling_map = work / "domain.shg4k"
    copy_tree(context.input("domain", "geometry"), geometry)
    copy_tree(context.input("domain", "sampling_map"), sampling_map)
    reports = context.output("catalog", "reports") if context.has_output("catalog", "reports") else work / "reports"
    reports.mkdir(parents=True, exist_ok=True)
    cache = str(work / "aorc-cache")
    workers = str(context.workers.workers)
    duration = str(a["storm_duration_hours"])
    window = ["--geometry", str(geometry), "--first-start", a["first_window_start"],
              "--last-start", a["last_window_start"], "--duration", duration]
    source = aorc_object_source(a, context.environment)
    if source is None:
        fetch = ["fetch", *window, "--cache-dir", cache, "--workers", workers]
        if "archive_base_url" in a:
            fetch += ["--base-url", a["archive_base_url"]]
        fetch.append("--yes" if a["confirm_archive_download"] else "--budget-only")
        run_archive(fetch)
    else:
        context.summary["aorc_source"] = {"route": "signed-mirror", "mirror": source.source_identity}
        context.summary["precipitation_chunks"] = fetch_scan_chunks(
            Path(cache), geometry, a["first_window_start"], a["last_window_start"], int(duration),
            source=source, workers=context.workers.workers, confirm=bool(a["confirm_archive_download"]))
    if not a["confirm_archive_download"]:
        raise ConfigurationError("build-catalog needs the AORC chunk download: set confirm_archive_download to true "
                                 "to accept the budget logged above.")
    statistics = reports / "storm-stats.csv"
    ranking = reports / "ranked-storms.csv"
    run_archive(["stats", *window, "--check-every", str(a["check_every_hours"]), "--cache-dir", cache,
                 "--workers", workers, "--work-root", str(work / "stats-work"), "--out", str(statistics)])
    run_archive(["rank", "--stats", str(statistics), "--out", str(ranking),
                 "--threshold", repr(float(a["ranking_minimum_mean_inches"])), "--duration", duration,
                 "--buffer", str(a["ranking_buffer_hours"]), "--profile", a["ranking_profile"]])
    blob = work / f"{a['catalog_name']}.catalog"
    # replace-candidates ranks the windows the forced dates admit itself and reads no ranking table.
    replacing = "forced_dates" in a and a["forced_mode"] == "replace-candidates"
    ranked = [] if replacing else ["--ranked-storms", str(ranking)]
    run_archive(["catalog", "--geometry", str(geometry), "--storm-stats", str(statistics), *ranked,
                 "--top", str(a["storm_count"]), "--record-years", repr(float(a["record_years"])), "--out", str(blob),
                 "--sampling-map", str(sampling_map), "--duration", duration, "--cache-dir", cache,
                 "--workers", workers, "--profile", a["ranking_profile"],
                 "--flags-out", str(reports / f"{a['catalog_name']}.catalog-flags.csv"), *_forced_arguments(a)])
    if a["include_temperature_chunks"]:
        from stochastics.archive.mirror.extract import read_sampling_map
        from stochastics.catalog.blob import read_blob_header

        with reading_input("catalog"):
            starts = [storm.storm_date for storm in read_blob_header(blob).storms]
        with reading_input("domain"):
            shg = read_sampling_map(sampling_map)
        context.summary["temperature_chunks"] = fetch_temperature_chunks(
            Path(cache), shg, starts, int(a["storm_duration_hours"]), workers=context.workers.workers,
            confirm=bool(a["confirm_archive_download"]), base_url=a.get("archive_base_url"), source=source)
    return blob


def _safe_extract(archive: Path, target: Path) -> None:
    """Extract a zip archive, refusing absolute paths and traversal (STD-SEC-020)."""
    with reading_input("stormhub_events"), zipfile.ZipFile(archive) as bundle:
        for member in bundle.infolist():
            parts = PurePosixPath(member.filename.replace("\\", "/")).parts
            if member.filename.startswith(("/", "\\")) or ".." in parts or (parts and ":" in parts[0]):
                raise InputError(f"The stormhub archive holds an unsafe path {member.filename!r}.",
                                 data_source="stormhub_events")
        bundle.extractall(target)


def _events_directory(root: Path) -> Path:
    """Return the directory that holds the numbered rank directories (the root or its single subdirectory)."""
    current = root
    for _ in range(3):
        children = [c for c in current.iterdir() if c.is_dir()]
        if any(c.name.isdigit() for c in children):
            return current
        if len(children) != 1:
            break
        current = children[0]
    raise InputError("The stormhub archive holds no numbered rank directories.", data_source="stormhub_events")


def _stormhub(context: ActionContext) -> Path:
    """Read a stormhub event tree and write its blob."""
    from stochastics.catalog.blob import BlobProvenance, write_catalog_blob
    from stochastics.catalog.readers import read_stormhub_catalog

    a = context.attributes
    if "stormhub_events" not in context.inputs:
        raise ConfigurationError("catalog_source 'stormhub-tree' needs the stormhub_events input.",
                                 data_source="stormhub_events")
    extracted = context.work_directory / "stormhub"
    _safe_extract(context.input("stormhub_events"), extracted)
    events = _events_directory(extracted)
    options = {"duration_hours": float(a["storm_duration_hours"]), "depth_unit": a["depth_unit"],
               "crs_token": a["coordinate_reference_system"]}
    if "time_separation_hours" in a:
        options["time_separation_hours"] = float(a["time_separation_hours"])
    with reading_input("stormhub_events"):
        catalog, metadata, data_valid = read_stormhub_catalog(events, float(a["record_years"]), **options)
    blob = context.work_directory / f"{a['catalog_name']}.catalog"
    with refusals("writing the catalog blob"):
        write_catalog_blob(catalog, blob, provenance=BlobProvenance(selection=a["selection_description"]),
                           source_ranks=[int(row["rank"]) for row in metadata], data_valid=data_valid)
    return blob


def _forced_storms(context: ActionContext, blob: Path, content_fingerprint: str) -> None:
    """Publish the forced-storms record the catalog command wrote beside the blob, checked against the blob."""
    from stochastics.archive.assemble import forced_storms_path, read_forced_storms

    if "forced_dates" not in context.attributes:
        return
    record_path = forced_storms_path(blob)
    if not record_path.is_file():
        raise InputError(f"stochastics archive catalog wrote no forced-storms record ({record_path.name}).",
                         data_source="catalog")
    with reading_input("catalog"):
        record = read_forced_storms(record_path)
    if record.content_fingerprint != content_fingerprint:
        raise InputError(f"The forced-storms record describes catalog {record.content_fingerprint}, not the blob "
                         f"written ({content_fingerprint}).", data_source="catalog")
    shutil.copyfile(record_path, context.output("catalog", "forced_storms"))
    context.summary["forced_storms"] = {
        "mode": record.mode, "forced": sum(1 for storm in record.storms if storm.forced),
        "forced_would_have_ranked": sum(1 for storm in record.storms if storm.forced and storm.would_have_ranked),
        "arrival_rate_rule": record.arrival_rate_rule,
        "statistical_arrival_rate": float(record.statistical_arrival_rate)}


def run(context: ActionContext) -> None:
    """Build the catalog blob from the configured source.

    Parameters
    ----------
    context : ActionContext
        The ``build-catalog`` context: the ``domain`` or ``stormhub_events`` input and the ``catalog`` output.
    """
    from stochastics.catalog.blob import read_blob_header

    a = context.attributes
    source = a["catalog_source"]
    if source != "aorc-archive" and context.has_output("catalog", "aorc_cache"):
        raise ConfigurationError("The aorc_cache output is the chunk cache of catalog_source 'aorc-archive'; a "
                                 "stormhub event tree fills none.", data_source="catalog")
    if context.has_output("catalog", "forced_storms") and "forced_dates" not in a:
        raise ConfigurationError("The forced_storms output is written only with forced_dates.", data_source="catalog")
    if source != "aorc-archive" and context.has_output("catalog", "stac"):
        raise ConfigurationError("The stac output describes an aorc-archive catalog; a stormhub event tree carries its "
                                 "own STAC items.", data_source="catalog")
    blob = _aorc(context) if source == "aorc-archive" else _stormhub(context)
    target = context.output("catalog")
    shutil.copyfile(blob, target)
    with reading_input("catalog"):
        header = read_blob_header(target)
    _forced_storms(context, blob, header.content_fingerprint)
    if context.has_output("catalog", "aorc_cache"):
        count = publish_chunk_cache(context.work_directory / "aorc-cache", context.output("catalog", "aorc_cache"))
        context.summary["aorc_cache_files"] = count
    if context.has_output("catalog", "stac"):
        work = context.work_directory
        reports = context.output("catalog", "reports") if context.has_output("catalog", "reports") else work / "reports"
        context.summary["stac"] = write_catalog_stac(context, blob, reports, work / "domain.geometry",
                                                     work / "aorc-cache")
    context.summary.update({"catalog_source": source, "content_fingerprint": header.content_fingerprint,
                            "storm_count": len(header.storms)})


SPEC = ActionSpec("build-catalog", "Build a storm catalog blob from AORC or a stormhub event tree.", run,
                  precheck)
