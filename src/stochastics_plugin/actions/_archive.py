"""Run ``stochastics gridded`` commands in process (``stochastics.cli.gridded.run_command``).

The archive data plane (scan geometry, AORC fetches, storm statistics, rankings, sampling maps, catalog blobs) is
driven through its public in-process entry point, the one the study service uses: the command's printed lines go
to the plugin log, its exit status and its exceptions are mapped to the plugin's exit classes.
"""

from __future__ import annotations

import io
import logging
import shutil
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.exit_codes import ExitCode, classify

__all__ = ["copy_tree", "fetch_scan_chunks", "fetch_temperature_chunks", "publish_chunk_cache", "run_archive"]

log = logging.getLogger("stochastics_plugin.archive")


def run_archive(arguments: Sequence[str]) -> None:
    """Run one ``stochastics gridded`` command and log its output.

    Parameters
    ----------
    arguments : sequence of str
        The command's arguments after ``stochastics gridded`` (the subcommand first).

    Raises
    ------
    ConfigurationError
        For invalid arguments (``argparse`` exits with status 2) or a download that was not confirmed (status 2).
    InputError
        When the command reports a product that differs from its reference (status 1), or raises an ``OSError``,
        ``ValueError``, ``LookupError`` or ``EOFError`` that ``classify`` leaves in the internal class (exit 3);
        a failure ``classify`` places in any other class propagates unchanged.
    """
    from stochastics.cli.gridded import run_command

    out = io.StringIO()
    log.info("stochastics gridded %s", " ".join(str(a) for a in arguments))
    try:
        status = run_command([str(a) for a in arguments], out)
    except SystemExit as error:
        raise ConfigurationError(f"stochastics gridded {arguments[0]} refused its arguments (status {error.code}).") \
            from None
    except (OSError, ValueError, LookupError, EOFError) as error:
        # The command's own failures to read or check what it was given (an unreadable geometry, an absent store
        # year, a malformed manifest) are input errors; a failure ``classify`` already places in a class (a
        # retryable network or disk failure, a refused grant, a location outside Atlas 14) keeps that class.
        if classify(error).code is not ExitCode.INTERNAL:
            raise
        raise InputError(f"stochastics gridded {arguments[0]} failed on its inputs: {type(error).__name__}: "
                         f"{error}") from error
    finally:
        for line in out.getvalue().splitlines():
            if line.strip():
                log.info("archive %s: %s", arguments[0], line)
    if status == 2:
        raise ConfigurationError(f"stochastics gridded {arguments[0]} stopped before downloading: set "
                                 "confirm_archive_download to true to accept the download budget logged above.")
    if status != 0:
        raise InputError(f"stochastics gridded {arguments[0]} finished with status {status}.")


def copy_tree(source: Path, target: Path) -> None:
    """Copy a directory's contents into ``target`` (created).

    Parameters
    ----------
    source : pathlib.Path
        The directory to copy.
    target : pathlib.Path
        The directory to copy into; existing files of the same name are replaced.
    """
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, dirs_exist_ok=True)


