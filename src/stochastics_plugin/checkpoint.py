"""Checkpoint and resume: content-keyed outputs, temporary keys, atomic commit, and a completion marker.

An action run is identified by its **run key**, the SHA-256 of the canonical JSON of

- the action name and its validated attributes (defaults included), except the attributes that choose how the
  run executes, not what it computes (``NON_IDENTITY_ATTRIBUTES``: the worker count and memory budget, and where
  and whether the AORC bytes are downloaded),
- the identity of every input (the SHA-256 of each fetched object; for a directory input, of its index),
- the store key of every output,
- the plugin, Stochastics (distribution and source commit), rmc-numerics and Numerics identities.

Outputs are committed in three steps (cc-standards STD-PLG-014): every object is uploaded to a temporary key
``<final key>.partial-<run key prefix>``; each temporary object is then promoted to its final key (an atomic
rename on a local store, a server-side copy and delete on S3, where a single object write is atomic); finally the
**marker** ``<primary output key>.checkpoint.json`` is written. The marker lists every committed object with its
SHA-256 and size. An action that finds a marker with its own run key, every listed object present, skips; any
other state (no marker, a marker of another run key, a missing object) runs the action again and overwrites,
deleting the stale marker before promoting anything, so a reader never pairs a marker with another run's objects.

A directory output is published as its files below the output key plus the index ``<key>/.files.json``
(``DIRECTORY_INDEX_CONTRACT``: relative path, size and SHA-256 of every file), so a later action reads it without
listing the store.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import InputError
from stochastics_plugin.storage import ObjectStore, join_key, posix_relative

__all__ = [
    "CHECKPOINT_CONTRACT",
    "CHECKPOINT_VERSION",
    "DIRECTORY_INDEX",
    "DIRECTORY_INDEX_CONTRACT",
    "NON_IDENTITY_ATTRIBUTES",
    "CommitObject",
    "canonical_json",
    "commit",
    "directory_entries",
    "directory_index",
    "fetch_directory",
    "fetch_directory_file",
    "identity_attributes",
    "is_complete",
    "marker_key",
    "run_key",
    "sha256_bytes",
    "sha256_file",
]

CHECKPOINT_CONTRACT = "stochastics.plugin.checkpoint"
CHECKPOINT_VERSION = "1.0"
DIRECTORY_INDEX_CONTRACT = "stochastics.plugin.directory-index"
DIRECTORY_INDEX_VERSION = "1.0"
DIRECTORY_INDEX = ".files.json"
"""The index object of a directory output, below its key."""

NON_IDENTITY_ATTRIBUTES: frozenset[str] = frozenset({
    "aorc_source", "worker_count", "memory_per_worker_megabytes", "confirm_archive_download", "archive_base_url"})
"""Attributes that choose how a run executes, not what it computes, left out of the run identity.

- ``worker_count`` and ``memory_per_worker_megabytes`` size the worker pool; the kernels reduce in a fixed order,
  so the outputs do not depend on the number of workers.
- ``aorc_source`` and ``archive_base_url`` pick where the AORC objects are read from (the anonymous NOAA bucket, a
  signed mirror, another base URL); the chunk cache records each object's bytes and SHA-256 and names the
  canonical store either way.
- ``confirm_archive_download`` accepts the download budget; a run that is not confirmed stops before it writes
  anything.

