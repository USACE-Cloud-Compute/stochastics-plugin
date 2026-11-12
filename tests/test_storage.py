"""Store keys, the local store, the SDK store adapter, and data-source resolution."""

from __future__ import annotations

import io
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

    monkeypatch.setattr(storage.os, "replace", denied)
    monkeypatch.setattr(storage.time, "sleep", lambda seconds: None)
    with pytest.raises(PermissionError, match="permanent failure"):
        store.promote("source", "target")
    assert len(calls) == expected_calls
    assert (tmp_path / "source").read_bytes() == b"result"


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
