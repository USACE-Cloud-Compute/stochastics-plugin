"""Checkpoint and resume: content-keyed outputs, temporary keys, atomic commit, and a completion marker.

An action run is identified by its **run key**, the SHA-256 of the canonical JSON of

- the action name and its validated attributes (defaults included), except the attributes that choose how the
  run executes, not what it computes (``NON_IDENTITY_ATTRIBUTES``: the worker count and memory budget, and where
  and whether the AORC bytes are downloaded),
- the identity of every input (the SHA-256 of each fetched object; for a directory input, of its index),
- the store name and key of every output,
- the plugin, Stochastics (distribution and source commit), rmc-numerics and Numerics identities.

Outputs are committed in three steps (cc-standards STD-PLG-014): every object is uploaded to a temporary key
``<final key>.partial-<run key prefix>-<publication UUID>``; each object is promoted to its final key
(an atomic rename locally, a server-side copy and delete on S3, where a single object write is atomic); finally the
**marker** ``<primary output key>.checkpoint.json`` is written. The marker lists every committed object with its
SHA-256 and size. An action skips only after checking the marker, every declared output and every recorded
object's size and SHA-256. Missing, duplicate, malformed or corrupt records cause recomputation,
deleting the stale marker before promoting anything, so a reader never pairs a marker with another run's objects.

A directory output is published as its files below the output key plus the index ``<key>/.files.json``
(``DIRECTORY_INDEX_CONTRACT``: relative path, size and SHA-256 of every file), so a later action reads it without
listing the store.
"""

from __future__ import annotations

import hashlib
import json
import re
import tempfile
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from stochastics_plugin.errors import ConfigurationError, InputError, TransientDependencyError
from stochastics_plugin.storage import ObjectStore, check_key, join_key, posix_relative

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
        files = _directory_files(index)
    except (ValueError, KeyError, TypeError, ConfigurationError) as error:
        raise InputError(f"Directory index of {prefix!r} is malformed: {error}", data_source=data_source) from error
    return list(files), data


def _valid_record(entry: Any) -> bool:
    """Check the size and digest shared by directory and completion records."""
    return (isinstance(entry, dict) and type(entry.get("bytes")) is int and entry["bytes"] >= 0
            and isinstance(entry.get("sha256"), str)
            and re.fullmatch(r"[0-9a-f]{64}", entry["sha256"]) is not None)


