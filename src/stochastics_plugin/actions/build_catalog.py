"""``build-catalog``: build a storm catalog blob (contract ``pyhydrologics.forcing.catalog-blob``).

``catalog_source`` ``aorc-archive`` runs the archive data plane over the build-domain artifacts:
``stochastics archive fetch`` (the AORC chunks the windows read, into a cache in the work directory), ``stats``
(the stormhub storm statistics of every candidate window), ``rank`` (the stormhub ranking) and ``catalog`` (the
blob of the ``storm_count`` top-ranked storms, extracted through the sampling map). The statistics, ranking and
flag tables are the optional ``reports`` output.

``stormhub-tree`` reads a stormhub event tree (a zip archive of its numbered rank directories, each with a STAC
item and a DSS file) with ``stochastics.catalog.readers.read_stormhub_catalog`` and writes it with
``stochastics.catalog.blob.write_catalog_blob``, recording the source ranks and the data-validity grid.
"""

from __future__ import annotations

import shutil
import zipfile
from pathlib import Path, PurePosixPath

from stochastics_plugin.actions._archive import copy_tree, run_archive
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["SPEC", "run"]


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
    fetch = ["fetch", *window, "--cache-dir", cache, "--workers", workers]
    if "archive_base_url" in a:
        fetch += ["--base-url", a["archive_base_url"]]
    fetch.append("--yes" if a["confirm_archive_download"] else "--budget-only")
    run_archive(fetch)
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
    run_archive(["catalog", "--geometry", str(geometry), "--storm-stats", str(statistics),
                 "--ranked-storms", str(ranking), "--top", str(a["storm_count"]),
                 "--record-years", repr(float(a["record_years"])), "--out", str(blob),
                 "--sampling-map", str(sampling_map), "--duration", duration, "--cache-dir", cache,
                 "--workers", workers, "--profile", a["ranking_profile"],
                 "--flags-out", str(reports / f"{a['catalog_name']}.catalog-flags.csv")])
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


def run(context: ActionContext) -> None:
    """Build the catalog blob from the configured source."""
    from stochastics.catalog.blob import read_blob_header

    source = context.attributes["catalog_source"]
    blob = _aorc(context) if source == "aorc-archive" else _stormhub(context)
    target = context.output("catalog")
    shutil.copyfile(blob, target)
    with reading_input("catalog"):
        header = read_blob_header(target)
    context.summary.update({"catalog_source": source, "content_fingerprint": header.content_fingerprint,
                            "storm_count": len(header.storms)})


SPEC = ActionSpec("build-catalog", "Build a storm catalog blob from AORC or a stormhub event tree.", "HYDRO-4002",
                  run)
