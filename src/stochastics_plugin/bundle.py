"""Study bundles in a store: which files of a study arm's folder are its bundle, and the index that publishes them.

A study arm's folder (the Stochastics study runner's output) holds its bundle, the files
``stochastics.recipe.study.read_study_bundle`` reads (Stochastics contracts Section 50), beside working files a
consumer does not need, gigabytes of them in a large study. The input kind ``study-bundle`` fetches only the bundle
files (``is_bundle_file``) of a directory published with the plugin's directory index (``.files.json``). A folder
the study runner wrote is published by ``write_bundle_index``, which indexes those files alone, so a store holds the
bundle without copying the rest; ``stochastics-plugin index-bundle <folder>`` runs it.

The bundle files are:

- ``geometry.npz``;
- every ``catalog/*.catalog`` (the normalized blob and its source catalog, which an exporter scales storms from);
- ``elevation/elevation-*.npz`` and ``elevation/lapse-*.json``;
- ``normal-grid/*.npz``;
- in the tables folder (``out/rainfall``, ``tables`` or the folder itself): ``recipe.json``,
  ``normalized_catalog.json``, ``storm_weights_*.csv``, ``met_lapse_rate.csv`` and ``parametric.json``.

A blob that the study wrote to an overflow folder outside the bundle (the record's ``folder``) is not in the bundle:
copy it under ``catalog/`` before indexing, and clear ``folder``.
"""

from __future__ import annotations

import json
from pathlib import Path, PurePosixPath
from typing import Any

from pynumerics.identity import file_sha256

from stochastics_plugin.checkpoint import DIRECTORY_INDEX, DIRECTORY_INDEX_CONTRACT, DIRECTORY_INDEX_VERSION
from stochastics_plugin.storage import posix_relative

__all__ = ["BUNDLE_TABLE_FILES", "BUNDLE_TABLE_FOLDERS", "bundle_index", "is_bundle_file", "write_bundle_index"]

BUNDLE_TABLE_FOLDERS = ("out/rainfall", "tables", "")
"""The folders a bundle's tables may be in, as ``read_study_bundle`` looks for them (the empty string: the root)."""

BUNDLE_TABLE_FILES = ("recipe.json", "normalized_catalog.json", "met_lapse_rate.csv", "parametric.json")
"""The tables a bundle may hold besides its seasonal weights (``storm_weights_<grid>.csv``)."""


def is_bundle_file(relative: str) -> bool:
    """Return whether a file of a study arm's folder belongs to its bundle.

    Parameters
    ----------
    relative : str
        The file's path below the folder, with forward slashes.

    Returns
    -------
    bool
        True for a bundle file (see the module notes).

    Examples
    --------
    >>> is_bundle_file("out/rainfall/recipe.json"), is_bundle_file("rainfall/aorc-2-qc.npz")
    (True, False)
    """
    path = PurePosixPath(relative)
    parts, name = path.parts, path.name
    if relative == "geometry.npz":
        return True
    if len(parts) == 2:
        folder = parts[0]
        if folder == "catalog":
            return path.suffix == ".catalog"
        if folder == "elevation":
            return (name.startswith("elevation-") and path.suffix == ".npz") or \
                (name.startswith("lapse-") and path.suffix == ".json")
        if folder == "normal-grid":
            return path.suffix == ".npz"
    folder = "" if str(path.parent) == "." else str(path.parent)
    if folder not in BUNDLE_TABLE_FOLDERS:
        return False
    return name in BUNDLE_TABLE_FILES or (name.startswith("storm_weights_") and path.suffix == ".csv")


def bundle_index(directory: Path) -> dict[str, Any]:
    """Return the directory index of a study arm's folder listing its bundle files alone.

    Parameters
    ----------
    directory : pathlib.Path
        The study arm's folder.

    Returns
    -------
    dict
        The plugin's directory-index document (``stochastics.plugin.directory-index`` 1.0): each bundle file's
        relative path, size and SHA-256, sorted by path.

    Raises
    ------
    FileNotFoundError
        If the folder holds no ``recipe.json`` in any tables folder.
    """
    root = Path(directory)
    files = []
    for path in sorted((p for p in root.rglob("*") if p.is_file()), key=lambda p: posix_relative(p, root)):
        relative = posix_relative(path, root)
        if relative == DIRECTORY_INDEX or not is_bundle_file(relative):
            continue
        files.append({"path": relative, "bytes": path.stat().st_size, "sha256": file_sha256(path)})
    if not any(PurePosixPath(entry["path"]).name == "recipe.json" for entry in files):
        raise FileNotFoundError(f"{root} holds no recipe.json in {list(BUNDLE_TABLE_FOLDERS)}: it is not a study arm's "
                                "folder.")
    return {"contract": DIRECTORY_INDEX_CONTRACT, "version": DIRECTORY_INDEX_VERSION, "files": files}


def write_bundle_index(directory: Path, path: Path | None = None) -> Path:
    """Write a study arm's bundle index, ``<directory>/.files.json`` by default, and return its path.

    Parameters
    ----------
    directory : pathlib.Path
        The study arm's folder.
    path : pathlib.Path, optional
        Where to write the index instead (for a folder that may not be written to); it is then copied to
        ``<bundle key>/.files.json`` in the store beside the bundle files.

    Returns
    -------
    pathlib.Path
        The index file.
    """
    target = Path(path) if path is not None else Path(directory) / DIRECTORY_INDEX
    document = bundle_index(Path(directory))
    target.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return target