def _directory_files(index: Any) -> list[dict[str, Any]]:
    """Validate an index before fetching any member, including duplicate names."""
    if (not isinstance(index, dict) or index.get("contract") != DIRECTORY_INDEX_CONTRACT
            or index.get("version") != DIRECTORY_INDEX_VERSION or not isinstance(index.get("files"), list)):
        raise ValueError("unknown contract/version or invalid files list")
    seen = set()
    for entry in index["files"]:
        if not _valid_record(entry):
            raise ValueError("invalid file size or SHA-256")
        path = entry.get("path")
        if (not isinstance(path, str) or check_key(path) != path or ":" in path
                or path == DIRECTORY_INDEX or path in seen):
            raise ValueError("invalid or duplicate file path")
        seen.add(path)
    return index["files"]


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
    if target.stat().st_size != entry["bytes"] or sha256_file(target) != entry["sha256"]:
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
        True when the marker carries ``key`` and every declared output has its recorded size and SHA-256.
        Verification downloads one object at a time to temporary disk and hashes it in bounded blocks.
        Invalid records return False; transient storage failures propagate to the retry policy.
    """
    document = _read_marker(marker_store, marker)
    if document is None or document.get("run_key") != key or document.get("version") != CHECKPOINT_VERSION:
        return False
    try:
        identity = document["identity"]
        if run_key(identity) != key:
            return False
        entries = document["outputs"]
        if not isinstance(entries, list) or not entries:
            return False
        by_key = {}
        for entry in entries:
            if not _valid_record(entry) or not isinstance(entry.get("store"), str):
                return False
            object_key = entry.get("key")
            if not isinstance(object_key, str) or check_key(object_key) != object_key:
                return False
            pair = (entry["store"], object_key)
            if pair in by_key or entry["store"] not in stores:
                return False
            by_key[pair] = entry
        # An omitted output cannot turn a partial marker into a complete one.
        for output, expected in identity["outputs"].items():
            expected_store = identity["output_stores"][output]
            if ((expected_store, expected) not in by_key
                    and (expected_store, join_key(expected, DIRECTORY_INDEX)) not in by_key):
                return False
        with tempfile.TemporaryDirectory(prefix="stochastics-checkpoint-") as temporary:
            local = Path(temporary) / "object"
            for (store_name, object_key), entry in by_key.items():
                store = stores[store_name]
                if not store.exists(object_key):
                    return False
                store.download(object_key, local)
                if local.stat().st_size != entry["bytes"] or sha256_file(local) != entry["sha256"]:
                    return False
                if object_key.endswith("/" + DIRECTORY_INDEX):
                    prefix = object_key.rsplit("/", 1)[0]
                    for member in _directory_files(json.loads(local.read_bytes())):
                        recorded = by_key.get((store_name, join_key(prefix, member["path"])))
                        if recorded is None or any(recorded[field] != member[field] for field in ("bytes", "sha256")):
                            return False
    except (ValueError, KeyError, TypeError, AttributeError, ConfigurationError, InputError):
        return False
    return True


def _publication_marker_matches(store: ObjectStore, marker: str, encoded: bytes) -> bool:
    try:
        return store.read_bytes(marker) == encoded
    except (InputError, FileNotFoundError):
        return False


def commit(objects: Iterable[CommitObject], marker_store: ObjectStore, marker: str, key: str,
           identity: Mapping[str, Any], action: str) -> dict[str, Any]:
    """Publish through temporary keys, then verify the marker and final object bytes.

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

    Raises
    ------
    TransientDependencyError
        If another publisher changes the marker or final bytes during publication.
        The caller must retry; this is not a multi-object transaction or a lease.
    """
    objects = list(objects)
    # Duplicate planners share a scientific identity, but must own different staging objects.
    # This publication nonce never enters the run key, marker, or scientific random streams.
    suffix = f".partial-{key[:16]}-{uuid4().hex}"
    entries = []
    try:
        for item in objects:
            item.store.upload(item.local, item.key + suffix)
            entries.append({"data_source": item.data_source, "store": item.store.name, "key": item.key,
                            "bytes": item.local.stat().st_size, "sha256": sha256_file(item.local)})
        marker_store.delete(marker)
        for item in objects:
            item.store.promote(item.key + suffix, item.key)
    except Exception:
        # Clean only this publisher's remote staging. Local verified staging remains resumable.
        # A store outage may also prevent cleanup; never mask the original retry classification.
        for item in objects:
            try:
                item.store.delete(item.key + suffix)
            except Exception:
                pass
        raise
    document = {"contract": CHECKPOINT_CONTRACT, "version": CHECKPOINT_VERSION, "action": action, "run_key": key,
                "identity": dict(identity), "outputs": sorted(entries, key=lambda e: (e["store"], e["key"]))}
    encoded = canonical_json(document)
    marker_store.write_bytes(marker, encoded)
    # Native containers may differ in metadata even for the same scientific run.
    # A competing publisher must not make this call report success for stale hashes.
    # Never delete a conflicting marker: it may belong to a valid later publication.
    if not _publication_marker_matches(marker_store, marker, encoded):
        raise TransientDependencyError("Completion marker changed during publication; retry the run.")
    with tempfile.TemporaryDirectory(prefix="stochastics-publication-") as temporary:
        local = Path(temporary) / "object"
        for item, entry in zip(objects, entries, strict=True):
            try:
                item.store.download(item.key, local)
            except (InputError, FileNotFoundError) as error:
                raise TransientDependencyError("Published output disappeared; retry the run.") from error
            if local.stat().st_size != entry["bytes"] or sha256_file(local) != entry["sha256"]:
                raise TransientDependencyError("Published output changed during publication; retry the run.")
    if not _publication_marker_matches(marker_store, marker, encoded):
        raise TransientDependencyError("Completion marker changed during verification; retry the run.")
    return document
