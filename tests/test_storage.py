"""Store keys, the local store, the SDK store adapter, and data-source resolution."""

from __future__ import annotations

import errno
import io
import os
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from botocore.exceptions import ClientError

from stochastics_plugin import storage
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.storage import (
    DataSourceResolver,
    LocalDirectoryStore,
    SdkObjectStore,
    check_key,
    join_key,
    local_store_factory,
)


@pytest.mark.parametrize("key", ["", "/", "a/../b", "a/./b", "a//b", "a\\b", "a\x00b", "../etc/passwd"])
def test_unsafe_keys_are_refused(key: str) -> None:
    with pytest.raises(ConfigurationError):
        check_key(key)


def test_keys_are_joined_with_one_separator() -> None:
    joined = join_key("/model-library/study/", "/scenario", "out/file.json")
    assert joined == "model-library/study/scenario/out/file.json"
    assert check_key("/a/b") == "a/b"


def test_local_store_round_trip_and_promote(tmp_path: Path) -> None:
    store = LocalDirectoryStore("FFRD", tmp_path / "FFRD", "/model-library/study")
    key = store.full_key("out/a.txt")
    assert key == "model-library/study/out/a.txt"
    assert not store.exists(key) and store.read_bytes(key) is None
    store.write_bytes(key + ".partial", b"data")
    store.promote(key + ".partial", key)
    assert store.read_bytes(key) == b"data" and not store.exists(key + ".partial")
    store.download(key, tmp_path / "copy.txt")
    assert (tmp_path / "copy.txt").read_bytes() == b"data"
    store.delete(key)
    with pytest.raises(InputError):
        store.download(key, tmp_path / "copy.txt")


@pytest.mark.parametrize("winerror", [5, 32, 33])
def test_local_replace_retries_windows_reader_conflict(tmp_path: Path, monkeypatch, winerror: int) -> None:
    store = LocalDirectoryStore("test", tmp_path)
    (tmp_path / "source").write_bytes(b"result")
    replace = storage.os.replace
    calls = []

    def transient(source, target):
        calls.append((source, target))
        if len(calls) == 1:
            error = PermissionError("concurrent reader")
            error.winerror = winerror
            raise error
        replace(source, target)

    monkeypatch.setattr(storage, "_WINDOWS", True)
    monkeypatch.setattr(storage.os, "replace", transient)
    store.promote("source", "target")
    assert len(calls) == 2
    assert store.read_bytes("target") == b"result"


@pytest.mark.parametrize("winerror, expected_calls", [(5, 5), (None, 1)])
def test_local_replace_permission_failure_is_bounded(tmp_path: Path, monkeypatch, winerror, expected_calls) -> None:
    store = LocalDirectoryStore("test", tmp_path)
    (tmp_path / "source").write_bytes(b"result")
    calls = []
    error = PermissionError("permanent failure")
    if winerror is not None:
        error.winerror = winerror

    def denied(source, target):
        calls.append((source, target))
        raise error

    monkeypatch.setattr(storage, "_WINDOWS", True)
    monkeypatch.setattr(storage.os, "replace", denied)
    monkeypatch.setattr(storage.time, "sleep", lambda seconds: None)
    with pytest.raises(PermissionError, match="permanent failure"):
        store.promote("source", "target")
    assert len(calls) == expected_calls
    assert (tmp_path / "source").read_bytes() == b"result"


def _sharing_error() -> PermissionError:
    """The error a Windows open raises while another thread replaces the file: errno 13 and no winerror."""
    return PermissionError(errno.EACCES, "Permission denied")


