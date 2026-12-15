"""Object access through the cloud-compute SDK's data stores, and a local-directory twin for tests and local runs.

Every read and write goes through a data store declared in the payload (cc-standards STD-STR-001): the
``S3`` stores the SDK connects (``SdkObjectStore``, which uses the SDK's own ``S3DataStore`` session and the
boto3 client it holds), or, for ``stochastics-plugin run-local`` and the tests, ``LocalDirectoryStore``, which
maps every store key below one local directory per store. Keys are the SDK's full paths, ``params["root"]`` joined
to a data source path; ``join_key`` builds them from validated components (STD-STR-005), and every key is
checked for traversal before use (STD-SEC-020).

``DataSourceResolver`` finds a data source by name, first among the action's own data sources, then among the
payload's, and returns the store that holds it.

Every S3 operation of ``SdkObjectStore`` is retried on a transient failure: a connection reset, a timeout or a
throttle, whatever ``stochastics_plugin.exit_codes.classify`` finds retryable (exit code 4). It is tried at most
``STORE_ATTEMPTS`` times, with a jittered exponential backoff from ``STORE_BACKOFF_SECONDS``. Any other failure
(an absent object, a denied request, a configuration error) is raised at once, and a failure still transient after
the last attempt is raised as it is, so the run exits with code 4 and the platform may retry it. Each retry is logged.
A termination request (SIGTERM or SIGINT) is never retried.
"""

from __future__ import annotations

import errno
import logging
import os
import random
import shutil
import time
from collections.abc import Callable, Iterable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Protocol
from uuid import uuid4

from stochastics_plugin.errors import ConfigurationError, InputError

__all__ = [
    "STORE_ATTEMPTS",
    "STORE_BACKOFF_SECONDS",
    "DataSourceResolver",
    "LocalDirectoryStore",
    "ObjectStore",
    "ResolvedSource",
    "SdkObjectStore",
    "check_key",
    "join_key",
    "local_store_factory",
    "posix_relative",
    "probe_missing_object",
    "sdk_store_factory",
]


log = logging.getLogger(__name__)

STORE_ATTEMPTS = 4
"""How many times an S3 operation is tried before its transient failure is raised."""

STORE_BACKOFF_SECONDS = 1.0
"""The base of the jittered exponential backoff between attempts: attempt ``k`` waits up to ``base * 2**k`` seconds."""

_sleep = time.sleep
"""The wait between attempts (tests replace it)."""


def _retrying(operation: Callable[[], Any], store: str, what: str) -> Any:
    """Run a store operation, retrying a transient failure with a jittered exponential backoff."""
    from stochastics_plugin.errors import TerminationRequested
    from stochastics_plugin.exit_codes import ExitCode, classify

    for attempt in range(1, STORE_ATTEMPTS + 1):
        try:
            return operation()
        except (KeyboardInterrupt, TerminationRequested):
            raise  # the platform asked the run to stop: never retried
        except Exception as error:
            if attempt == STORE_ATTEMPTS or classify(error).code != ExitCode.TRANSIENT:
                raise
            delay = random.uniform(0.0, STORE_BACKOFF_SECONDS * 2 ** (attempt - 1))
            log.warning("store %s: %s failed transiently (attempt %d of %d, %s); retrying in %.2f s", store, what,
                        attempt, STORE_ATTEMPTS, type(error).__name__, delay)
            _sleep(delay)
    raise AssertionError("unreachable")


_WINDOWS = os.name == "nt"
"""Whether the local store runs on Windows, where a file being replaced refuses other opens for an instant."""


def _sharing_conflict(error: PermissionError) -> bool:
    """Whether a permission error is Windows refusing a file another thread is replacing or reading.

    ``os.replace`` (``MoveFileExW``) reports it as winerror 5, 32 or 33; an open through the C runtime (``open``,
    ``Path.read_bytes``, ``shutil.copyfile``) as errno 13 with no winerror. Never on POSIX.
    """
    if not _WINDOWS:
        return False
    winerror = getattr(error, "winerror", None)
    return winerror in (5, 32, 33) or (winerror is None and error.errno == errno.EACCES)


