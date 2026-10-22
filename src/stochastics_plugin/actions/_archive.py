"""Run ``stochastics archive`` commands in process (``stochastics.cli.archive.run_command``).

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

__all__ = ["copy_tree", "fetch_temperature_chunks", "publish_chunk_cache", "run_archive"]

log = logging.getLogger("stochastics_plugin.archive")


def run_archive(arguments: Sequence[str]) -> None:
    """Run one ``stochastics archive`` command and log its output.

    Raises
    ------
    ConfigurationError
        For invalid arguments (``argparse`` exits with status 2) or a download that was not confirmed (status 2).
    InputError
        When the command reports a product that differs from its reference (status 1).
    """
    from stochastics.cli.archive import run_command

    out = io.StringIO()
    log.info("stochastics archive %s", " ".join(str(a) for a in arguments))
    try:
        status = run_command([str(a) for a in arguments], out)
    except SystemExit as error:
        raise ConfigurationError(f"stochastics archive {arguments[0]} refused its arguments (status {error.code}).") \
            from None
    finally:
        for line in out.getvalue().splitlines():
            if line.strip():
                log.info("archive %s: %s", arguments[0], line)
    if status == 2:
        raise ConfigurationError(f"stochastics archive {arguments[0]} stopped before downloading: set "
                                 "confirm_archive_download to true to accept the download budget logged above.")
    if status != 0:
        raise InputError(f"stochastics archive {arguments[0]} finished with status {status}.")


def copy_tree(source: Path, target: Path) -> None:
    """Copy a directory's contents into ``target`` (created)."""
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(source, target, dirs_exist_ok=True)


def publish_chunk_cache(cache_root: Path, target: Path) -> int:
    """Copy a chunk cache to an output directory without its lock files; return the number of files copied.

    ``ChunkCache`` recreates its ``*.lock`` files on use, so a published cache carries only the stores' objects,
    manifests and the availability snapshot.
    """
    target.mkdir(parents=True, exist_ok=True)
    shutil.copytree(cache_root, target, dirs_exist_ok=True, ignore=shutil.ignore_patterns("*.lock"))
    return sum(1 for path in target.rglob("*") if path.is_file())


def fetch_temperature_chunks(cache_root: Path, sampling_map: Any, starts: Sequence[datetime], duration_hours: int,
                             *, workers: int, confirm: bool, base_url: str | None = None) -> dict[str, int]:
    """Fetch the AORC 2-m temperature chunks of storm windows into a chunk cache.

    ``stochastics archive fetch`` caches the precipitation array only. The temperature chunks a
    ``TemperatureExtractor`` reads for the windows (``required_chunks``) are fetched with the engine's
    ``StoreFetcher`` into the same cache, whose stores' metadata the precipitation fetch already holds. The budget
    is logged first; without ``confirm`` nothing is downloaded and the request is refused as a configuration error.

    Returns
    -------
    dict
        ``objects_required``, ``objects_fetched``, ``objects_absent`` and ``objects_already_cached``.
    """
    import numpy as np
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.fetch import HttpObjectSource, StoreFetcher
    from stochastics.archive.mirror.extract import TemperatureExtractor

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
    source = HttpObjectSource(base_url) if base_url is not None else None
    fetcher = StoreFetcher(cache, source, max_workers=workers)
    required = sum(len(names) for names in keys.values())
    report = fetcher.budget(keys)
    for line in report.format().splitlines():
        if line.strip():
            log.info("temperature budget: %s", line)
    if report.objects_to_fetch and not confirm:
        raise ConfigurationError("The temperature chunks are not cached: set confirm_archive_download to true to "
                                 "accept the budget logged above.")
    result = fetcher.fetch(keys)
    log.info("temperature chunks: %d required, %d fetched, %d absent, %d already cached", required, result.fetched,
             result.absent, result.skipped)
    return {"objects_required": required, "objects_fetched": result.fetched, "objects_absent": result.absent,
            "objects_already_cached": result.skipped}