@pytest.mark.parametrize("operation", ["read_bytes", "download"])
def test_local_reads_retry_a_windows_sharing_conflict(tmp_path: Path, monkeypatch, operation: str) -> None:
    # A concurrent publisher replacing the object holds it for an instant, and the C runtime's open refuses it with
    # errno 13 and no winerror (the plugin suite's test_same_run_concurrent_publishers_do_not_share_temporary_objects
    # failed on it once).
    store = LocalDirectoryStore("test", tmp_path / "store")
    store.write_bytes("target", b"result")
    calls = []
    real = {"read_bytes": Path.read_bytes, "download": storage.shutil.copyfile}[operation]

    def transient(*arguments):
        calls.append(arguments)
        if len(calls) == 1:
            raise _sharing_error()
        return real(*arguments)

    monkeypatch.setattr(storage, "_WINDOWS", True)
    monkeypatch.setattr(storage.time, "sleep", lambda seconds: None)
    if operation == "read_bytes":
        monkeypatch.setattr(storage.Path, "read_bytes", transient)
        assert store.read_bytes("target") == b"result"
    else:
        monkeypatch.setattr(storage.shutil, "copyfile", transient)
        store.download("target", tmp_path / "copy")
        assert (tmp_path / "copy").read_bytes() == b"result"
    assert len(calls) == 2


@pytest.mark.parametrize("windows, error, expected_calls", [
    (True, _sharing_error(), 5),
    (False, _sharing_error(), 1),
    (True, PermissionError(errno.EPERM, "Operation not permitted"), 1),
])
def test_local_read_permission_failure_is_bounded(tmp_path: Path, monkeypatch, windows, error, expected_calls) -> None:
    store = LocalDirectoryStore("test", tmp_path)
    (tmp_path / "target").write_bytes(b"result")
    calls = []

    def denied(path):
        calls.append(path)
        raise error

    monkeypatch.setattr(storage, "_WINDOWS", windows)
    monkeypatch.setattr(storage.Path, "read_bytes", denied)
    monkeypatch.setattr(storage.time, "sleep", lambda seconds: None)
    with pytest.raises(PermissionError):
        store.read_bytes("target")
    assert len(calls) == expected_calls


def test_an_object_deleted_before_its_read_is_absent(tmp_path: Path, monkeypatch) -> None:
    # Another publisher can delete a marker between the existence check and the open.
    store = LocalDirectoryStore("test", tmp_path)
    (tmp_path / "target").write_bytes(b"result")

    def gone(path):
        raise FileNotFoundError(errno.ENOENT, "No such file", str(path))

    monkeypatch.setattr(storage.Path, "read_bytes", gone)
    assert store.read_bytes("target") is None


@pytest.mark.skipif(os.name != "nt", reason="the sharing conflict is a Windows behavior")
def test_reads_during_concurrent_replacements_never_fail(tmp_path: Path) -> None:
    # Real threads: two publishers replace one object while two readers read it, for one second.
    store = LocalDirectoryStore("test", tmp_path)
    store.write_bytes("k", b"0" * 4096)
    stop = threading.Event()
    failures: list[BaseException] = []

    def publish(mark: bytes) -> None:
        while not stop.is_set():
            try:
                store.write_bytes("k", mark * 4096)
            except PermissionError:
                pass  # the writer's own bound; this test is about the readers

    def read() -> None:
        while not stop.is_set():
            try:
                data = store.read_bytes("k")
                assert data is not None and len(data) == 4096
            except BaseException as error:  # noqa: BLE001 - every reader failure is the finding
                failures.append(error)

    threads = [threading.Thread(target=publish, args=(m,)) for m in (b"a", b"b")]
    threads += [threading.Thread(target=read) for _ in range(2)]
    for thread in threads:
        thread.start()
    time.sleep(1.0)
    stop.set()
    for thread in threads:
        thread.join()
    assert failures == []


@pytest.mark.parametrize("operation", ["upload", "write_bytes"])
def test_local_failed_publication_cleans_its_staging_file(tmp_path: Path, monkeypatch, operation) -> None:
    store = LocalDirectoryStore("test", tmp_path / "store")
    source = tmp_path / "source"
    source.write_bytes(b"data")
    store.write_bytes("target", b"old")

    def denied(source, target):
        raise PermissionError("permanent failure")

    monkeypatch.setattr(storage.os, "replace", denied)
    with pytest.raises(PermissionError, match="permanent failure"):
        if operation == "upload":
            store.upload(source, "target")
        else:
            store.write_bytes("target", b"new")
    assert sorted(p.name for p in (tmp_path / "store").iterdir()) == ["target"]
    assert store.read_bytes("target") == b"old"


class _Body(io.BytesIO):
    pass