def _sharing_retried(operation: Callable[[], Any]) -> Any:
    """Run a local file operation, retrying Windows sharing conflicts for at most 150 ms.

    Permanent permission errors still escape after the fifth attempt; other errors, and every POSIX error, escape at
    once.
    """
    for attempt in range(5):
        try:
            return operation()
        except PermissionError as error:
            if not _sharing_conflict(error) or attempt == 4:
                raise
            time.sleep(0.01 * 2**attempt)
    raise AssertionError("unreachable")


def _replace_local(source: Path, target: Path) -> None:
    """Replace atomically, allowing bounded Windows reader sharing conflicts (``_sharing_retried``).

    A concurrent checkpoint validator can briefly have the destination open, and Windows refuses replacement in that
    interval.
    """
    _sharing_retried(lambda: os.replace(source, target))


def _read_local(path: Path) -> bytes | None:
    """Read a local object, waiting out a concurrent replacement; None when it was deleted before the open."""
    try:
        return _sharing_retried(path.read_bytes)
    except FileNotFoundError:
        return None


def check_key(key: str) -> str:
    """Return a store key without its leading slash, refusing traversal, empty parts and control characters.

    Parameters
    ----------
    key : str
        A store key.

    Returns
    -------
    str
        The key without leading or trailing slashes.

    Raises
    ------
    ConfigurationError
        If the key is empty, holds a NUL or another control character, a backslash, or a ``.`` or ``..`` part.
    """
    if not isinstance(key, str) or not key.strip("/"):
        raise ConfigurationError(f"A store path is empty: {key!r}.")
    if any(ord(c) < 32 for c in key) or "\\" in key:
        raise ConfigurationError(f"A store path holds a control character or a backslash: {key!r}.")
    parts = key.strip("/").split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ConfigurationError(f"A store path must not hold empty, '.' or '..' parts: {key!r}.")
    return "/".join(parts)


def join_key(*parts: str) -> str:
    """Join key components with ``/`` and check the result (``check_key``).

    Parameters
    ----------
    *parts : str
        The key components; their leading and trailing slashes are dropped, and empty components are skipped.

    Returns
    -------
    str
        The joined key.

    Raises
    ------
    ConfigurationError
        If the joined key fails ``check_key``.
    """
    return check_key("/".join(part.strip("/") for part in parts if part.strip("/")))


class ObjectStore(Protocol):
    """The object operations the plugin needs from a data store.

    Attributes
    ----------
    name : str
        The data store name, as the payload declares it.
    """

    name: str

    def full_key(self, relative: str) -> str:
        """Return the store key of a data-source path.

        Parameters
        ----------
        relative : str
            A data-source path.

        Returns
        -------
        str
            The data-source path below the store's root, checked by ``check_key``.
        """

    def exists(self, key: str) -> bool:
        """Return whether an object exists.

        Parameters
        ----------
        key : str
            The store key of the object.

        Returns
        -------
        bool
            True when the object exists.
        """

    def download(self, key: str, local: Path) -> None:
        """Copy an object to a local file.

        Parameters
        ----------
        key : str
            The store key of the object.
        local : pathlib.Path
            The local file to write; its parent directories are created.

        Raises
        ------
        InputError
            When the object is absent.
        """

    def read_bytes(self, key: str) -> bytes | None:
        """Return an object's bytes, or None when it is absent.

        Parameters
        ----------
        key : str
            The store key of the object.

        Returns
        -------
        bytes or None
            The object's content, or None when it is absent.
        """

    def upload(self, local: Path, key: str) -> None:
        """Write a local file to an object.

        Parameters
        ----------
        local : pathlib.Path
            The local file to read.
        key : str
            The store key of the object.
        """

    def write_bytes(self, key: str, data: bytes) -> None:
        """Write bytes to an object.

        Parameters
        ----------
        key : str
            The store key of the object.
        data : bytes
            The object's content.
        """

    def promote(self, source: str, target: str) -> None:
        """Move an object to its final key, replacing the target (atomic where the store allows).

        Parameters
        ----------
        source : str
            The store key of the object to move (a temporary key).
        target : str
            The final store key; an object already there is replaced.
        """

    def delete(self, key: str) -> None:
        """Remove an object if it exists.

        Parameters
        ----------
        key : str
            The store key of the object.
        """


