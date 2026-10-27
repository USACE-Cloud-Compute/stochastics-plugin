"""A retry must repair corrupt outputs and refuse ambiguous directory inputs."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from stochastics_plugin import checkpoint
from stochastics_plugin.errors import ConfigurationError, InputError, TransientDependencyError
from stochastics_plugin.runtime import ActionSpec, run_action
from stochastics_plugin.storage import DataSourceResolver, LocalDirectoryStore, local_store_factory
from tests.test_checkpoint import KEY_ROOT, MARKER, _setup


def test_retry_repairs_same_size_corrupt_output_after_restart(tmp_path: Path) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    first = run()
    store.write_bytes(f"{KEY_ROOT}/out/k.npz", b"prepared:catalog-X")
    second = run(work="restarted-process")
    assert (second.status, counter.calls, second.run_key) == ("computed", 2, first.run_key)
    assert store.read_bytes(f"{KEY_ROOT}/out/k.npz") == b"prepared:catalog-1"
    assert run(work="another-restart").status == "skipped"


@pytest.mark.parametrize("damage", ["empty", "missing", "duplicate", "bad-size", "bad-hash", "version"])
def test_invalid_completion_record_cannot_skip(tmp_path: Path, damage: str) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    run()
    marker = json.loads(store.read_bytes(MARKER))
    if damage == "empty":
        marker["outputs"] = []
    elif damage == "missing":
        marker["outputs"].pop()
    elif damage == "duplicate":
        marker["outputs"].append(marker["outputs"][0])
    elif damage == "bad-size":
        marker["outputs"][0]["bytes"] += 1
    elif damage == "bad-hash":
        marker["outputs"][0]["sha256"] = "0" * 64
    else:
        marker["version"] = "999"
    store.write_bytes(MARKER, checkpoint.canonical_json(marker))
    assert run(work="restart").status == "computed"
    assert counter.calls == 2


@pytest.mark.parametrize("damage", ["duplicate", "version", "not-list", "not-entry", "bad-size", "bad-hash"])
def test_directory_index_refuses_ambiguous_or_malformed_records(tmp_path: Path, damage: str) -> None:
    store = LocalDirectoryStore("test", tmp_path / "store")
    store.write_bytes("directory/a", b"abc")
    entry = {"path": "a", "bytes": 3, "sha256": checkpoint.sha256_bytes(b"abc")}
    index = {"contract": checkpoint.DIRECTORY_INDEX_CONTRACT, "version": "1.0", "files": [entry]}
    if damage == "duplicate":
        index["files"].append(dict(entry))
    elif damage == "version":
        index["version"] = "999"
    elif damage == "not-list":
        index["files"] = "a"
    elif damage == "not-entry":
        index["files"] = [None]
    elif damage == "bad-size":
        entry["bytes"] = -1
    else:
        entry["sha256"] = "not-a-digest"
    store.write_bytes("directory/.files.json", checkpoint.canonical_json(index))
    with pytest.raises(InputError) as caught:
        checkpoint.fetch_directory(store, "directory", tmp_path / "copy", "recipe")
    assert caught.value.exit_code == 3


def test_directory_member_size_is_verified(tmp_path: Path) -> None:
    store = LocalDirectoryStore("test", tmp_path / "store")
    store.write_bytes("directory/a", b"abc")
    index = {"contract": checkpoint.DIRECTORY_INDEX_CONTRACT, "version": "1.0",
             "files": [{"path": "a", "bytes": 4, "sha256": checkpoint.sha256_bytes(b"abc")}]}
    store.write_bytes("directory/.files.json", checkpoint.canonical_json(index))
    with pytest.raises(InputError, match="differs from its index"):
        checkpoint.fetch_directory(store, "directory", tmp_path / "copy", "recipe")


def test_restart_does_not_republish_damaged_staging(tmp_path: Path, monkeypatch) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    original = LocalDirectoryStore.promote

    def interrupted(self, source, target):
        raise TransientDependencyError("publish interrupted")

    monkeypatch.setattr(LocalDirectoryStore, "promote", interrupted)
    with pytest.raises(TransientDependencyError):
        run()
    staged, = (tmp_path / "work").glob("*/staged/prepared/default/k.npz")
    staged.write_bytes(b"prepared:catalog-X")
    monkeypatch.setattr(LocalDirectoryStore, "promote", original)
    assert run().status == "computed"
    assert counter.calls == 2
    assert store.read_bytes(f"{KEY_ROOT}/out/k.npz") == b"prepared:catalog-1"


def test_duplicate_output_destinations_are_refused_before_computation(tmp_path: Path) -> None:
    _, payload, _, counter, run = _setup(tmp_path)
    payload.outputs[0].paths["summary"] = payload.outputs[0].paths["default"]
    with pytest.raises(ConfigurationError, match="output"):
        run()
    assert counter.calls == 0


def test_marker_cannot_substitute_a_different_store(tmp_path: Path) -> None:
    store, payload, _, counter, run = _setup(tmp_path)
    payload.stores.append(SimpleNamespace(name="OTHER", store_type="S3", params={"root": "/" + KEY_ROOT}))
    # A different input already uses this store, so it is in the resolver.
    other = LocalDirectoryStore("OTHER", tmp_path / "stores" / "OTHER")
    other.write_bytes(f"{KEY_ROOT}/in/w.geojson", b"{}")
    payload.inputs[1].store_name = "OTHER"
    run()
    marker = json.loads(store.read_bytes(MARKER))
    entry = marker["outputs"][-1]
    other.write_bytes(entry["key"], store.read_bytes(entry["key"]))
    store.delete(entry["key"])
    entry["store"] = "OTHER"
    store.write_bytes(MARKER, checkpoint.canonical_json(marker))
    assert run(work="restart").status == "computed"
    assert counter.calls == 2


@pytest.mark.parametrize("damage", [None, "data", "index"])
def test_directory_publish_resumes_only_when_staging_is_intact(tmp_path: Path, monkeypatch, damage: str | None) -> None:
    store, payload, action, _, _ = _setup(tmp_path)
    payload.inputs = payload.inputs[:1]
    payload.outputs = [SimpleNamespace(name="catalog_realizations", store_name="FFRD",
                                       paths={"default": "out/realizations"})]
    action.name = action.type = "resample-catalog"
    action.attributes = {"realization_count": 1, "master_seed": 2026}
    calls = []

    def compute(context):
        calls.append(True)
        target = context.output("catalog_realizations") / "nested" / "data.bin"
        target.parent.mkdir()
        target.write_bytes(b"complete directory output")

    def run():
        resolver = DataSourceResolver(payload, action, local_store_factory(tmp_path / "stores"))
        return run_action(ActionSpec("resample-catalog", "directory publication", compute), payload, action,
                          resolver, work_root=tmp_path / "work", environment={}, cgroup_root=tmp_path / "no-cgroup")

    original = LocalDirectoryStore.promote

    def interrupted(self, source, target):
        raise TransientDependencyError("publish interrupted")

    monkeypatch.setattr(LocalDirectoryStore, "promote", interrupted)
    with pytest.raises(TransientDependencyError):
        run()
    staged, = (tmp_path / "work").glob("*/staged/catalog_realizations/default")
    assert (staged / checkpoint.DIRECTORY_INDEX).is_file()
    if damage is not None:
        target = staged / ("nested/data.bin" if damage == "data" else checkpoint.DIRECTORY_INDEX)
        target.write_bytes(b"damaged")
    monkeypatch.setattr(LocalDirectoryStore, "promote", original)
    outcome = run()
    assert outcome.status == ("republished" if damage is None else "computed")
    assert len(calls) == (1 if damage is None else 2)
    checkpoint.fetch_directory(store, f"{KEY_ROOT}/out/realizations", tmp_path / "readback", "catalog_realizations")
    assert (tmp_path / "readback/nested/data.bin").read_bytes() == b"complete directory output"
    assert run().status == "skipped"