class _FakeFilestore:
    """The parts of cc.filesapi.S3FileStore the adapter uses, over a dictionary."""

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.bucket = "bucket"
        self.copies: list[str] = []
        self.client = SimpleNamespace(copy_object=self._copy, copy=self._managed_copy, delete_object=self._delete)

    def _missing(self) -> ClientError:
        return ClientError({"Error": {"Code": "NoSuchKey"}, "ResponseMetadata": {"HTTPStatusCode": 404}}, "GetObject")

    def get_object_info(self, path: str):
        if path not in self.objects:
            raise self._missing()
        return SimpleNamespace(size=lambda: len(self.objects[path]))

    def _copy(self, *, Bucket, Key, CopySource):  # noqa: N803 (boto3 keyword names)
        self.objects[Key] = self.objects[CopySource["Key"]]

    def _managed_copy(self, CopySource, Bucket, Key):  # noqa: N803 (boto3's managed transfer copy)
        self.copies.append(Key)
        self.objects[Key] = self.objects[CopySource["Key"]]

    def _delete(self, *, Bucket, Key):  # noqa: N803
        self.objects.pop(Key, None)


class _FakeSession:
    """cc.datastore_s3.S3DataStore over the fake filestore."""

    def __init__(self) -> None:
        self.filestore = _FakeFilestore()

    def get(self, path: str, datapath):
        if path not in self.filestore.objects:
            raise self.filestore._missing()
        return _Body(self.filestore.objects[path])

    def put(self, reader, path: str, datapath) -> None:
        self.filestore.objects[path] = reader.read()


def _data_store() -> SimpleNamespace:
    store = SimpleNamespace(name="FFRD", store_type="S3", params={"root": "/model-library/study"})
    store.full_path = lambda relative: store.params["root"] + "/" + relative
    store._session = _FakeSession()
    return store


def test_sdk_store_uses_the_sdk_session(tmp_path: Path) -> None:
    data_store = _data_store()
    store = SdkObjectStore(data_store)
    key = store.full_key("out/a.bin")
    assert key == "model-library/study/out/a.bin"
    assert not store.exists(key) and store.read_bytes(key) is None
    with pytest.raises(InputError):
        store.download(key, tmp_path / "x")
    (tmp_path / "a.bin").write_bytes(b"abc")
    store.upload(tmp_path / "a.bin", key + ".partial-1")
    store.promote(key + ".partial-1", key)
    assert data_store._session.filestore.objects == {key: b"abc"}
    assert store.exists(key) and store.read_bytes(key) == b"abc"
    store.delete(key)
    assert not store.exists(key)


def test_unconnected_store_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="not connected"):
        SdkObjectStore(SimpleNamespace(name="EVENTS", store_type="TILEDB", _session=None))


def _source(name: str, path: str, store: str = "FFRD") -> SimpleNamespace:
    return SimpleNamespace(name=name, paths={"default": path}, store_name=store)


def test_resolver_prefers_the_action_data_sources(tmp_path: Path) -> None:
    stores = [SimpleNamespace(name="FFRD", store_type="S3", params={"root": "/root"})]
    payload = SimpleNamespace(stores=stores, inputs=[_source("catalog", "payload.catalog")], outputs=[])
    action = SimpleNamespace(stores=[], inputs=[_source("catalog", "action.catalog")], outputs=None)
    resolver = DataSourceResolver(payload, action, local_store_factory(tmp_path))
    assert resolver.declared("inputs") == {"catalog": {"default": "action.catalog"}}
    assert resolver.resolve("inputs", "catalog").key("default") == "root/action.catalog"
    with pytest.raises(ConfigurationError, match="No output data source"):
        resolver.resolve("outputs", "catalog")
    with pytest.raises(ConfigurationError, match="has no path 'other'"):
        resolver.resolve("inputs", "catalog").key("other")
    bad = DataSourceResolver(SimpleNamespace(stores=[], inputs=[_source("c", "x", "NOPE")], outputs=[]),
                             SimpleNamespace(), local_store_factory(tmp_path))
    with pytest.raises(ConfigurationError, match="No data store named 'NOPE'"):
        bad.resolve("inputs", "c")