class LocalDirectoryStore:
    """A data store held in a local directory: key ``a/b/c`` is the file ``<root>/a/b/c``.

    Parameters
    ----------
    name : str
        The data store name.
    root : pathlib.Path
        The directory that holds the store's objects.
    key_root : str
        The store's ``params["root"]``, prefixed to every data-source path as the SDK does.
    """

    def __init__(self, name: str, root: Path, key_root: str = "") -> None:
        self.name = name
        self.root = Path(root)
        self.key_root = key_root

    def full_key(self, relative: str) -> str:
        """Return the store key of a data-source path.

        Parameters
        ----------
        relative : str
            A data-source path.

        Returns
        -------
        str
            The data-source path below the store's root, checked by ``check_key``.
        """
        return join_key(self.key_root, relative)

    def _path(self, key: str) -> Path:
        path = (self.root / check_key(key)).resolve()
        root = self.root.resolve()
        if path != root and root not in path.parents:
            raise ConfigurationError(f"Store path {key!r} leaves the store root.")
        return path

    def exists(self, key: str) -> bool:
        """Return whether an object exists.

        Parameters
        ----------
        key : str
            The store key of the object.

        Returns
        -------
        bool
            True when the object exists.
        """
        return self._path(key).is_file()

    def download(self, key: str, local: Path) -> None:
        """Copy an object to a local file.

        Parameters
        ----------
        key : str
            The store key of the object.
        local : pathlib.Path
            The local file to write; its parent directories are created.

        Raises
        ------
        InputError
            When the object is absent.
        """
        source = self._path(key)
        if not source.is_file():
            raise InputError(f"Object {key!r} is absent from store {self.name!r}.")
        local.parent.mkdir(parents=True, exist_ok=True)
        _sharing_retried(lambda: shutil.copyfile(source, local))

    def read_bytes(self, key: str) -> bytes | None:
        """Return an object's bytes, or None when it is absent.

        Parameters
        ----------
        key : str
            The store key of the object.

        Returns
        -------
        bytes or None
            The object's content, or None when it is absent.
        """
        path = self._path(key)
        return _read_local(path) if path.is_file() else None

    def upload(self, local: Path, key: str) -> None:
        """Write a local file to an object.

        Parameters
        ----------
        local : pathlib.Path
            The local file to read.
        key : str
            The store key of the object.
        """
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".upload-" + uuid4().hex)
        try:
            shutil.copyfile(local, partial)
            _replace_local(partial, target)
        finally:
            with suppress(OSError):
                partial.unlink(missing_ok=True)

    def write_bytes(self, key: str, data: bytes) -> None:
        """Write bytes to an object.

        Parameters
        ----------
        key : str
            The store key of the object.
        data : bytes
            The object's content.
        """
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".upload-" + uuid4().hex)
        try:
            partial.write_bytes(data)
            _replace_local(partial, target)
        finally:
            with suppress(OSError):
                partial.unlink(missing_ok=True)

    def promote(self, source: str, target: str) -> None:
        """Move an object to its final key, replacing the target (atomic where the store allows).

        Parameters
        ----------
        source : str
            The store key of the object to move (a temporary key).
        target : str
            The final store key; an object already there is replaced.
        """
        destination = self._path(target)
        destination.parent.mkdir(parents=True, exist_ok=True)
        _replace_local(self._path(source), destination)

    def delete(self, key: str) -> None:
        """Remove an object if it exists.

        Parameters
        ----------
        key : str
            The store key of the object.
        """
        path = self._path(key)
        path.unlink(missing_ok=True)


def _is_absent(error: BaseException) -> bool:
    """Whether a botocore error reports a missing object."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return False
    code = str(response.get("Error", {}).get("Code", ""))
    return code in ("NoSuchKey", "404", "NotFound")


def _is_denied(error: BaseException) -> bool:
    """Whether a botocore error is S3's 403 AccessDenied."""
    response = getattr(error, "response", None)
    if not isinstance(response, dict):
        return False
    code = str(response.get("Error", {}).get("Code", ""))
    status = response.get("ResponseMetadata", {}).get("HTTPStatusCode")
    return code in ("AccessDenied", "403", "Forbidden") or status == 403


