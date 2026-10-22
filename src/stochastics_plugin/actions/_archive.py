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
from pathlib import Path

from stochastics_plugin.errors import ConfigurationError, InputError

__all__ = ["copy_tree", "run_archive"]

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