def test_promote_uses_the_managed_copy(tmp_path: Path) -> None:
    # CopyObject refuses a source above 5 GB; boto3's managed copy switches to a multipart copy above its threshold.
    data_store = _data_store()
    store = SdkObjectStore(data_store)
    key = store.full_key("out/large.dss")
    data_store._session.filestore.objects[key + ".partial-1"] = b"large"
    data_store._session.filestore.client.copy_object = None  # the single-request copy must not be used
    store.promote(key + ".partial-1", key)
    assert data_store._session.filestore.copies == [key]
    assert data_store._session.filestore.objects == {key: b"large"}


class _DeniedSession(_FakeSession):
    """An S3 session whose credentials lack s3:ListBucket: a missing object is answered with 403 AccessDenied."""

    @staticmethod
    def _denied() -> ClientError:
        return ClientError({"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}},
                           "GetObject")

    def __init__(self) -> None:
        super().__init__()
        self.filestore._missing = self._denied


def test_a_403_for_a_missing_object_is_refused_naming_list_bucket(tmp_path: Path) -> None:
    data_store = _data_store()
    data_store._session = _DeniedSession()
    store = SdkObjectStore(data_store)
    key = store.full_key("out/a.bin")
    for read in (lambda: store.exists(key), lambda: store.read_bytes(key),
                 lambda: store.download(key, tmp_path / "x")):
        with pytest.raises(ConfigurationError, match="s3:ListBucket") as caught:
            read()
        assert caught.value.exit_code == 2


def test_the_missing_object_probe_passes_on_404_and_fails_on_403() -> None:
    from stochastics_plugin.storage import probe_missing_object

    assert ".stochastics-plugin-probe/" in probe_missing_object(SdkObjectStore(_data_store()), "root")
    denied = _data_store()
    denied._session = _DeniedSession()
    with pytest.raises(ConfigurationError, match="s3:ListBucket"):
        probe_missing_object(SdkObjectStore(denied), "root")


def test_a_403_names_every_cause_of_a_denied_access(tmp_path: Path) -> None:
    data_store = _data_store()
    data_store._session = _DeniedSession()
    store = SdkObjectStore(data_store)
    with pytest.raises(ConfigurationError) as caught:
        store.exists(store.full_key("out/a.bin"))
    message = str(caught.value)
    assert caught.value.exit_code == 2 and message.startswith("Store 'FFRD' denied access")
    for cause in ("s3:ListBucket", "invalid or expired", "KMS", "bucket policy"):
        assert cause in message


class _Flaky:
    """Raise ``error`` on the first ``failures`` calls of ``method``, then call it."""

    def __init__(self, method, failures: int, error: Exception) -> None:
        self.method, self.failures, self.error, self.calls = method, failures, error, 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        if self.calls <= self.failures:
            raise self.error
        return self.method(*args, **kwargs)


def _transient() -> Exception:
    from botocore.exceptions import EndpointConnectionError

    return EndpointConnectionError(endpoint_url="https://s3.example")


@pytest.fixture
def no_wait(monkeypatch) -> list[float]:
    waits: list[float] = []
    monkeypatch.setattr(storage, "_sleep", waits.append)
    return waits


def test_a_transient_upload_failure_is_retried(tmp_path: Path, no_wait: list[float], caplog) -> None:
    data_store = _data_store()
    session = data_store._session
    session.put = _Flaky(session.put, 2, _transient())
    store = SdkObjectStore(data_store)
    (tmp_path / "a.bin").write_bytes(b"abc")
    with caplog.at_level("WARNING", logger="stochastics_plugin.storage"):
        store.upload(tmp_path / "a.bin", "k/a.bin")
    assert session.filestore.objects == {"k/a.bin": b"abc"}  # the file is reopened, so the whole body is sent
    assert session.put.calls == 3 and len(no_wait) == 2
    assert all(0.0 <= wait <= storage.STORE_BACKOFF_SECONDS * 2 ** k for k, wait in enumerate(no_wait))
    assert sum("failed transiently" in record.message for record in caplog.records) == 2


@pytest.mark.parametrize("operation", ["download", "read", "write", "promote", "delete", "exists"])
def test_every_store_operation_retries(tmp_path: Path, no_wait: list[float], operation: str) -> None:
    data_store = _data_store()
    session = data_store._session
    session.filestore.objects["k/a.bin"] = b"abc"
    store = SdkObjectStore(data_store)
    client = session.filestore.client
    if operation in ("download", "read"):
        session.get = _Flaky(session.get, 1, _transient())
        flaky = session.get
    elif operation == "write":
        session.put = _Flaky(session.put, 1, _transient())
        flaky = session.put
    elif operation == "promote":
        client.copy = flaky = _Flaky(client.copy, 1, _transient())
    elif operation == "delete":
        client.delete_object = flaky = _Flaky(client.delete_object, 1, _transient())
    else:
        session.filestore.get_object_info = flaky = _Flaky(session.filestore.get_object_info, 1, _transient())
    {"download": lambda: store.download("k/a.bin", tmp_path / "x.bin"), "read": lambda: store.read_bytes("k/a.bin"),
     "write": lambda: store.write_bytes("k/b.bin", b"x"), "promote": lambda: store.promote("k/a.bin", "k/c.bin"),
     "delete": lambda: store.delete("k/a.bin"), "exists": lambda: store.exists("k/a.bin")}[operation]()
    assert flaky.calls == 2 and len(no_wait) == 1


def test_a_lasting_transient_failure_ends_the_run_transiently(tmp_path: Path, no_wait: list[float]) -> None:
    from stochastics_plugin.exit_codes import ExitCode, classify

    data_store = _data_store()
    session = data_store._session
    session.put = _Flaky(session.put, 99, _transient())
    (tmp_path / "a.bin").write_bytes(b"abc")
    with pytest.raises(Exception) as raised:
        SdkObjectStore(data_store).upload(tmp_path / "a.bin", "k/a.bin")
    assert classify(raised.value).code == ExitCode.TRANSIENT
    assert session.put.calls == storage.STORE_ATTEMPTS and len(no_wait) == storage.STORE_ATTEMPTS - 1


def test_a_permanent_failure_is_not_retried(tmp_path: Path, no_wait: list[float]) -> None:
    data_store = _data_store()
    session = data_store._session
    denied = ClientError({"Error": {"Code": "AccessDenied"}, "ResponseMetadata": {"HTTPStatusCode": 403}}, "PutObject")
    session.put = _Flaky(session.put, 99, denied)
    with pytest.raises(ClientError):
        SdkObjectStore(data_store).write_bytes("k/a.bin", b"abc")
    assert session.put.calls == 1 and no_wait == []


@pytest.mark.parametrize(("code", "status", "error"), [("NoSuchKey", 404, InputError),
                                                       ("AccessDenied", 403, ConfigurationError)])
@pytest.mark.parametrize("operation", ["download", "read", "exists"])
def test_an_absent_or_denied_object_is_not_retried(tmp_path: Path, no_wait: list[float], code: str, status: int,
                                                   error: type, operation: str) -> None:
    data_store = _data_store()
    session = data_store._session
    failure = ClientError({"Error": {"Code": code}, "ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject")
    session.get = _Flaky(session.get, 99, failure)
    session.filestore.get_object_info = _Flaky(session.filestore.get_object_info, 99, failure)
    store = SdkObjectStore(data_store)
    flaky = session.filestore.get_object_info if operation == "exists" else session.get
    call = {"download": lambda: store.download("k/a.bin", tmp_path / "a.bin"),
            "read": lambda: store.read_bytes("k/a.bin"), "exists": lambda: store.exists("k/a.bin")}[operation]
    if code == "NoSuchKey" and operation != "download":
        assert call() in (None, False)
    else:
        with pytest.raises(error):
            call()
    assert flaky.calls == 1 and no_wait == []


def test_a_termination_is_not_retried(tmp_path: Path, no_wait: list[float]) -> None:
    from stochastics_plugin.errors import TerminationRequested

    data_store = _data_store()
    session = data_store._session
    session.put = _Flaky(session.put, 1, TerminationRequested("SIGTERM"))
    with pytest.raises(TerminationRequested):
        SdkObjectStore(data_store).write_bytes("k/a.bin", b"abc")
    assert session.put.calls == 1 and no_wait == [] and session.filestore.objects == {}