def publish_chunk_cache(cache_root: Path, target: Path) -> int:
    """Copy a chunk cache to an output directory without its lock files.

    ``ChunkCache`` recreates its ``*.lock`` files on use, so a published cache carries only the stores' objects,
    manifests and the availability snapshot.

    Parameters
    ----------
    cache_root : pathlib.Path
        The chunk cache.
    target : pathlib.Path
        The output directory (created).

    Returns
    -------
    int
        The number of files in the published cache.
    """
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(cache_root, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock"))
    return sum(1 for path in target.rglob("*") if path.is_file())


def _budget_and_fetch(fetcher: Any, keys: dict[int, list[str]], what: str, confirm: bool) -> Any:
    """Log the budget of a planned fetch, refuse it unless confirmed, then fetch."""
    report = fetcher.budget(keys)
    for line in report.format().splitlines():
        if line.strip():
            log.info("%s budget: %s", what, line)
    if report.objects_to_fetch and not confirm:
        raise ConfigurationError(f"The {what} chunks are not cached: set confirm_archive_download to true to accept "
                                 "the budget logged above.")
    return fetcher.fetch(keys)


def fetch_scan_chunks(cache_root: Path, geometry: Path, first_start: str, last_start: str, duration_hours: int, *,
                      source: Any, workers: int, confirm: bool) -> dict[str, int]:
    """Fetch the precipitation chunks of a window range from an object source (the signed mirror) into a cache.

    The steps of ``stochastics gridded fetch`` with a source the plugin built: ``read_geometry``, the stores the
    windows touch (``touched_store_years``, ``StoreFetcher.probe_stores``), their metadata and coordinates
    (``ensure_metadata``), the chunk keys (``scan_chunk_keys``), the budget, then the fetch. The command itself
    builds its credentialed source from the process environment only, so it cannot take the job-role credential
    function; the anonymous route keeps running the command.

    Parameters
    ----------
    cache_root : pathlib.Path
        The chunk cache to fill.
    geometry : pathlib.Path
        The scan geometry directory (``<name>.geometry``).
    first_start, last_start : str
        The first and last window starts, in the hour form ``stochastics gridded fetch`` takes.
    duration_hours : int
        The window length in hours.
    source : stochastics.gridded.s3.S3ObjectSource
        The object source to read (the signed mirror).
    workers : int
        The fetch worker count.
    confirm : bool
        Whether the download is confirmed (``confirm_archive_download``); without it the budget is logged and the
        request is refused.

    Returns
    -------
    dict
        ``objects_required``, ``objects_fetched``, ``objects_absent`` and ``objects_already_cached``.
    """
    from stochastics.gridded.cache import ChunkCache
    from stochastics.gridded.fetch import StoreFetcher
    from stochastics.gridded.scan import parse_hour, scan_chunk_keys, touched_store_years
    from stochastics.gridded.scan_geometry import read_geometry

    try:
        scan_geometry = read_geometry(geometry)
        first, last = parse_hour(first_start), parse_hour(last_start)
    except (OSError, ValueError) as error:
        raise InputError(f"The scan geometry cannot plan the fetch: {type(error).__name__}: {error}",
                         data_source="domain") from error
    cache = ChunkCache(cache_root)
    fetcher = StoreFetcher(cache, source, max_workers=workers)
    snapshot = fetcher.probe_stores(touched_store_years(first, last, int(duration_hours)))
    present = sorted(year for year, entry in snapshot.items() if entry is not None)
    for year in present:
        fetcher.ensure_metadata(year)
    keys = scan_chunk_keys(cache, scan_geometry.grid.window, first, last, int(duration_hours))
    required = sum(len(names) for names in keys.values())
    result = _budget_and_fetch(fetcher, keys, "precipitation", confirm)
    log.info("precipitation chunks: %d required, %d fetched, %d absent, %d already cached (%d stores)", required,
             result.fetched, result.absent, result.skipped, len(present))
    return {"objects_required": required, "objects_fetched": result.fetched, "objects_absent": result.absent,
            "objects_already_cached": result.skipped}


def fetch_temperature_chunks(cache_root: Path, sampling_map: Any, starts: Sequence[datetime], duration_hours: int,
                             *, workers: int, confirm: bool, base_url: str | None = None,
                             source: Any = None) -> dict[str, int]:
    """Fetch the AORC 2-m temperature chunks of storm windows into a chunk cache.

    ``stochastics gridded fetch`` caches the precipitation array only. The temperature chunks a
    ``TemperatureExtractor`` reads for the windows (``required_chunks``) are fetched with the engine's
    ``StoreFetcher`` into the same cache, whose stores' metadata the precipitation fetch already holds. The budget
    is logged first; without ``confirm`` nothing is downloaded and the request is refused as a configuration error.
    ``source`` (the signed mirror) replaces the anonymous ``HttpObjectSource(base_url)``.

    Parameters
    ----------
    cache_root : pathlib.Path
        The chunk cache that holds the windows' precipitation stores.
    sampling_map : stochastics.gridded.mirror.extract.SamplingMap
        The sampling map (``read_sampling_map``) the temperature extractor reads.
    starts : sequence of datetime.datetime
        The window starts.
    duration_hours : int
        The window length in hours.
    workers : int
        The fetch worker count.
    confirm : bool
        Whether the download is confirmed (``confirm_archive_download``); without it the budget is logged and the
        request is refused.
    base_url : str, optional
        The anonymous archive root; the public NOAA bucket when omitted.
    source : object, optional
        An object source that replaces the anonymous one (the signed mirror).

    Returns
    -------
    dict
        ``objects_required``, ``objects_fetched``, ``objects_absent`` and ``objects_already_cached``.
    """
    import numpy as np
    from stochastics.gridded.cache import ChunkCache
    from stochastics.gridded.fetch import HttpObjectSource, StoreFetcher
    from stochastics.gridded.mirror.extract import TemperatureExtractor

    cache = ChunkCache(cache_root)
    try:
        with TemperatureExtractor(cache, sampling_map, duration_hours=int(duration_hours),
                                  workers=workers) as extractor:
            keys = extractor.required_chunks([np.datetime64(start, "s") for start in starts])
    except KeyError as error:
        raise InputError(f"The chunk cache cannot plan the temperature chunks: {type(error).__name__}: {error}",
                         data_source="aorc_cache") from error
    except ValueError as error:
        raise ConfigurationError(f"The engine refused the temperature chunk plan: {error}") from error
    if source is None and base_url is not None:
        source = HttpObjectSource(base_url)
    fetcher = StoreFetcher(cache, source, max_workers=workers)
    required = sum(len(names) for names in keys.values())
    result = _budget_and_fetch(fetcher, keys, "temperature", confirm)
    log.info("temperature chunks: %d required, %d fetched, %d absent, %d already cached", required, result.fetched,
             result.absent, result.skipped)
    return {"objects_required": required, "objects_fetched": result.fetched, "objects_absent": result.absent,
            "objects_already_cached": result.skipped}