def _denied(store: str, key: str, error: BaseException) -> ConfigurationError:
    """The configuration error of a 403 on a read, naming each cause S3 does not tell apart."""
    return ConfigurationError(
        f"Store {store!r} denied access to {key!r} (403 AccessDenied). Either the role lacks s3:ListBucket on the "
        "bucket (S3 then answers 403 instead of 404 for a missing key, so a missing object cannot be told from a "
        "refused one; grant it besides s3:GetObject, s3:PutObject and s3:DeleteObject), or the credentials are "
        "invalid or expired, or a KMS key policy or bucket policy denies the access "
        "(stochastics-plugin --self-check probes the store).")


def probe_missing_object(store: Any, prefix: str = "") -> str:
    """Check that a store reports a missing object as absent (S3 answers 404, not 403 AccessDenied).

    Parameters
    ----------
    store : ObjectStore
        The store to probe.
    prefix : str, optional
        A key prefix below which the probe key is made up (the store root, for example).

    Returns
    -------
    str
        The probe key, which was found absent.

    Raises
    ------
    ConfigurationError
        If the store refuses the probe (403: no ``s3:ListBucket``, invalid or expired credentials, or a denying
        policy) or reports the made-up key as
        present.
    """
    key = join_key(*(part for part in (prefix, ".stochastics-plugin-probe", uuid4().hex) if part))
    if store.exists(key):
        raise ConfigurationError(f"Store {store.name!r} reports the made-up key {key!r} as present.")
    return key