Runs that differ only in these share one run key and one checkpoint.
"""


def identity_attributes(attributes: Mapping[str, Any]) -> dict[str, Any]:
    """Return the attributes that enter the run identity: every validated attribute but the non-identity ones.

    Parameters
    ----------
    attributes : mapping
        The validated attributes.

    Returns
    -------
    dict
        The attributes without ``NON_IDENTITY_ATTRIBUTES``.
    """
    return {name: value for name, value in attributes.items() if name not in NON_IDENTITY_ATTRIBUTES}


def canonical_json(value: Any) -> bytes:
    """Return the canonical JSON bytes of a value: sorted keys, no spaces, UTF-8, a trailing newline.

    Parameters
    ----------
    value : object
        A JSON-serializable value without NaN or infinity.

    Returns
    -------
    bytes
        The canonical encoding.
    """
    return (json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            + "\n").encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    """Return the lower-case SHA-256 of bytes.

    Parameters
    ----------
    data : bytes
        The bytes to hash.

    Returns
    -------
    str
        The hexadecimal digest.
    """
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    """Return the lower-case SHA-256 of a file, read in 1 MiB blocks.

    Parameters
    ----------
    path : pathlib.Path
        The file to hash.

    Returns
    -------
    str
        The hexadecimal digest.
    """
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def run_key(identity: Mapping[str, Any]) -> str:
    """Return the run key: the SHA-256 of the canonical JSON of the run identity.

    Parameters
    ----------
    identity : mapping
        The run identity.

    Returns
    -------
    str
        The lower-case hexadecimal SHA-256.
    """
    return sha256_bytes(canonical_json(identity))


def marker_key(primary_key: str) -> str:
    """Return the marker key of an action whose first output is stored at ``primary_key``.

    Parameters
    ----------
    primary_key : str
        The store key of the action's first output.

    Returns
    -------
    str
        ``<primary key>.checkpoint.json``.
    """
    return primary_key.rstrip("/") + ".checkpoint.json"


def directory_index(directory: Path) -> dict[str, Any]:
    """Return the index document of a local directory: every file, sorted by relative path.

    Parameters
    ----------
    directory : pathlib.Path
        The directory output.

    Returns
    -------
    dict
        The index document: each file's relative path, size and SHA-256 (the index file itself excluded).
    """
    files = []
    for path in sorted((p for p in directory.rglob("*") if p.is_file()), key=lambda p: posix_relative(p, directory)):
        relative = posix_relative(path, directory)
        if relative == DIRECTORY_INDEX:
            continue
        files.append({"path": relative, "bytes": path.stat().st_size, "sha256": sha256_file(path)})
    return {"contract": DIRECTORY_INDEX_CONTRACT, "version": DIRECTORY_INDEX_VERSION, "files": files}


def fetch_directory(store: ObjectStore, prefix: str, local: Path, data_source: str, *,
                    include: Callable[[str], bool] | None = None) -> str:
    """Download a directory output of an earlier action (its index, then every file, each SHA-256 checked).

    Parameters
    ----------
    store : ObjectStore
        The store that holds the directory.
    prefix : str
        The directory's store key.
    local : pathlib.Path
        The local directory to fill.
    data_source : str
        The input's data source name, reported in an input error.
    include : callable, optional
        ``include(relative_path)``: download only the files it accepts (every file by default). The identity is the
        index's either way, and the index records every file's digest.

    Returns
    -------
    str
        The SHA-256 of the index bytes, the directory's identity.

    Raises
    ------
    InputError
        If the index is absent or malformed, or a file is absent or differs from its recorded digest.
    """
    files, data = directory_entries(store, prefix, data_source)
    local.mkdir(parents=True, exist_ok=True)
    for entry in files:
        relative = str(entry["path"])
        if include is not None and not include(relative):
            continue
        fetch_directory_file(store, prefix, entry, local, data_source)
    return sha256_bytes(data)


def directory_entries(store: ObjectStore, prefix: str, data_source: str) -> tuple[list[dict[str, Any]], bytes]:
    """Read a directory output's index: its file entries and the index bytes.

    Parameters
    ----------
    store : ObjectStore
        The store that holds the directory.
    prefix : str
        The directory's store key.
    data_source : str
        The input's data source name, reported in an input error.

    Returns
    -------
    tuple
        ``(entries, index_bytes)``: one ``{"path", "sha256", ...}`` entry per file, and the bytes of the index.

    Raises
    ------
    InputError
        If the index is absent or malformed.
    """
    data = store.read_bytes(join_key(prefix, DIRECTORY_INDEX))
    if data is None:
        raise InputError(f"Directory input {prefix!r} has no index {DIRECTORY_INDEX!r}; it was not written by "
                         "a completed stochastics-plugin action.", data_source=data_source)
    try:
        index = json.loads(data.decode("utf-8"))
        files = index["files"]
        if index.get("contract") != DIRECTORY_INDEX_CONTRACT:
            raise ValueError("unknown contract")
    except (ValueError, KeyError, TypeError) as error:
        raise InputError(f"Directory index of {prefix!r} is malformed: {error}", data_source=data_source) from error
    return list(files), data


def fetch_directory_file(store: ObjectStore, prefix: str, entry: dict[str, Any], local: Path,
                         data_source: str) -> Path:
    """Download one file of a directory output and check it against its index entry.

    Parameters
    ----------
    store : ObjectStore
        The store that holds the directory.
    prefix : str
        The directory's store key.
    entry : dict
        The file's entry of the directory index (``path`` and ``sha256``).
    local : pathlib.Path
        The local directory the file goes below, at its relative path.
    data_source : str
        The input's data source name, reported in an input error.

    Returns
    -------
    pathlib.Path
        The local file.

    Raises
    ------
    InputError
        If the file is absent or differs from its recorded digest.
    """
    relative = str(entry["path"])
    target = local.joinpath(*join_key(relative).split("/"))
    store.download(join_key(prefix, relative), target)
    if sha256_file(target) != entry["sha256"]:
        raise InputError(f"File {relative!r} of directory {prefix!r} differs from its index.",
                         data_source=data_source)
    return target


@dataclass(frozen=True)
class CommitObject:
    """One object to commit.

    Parameters
    ----------
    store : ObjectStore
        The store.
    key : str
        The final key.
    local : pathlib.Path
        The local file holding the bytes.
    data_source : str
        The output data source it belongs to.
    """

    store: ObjectStore
    key: str
    local: Path
    data_source: str


def _read_marker(store: ObjectStore, key: str) -> dict[str, Any] | None:
    data = store.read_bytes(key)
    if data is None:
        return None
    try:
        marker = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return None
    return marker if isinstance(marker, dict) and marker.get("contract") == CHECKPOINT_CONTRACT else None


def is_complete(marker_store: ObjectStore, marker: str, key: str, stores: Mapping[str, ObjectStore]) -> bool:
    """Return whether a completed run with run key ``key`` left its marker and every object it lists.

    Parameters
    ----------
    marker_store : ObjectStore
        The store of the marker.
    marker : str
        The marker key.
    key : str
        The run key of the run being considered.
    stores : mapping
        Store name to store, for the objects the marker lists.

    Returns
    -------
    bool
        True when the marker carries ``key`` and every object it lists exists.
    """
    document = _read_marker(marker_store, marker)
    if document is None or document.get("run_key") != key:
        return False
    for entry in document.get("outputs", []):
        store = stores.get(entry.get("store"))
        if store is None or not store.exists(entry["key"]):
            return False
    return True


def commit(objects: Iterable[CommitObject], marker_store: ObjectStore, marker: str, key: str,
           identity: Mapping[str, Any], action: str) -> dict[str, Any]:
    """Publish objects through temporary keys, promote them, and write the marker last.

    Parameters
    ----------
    objects : iterable of CommitObject
        The local files to publish, each with its store, key and data source.
    marker_store : ObjectStore
        The store of the marker.
    marker : str
        The marker key.
    key : str
        The run key, recorded in the marker and naming the temporary keys.
    identity : mapping
        The run identity, recorded in the marker.
    action : str
        The action name, recorded in the marker.

    Returns
    -------
    dict
        The marker document written.
    """
    objects = list(objects)
    suffix = f".partial-{key[:16]}"
    entries = []
    for item in objects:
        item.store.upload(item.local, item.key + suffix)
        entries.append({"data_source": item.data_source, "store": item.store.name, "key": item.key,
                        "bytes": item.local.stat().st_size, "sha256": sha256_file(item.local)})
    marker_store.delete(marker)
    for item in objects:
        item.store.promote(item.key + suffix, item.key)
    document = {"contract": CHECKPOINT_CONTRACT, "version": CHECKPOINT_VERSION, "action": action, "run_key": key,
                "identity": dict(identity), "outputs": sorted(entries, key=lambda e: (e["store"], e["key"]))}
    marker_store.write_bytes(marker, canonical_json(document))
    return document