class SdkObjectStore:
    """A data store connected by the cloud-compute SDK (``store_type`` ``S3``).

    Parameters
    ----------
    data_store : cc.datastore.DataStore
        The SDK data store; ``PluginManager`` has connected its session (``cc.datastore_s3.S3DataStore``).
    """

    def __init__(self, data_store: Any) -> None:
        self.name = data_store.name
        self._data_store = data_store
        session = getattr(data_store, "_session", None)
        if session is None or not hasattr(session, "filestore"):
            raise ConfigurationError(f"Data store {self.name!r} (type {data_store.store_type!r}) is not connected; "
                                     "the plugin reads and writes S3 stores only.")
        self._session = session

    def full_key(self, relative: str) -> str:
        """Return the store key of a data-source path.

        Parameters
        ----------
        relative : str
            A data-source path.

        Returns
        -------
        str
            The data-source path below the store's root, checked by ``check_key``.
        """
        return check_key(self._data_store.full_path(check_key(relative)))

    def exists(self, key: str) -> bool:
        """Return whether an object exists.

        Parameters
        ----------
        key : str
            The store key of the object.

        Returns
        -------
        bool
            True when the object exists.
        """
        try:
            _retrying(lambda: self._session.filestore.get_object_info(check_key(key)).size(), self.name,
                      f"exists {key}")
        except Exception as error:  # botocore.exceptions.ClientError
            if _is_absent(error):
                return False
            if _is_denied(error):
                raise _denied(self.name, key, error) from error
            raise
        return True

    def download(self, key: str, local: Path) -> None:
        """Copy an object to a local file.

        Parameters
        ----------
        key : str
            The store key of the object.
        local : pathlib.Path
            The local file to write; its parent directories are created.

        Raises
        ------
        InputError
            When the object is absent.
        """
        local.parent.mkdir(parents=True, exist_ok=True)

        def fetch() -> None:
            body = self._session.get(check_key(key), None)
            with open(local, "wb") as handle:  # rewritten whole on every attempt
                shutil.copyfileobj(body, handle)

        try:
            _retrying(fetch, self.name, f"download {key}")
        except Exception as error:
            if _is_absent(error):
                raise InputError(f"Object {key!r} is absent from store {self.name!r}.") from error
            if _is_denied(error):
                raise _denied(self.name, key, error) from error
            raise

    def read_bytes(self, key: str) -> bytes | None:
        """Return an object's bytes, or None when it is absent.

        Parameters
        ----------
        key : str
            The store key of the object.

        Returns
        -------
        bytes or None
            The object's content, or None when it is absent.
        """
        try:
            return _retrying(lambda: self._session.get(check_key(key), None).read(), self.name, f"read {key}")
        except Exception as error:
            if _is_absent(error):
                return None
            if _is_denied(error):
                raise _denied(self.name, key, error) from error
            raise

    def upload(self, local: Path, key: str) -> None:
        """Write a local file to an object.

        Parameters
        ----------
        local : pathlib.Path
            The local file to read.
        key : str
            The store key of the object.
        """
        def put() -> None:
            with open(local, "rb") as handle:  # reopened on every attempt
                self._session.put(handle, check_key(key), None)

        _retrying(put, self.name, f"upload {key}")

    def write_bytes(self, key: str, data: bytes) -> None:
        """Write bytes to an object.

        Parameters
        ----------
        key : str
            The store key of the object.
        data : bytes
            The object's content.
        """
        import io

        _retrying(lambda: self._session.put(io.BytesIO(data), check_key(key), None), self.name, f"write {key}")

    def promote(self, source: str, target: str) -> None:
        """Move an object to its final key, replacing the target (atomic where the store allows).

        Parameters
        ----------
        source : str
            The store key of the object to move (a temporary key).
        target : str
            The final store key; an object already there is replaced.
        """
        filestore = self._session.filestore
        source_key, target_key = check_key(source), check_key(target)
        # boto3's managed copy: one CopyObject below its multipart threshold, a multipart UploadPartCopy above
        # it, so an object larger than CopyObject's 5 GB limit (a DSS or NetCDF archive, a chunk cache store)
        # is promoted too.
        _retrying(lambda: filestore.client.copy(CopySource={"Bucket": filestore.bucket, "Key": source_key},
                                                Bucket=filestore.bucket, Key=target_key), self.name,
                  f"copy {source_key} to {target_key}")
        _retrying(lambda: filestore.client.delete_object(Bucket=filestore.bucket, Key=source_key), self.name,
                  f"delete {source_key}")

    def delete(self, key: str) -> None:
        """Remove an object if it exists.

        Parameters
        ----------
        key : str
            The store key of the object.
        """
        filestore = self._session.filestore
        _retrying(lambda: filestore.client.delete_object(Bucket=filestore.bucket, Key=check_key(key)), self.name,
                  f"delete {key}")


def _sources(value: Any) -> list[Any]:
    """Return a data-source or store list from an SDK object field (None or a stray default become empty)."""
    return list(value) if isinstance(value, (list, tuple)) else []


@dataclass(frozen=True)
class ResolvedSource:
    """A data source with the store that holds it.

    Parameters
    ----------
    name : str
        The data source name.
    paths : dict
        Path key to data-source path.
    store : ObjectStore
        The store.
    """

    name: str
    paths: dict[str, str]
    store: ObjectStore

    def key(self, path_key: str) -> str:
        """Return the store key of one path of the data source.

        Parameters
        ----------
        path_key : str
            The path key (``default``, or a named path of the data source).

        Returns
        -------
        str
            The store key of that path.

        Raises
        ------
        ConfigurationError
            If the data source has no such path.
        """
        try:
            relative = self.paths[path_key]
        except KeyError:
            raise ConfigurationError(f"Data source {self.name!r} has no path {path_key!r}.",
                                     data_source=self.name) from None
        return self.store.full_key(relative)


class DataSourceResolver:
    """Find an action's data sources and their stores.

    Parameters
    ----------
    payload : cc.plugin_manager.Payload
        The payload.
    action : cc.plugin_manager.Action
        The action being run.
    store_factory : callable
        Builds an ``ObjectStore`` from an SDK ``DataStore``.
    """

    def __init__(self, payload: Any, action: Any, store_factory: Any) -> None:
        self._payload = payload
        self._action = action
        self._factory = store_factory
        self._stores: dict[str, ObjectStore] = {}

    def _data_stores(self) -> Iterable[Any]:
        yield from _sources(getattr(self._action, "stores", None))
        yield from _sources(getattr(self._payload, "stores", None))

    def store(self, name: str) -> ObjectStore:
        """Return the object store of a data store name.

        Parameters
        ----------
        name : str
            The data store name; the action's stores are searched before the payload's.

        Returns
        -------
        ObjectStore
            The store, built once per name by the store factory.

        Raises
        ------
        ConfigurationError
            If no data store of that name is declared.
        """
        if name not in self._stores:
            for data_store in self._data_stores():
                if data_store.name == name:
                    self._stores[name] = self._factory(data_store)
                    break
            else:
                raise ConfigurationError(f"No data store named {name!r} is declared.")
        return self._stores[name]

    def declared(self, kind: str) -> dict[str, dict[str, str]]:
        """Return every declared data source of a kind: name to paths.

        The action's own data sources shadow the payload's of the same name.

        Parameters
        ----------
        kind : str
            ``"inputs"`` or ``"outputs"``.

        Returns
        -------
        dict
            Data source name to its path key to data-source path mapping.
        """
        found: dict[str, dict[str, str]] = {}
        for owner in (self._payload, self._action):
            for source in _sources(getattr(owner, kind, None)):
                found[source.name] = dict(source.paths or {})
        return found

    def action_declared(self, kind: str) -> list[str]:
        """Return the names of the data sources of a kind the action itself declares (not the payload's).

        Parameters
        ----------
        kind : str
            ``"inputs"`` or ``"outputs"``.

        Returns
        -------
        list of str
            The action-level data source names, in declaration order.
        """
        return [source.name for source in _sources(getattr(self._action, kind, None))]

    def resolve(self, kind: str, name: str) -> ResolvedSource:
        """Return one data source of a kind with its store.

        Parameters
        ----------
        kind : str
            ``"inputs"`` or ``"outputs"``.
        name : str
            The data source name; the action's data sources are searched before the payload's.

        Returns
        -------
        ResolvedSource
            The data source's paths and the store that holds them.

        Raises
        ------
        ConfigurationError
            If no data source of that kind and name is declared.
        """
        candidates: Sequence[Any] = (_sources(getattr(self._action, kind, None))
                                     + _sources(getattr(self._payload, kind, None)))
        for source in candidates:
            if source.name == name:
                return ResolvedSource(name, dict(source.paths or {}), self.store(source.store_name))
        raise ConfigurationError(f"No {kind[:-1]} data source named {name!r} is declared.", data_source=name)


def sdk_store_factory(data_store: Any) -> ObjectStore:
    """Build the object store of an SDK data store connected by ``PluginManager``.

    Parameters
    ----------
    data_store : cc.datastore.DataStore
        The SDK data store.

    Returns
    -------
    ObjectStore
        A ``SdkObjectStore`` over it.

    Raises
    ------
    ConfigurationError
        If the store is not an ``S3`` store.
    """
    if str(data_store.store_type).upper() != "S3":
        raise ConfigurationError(f"Data store {data_store.name!r} has type {data_store.store_type!r}; the plugin "
                                 "supports S3 stores.")
    return SdkObjectStore(data_store)


def local_store_factory(root: Path) -> Any:
    """Return a factory that maps every SDK data store to ``<root>/<store name>``.

    Parameters
    ----------
    root : pathlib.Path
        The directory that holds one subdirectory per data store.

    Returns
    -------
    callable
        ``factory(data_store)``, returning a ``LocalDirectoryStore`` whose key root is the store's
        ``params["root"]``.
    """

    def factory(data_store: Any) -> ObjectStore:
        params = data_store.params or {}
        key_root = str(params.get("root", ""))
        return LocalDirectoryStore(data_store.name, Path(root) / data_store.name, key_root)

    return factory


def posix_relative(path: Path, root: Path) -> str:
    """Return a file's path below ``root`` with forward slashes.

    Parameters
    ----------
    path : pathlib.Path
        A file below ``root``.
    root : pathlib.Path
        The directory the path is relative to.

    Returns
    -------
    str
        The relative path with ``/`` separators.
    """
    return PurePosixPath(*path.relative_to(root).parts).as_posix()
