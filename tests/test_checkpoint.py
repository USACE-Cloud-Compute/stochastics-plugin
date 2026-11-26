"""Checkpoint and resume: skip on a complete marker, resume after a partial publish, rerun on a changed input.

The action here is a counting stand-in registered under the ``prepare`` schema, so the runtime's validation,
fetching, keying, commit and marker logic run unchanged without the engine.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from stochastics.identity import sha256_hex

from stochastics_plugin import checkpoint
from stochastics_plugin.errors import InputError, TransientDependencyError
from stochastics_plugin.runtime import ActionSpec, run_action
from stochastics_plugin.storage import DataSourceResolver, LocalDirectoryStore, local_store_factory

KEY_ROOT = "model-library/study"


class Counter:
    """A stand-in for the prepare computation: writes both outputs from its inputs and counts its calls."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, context) -> None:
        self.calls += 1
        catalog = context.input("catalog").read_bytes()
        context.output("prepared").write_bytes(b"prepared:" + catalog)
        context.output("prepared", "summary").write_text(json.dumps({"calls": self.calls}), encoding="utf-8")


def _source(name: str, paths: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(name=name, paths=paths, store_name="FFRD")


def _setup(tmp_path: Path, attributes: dict | None = None):
    stores_root = tmp_path / "stores"
    store = LocalDirectoryStore("FFRD", stores_root / "FFRD", "/" + KEY_ROOT)
    for name, data in (("in/catalog.bin", b"catalog-1"), ("in/w.geojson", b"{}"), ("in/d.geojson", b"{}")):
        store.write_bytes(store.full_key(name), data)
    payload = SimpleNamespace(
        attributes={}, stores=[SimpleNamespace(name="FFRD", store_type="S3", params={"root": "/" + KEY_ROOT})],
        inputs=[_source("catalog", {"default": "in/catalog.bin"}), _source("watershed", {"default": "in/w.geojson"}),
                _source("transposition_domain", {"default": "in/d.geojson"})],
        outputs=[_source("prepared", {"default": "out/k.npz", "summary": "out/summary.json"})])
    action = SimpleNamespace(name="prepare", type="prepare", attributes=dict(attributes or {}), stores=[], inputs=[],
                             outputs=[])
    counter = Counter()
    spec = ActionSpec("prepare", "counting stand-in", counter)

    def run(work: str = "work", **kwargs):
        resolver = DataSourceResolver(payload, action, local_store_factory(stores_root))
        return run_action(spec, payload, action, resolver, work_root=tmp_path / work, environment={},
                          cgroup_root=tmp_path / "no-cgroup", **kwargs)

    return store, payload, action, counter, run


MARKER = f"{KEY_ROOT}/out/k.npz.checkpoint.json"


def test_complete_outputs_are_skipped(tmp_path: Path) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    first = run()
    assert (first.status, counter.calls) == ("computed", 1)
    marker = json.loads(store.read_bytes(MARKER))
    assert marker["contract"] == checkpoint.CHECKPOINT_CONTRACT and marker["run_key"] == first.run_key
    assert [e["key"] for e in marker["outputs"]] == [f"{KEY_ROOT}/out/k.npz", f"{KEY_ROOT}/out/summary.json"]
    assert marker["outputs"][0]["sha256"] == sha256_hex(b"prepared:catalog-1")
    second = run()
    assert (second.status, second.run_key, counter.calls) == ("skipped", first.run_key, 1)
    assert not list((tmp_path / "work").iterdir())  # successful runs leave no work directory


def test_a_changed_input_reruns_and_replaces_the_outputs(tmp_path: Path) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    first = run()
    store.write_bytes(store.full_key("in/catalog.bin"), b"catalog-2")
    second = run()
    assert (second.status, counter.calls) == ("computed", 2) and second.run_key != first.run_key
    assert store.read_bytes(f"{KEY_ROOT}/out/k.npz") == b"prepared:catalog-2"
    assert json.loads(store.read_bytes(MARKER))["run_key"] == second.run_key


def test_a_changed_attribute_reruns(tmp_path: Path) -> None:
    _, _, action, counter, run = _setup(tmp_path)
    first = run()
    action.attributes["coverage_tolerance"] = "0.001"
    second = run()
    assert counter.calls == 2 and second.run_key != first.run_key
    assert second.marker["identity"]["attributes"]["coverage_tolerance"] == 0.001


def test_resume_after_a_failed_publish_reuses_the_staged_outputs(tmp_path: Path, monkeypatch) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    original = LocalDirectoryStore.promote
    calls = {"n": 0}

    def flaky(self, source: str, target: str) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise TransientDependencyError("store throttled")
        original(self, source, target)

    monkeypatch.setattr(LocalDirectoryStore, "promote", flaky)
    with pytest.raises(TransientDependencyError):
        run()
    assert counter.calls == 1 and store.read_bytes(MARKER) is None  # one object promoted, no marker
    monkeypatch.setattr(LocalDirectoryStore, "promote", original)
    resumed = run()
    assert (resumed.status, counter.calls) == ("republished", 1)
    assert json.loads(store.read_bytes(MARKER))["run_key"] == resumed.run_key
    leftovers = [p.name for p in (tmp_path / "stores").rglob("*") if ".partial-" in p.name]
    assert leftovers == []
    assert run().status == "skipped"


def test_partial_remote_outputs_without_a_marker_are_recomputed(tmp_path: Path) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    store.write_bytes(f"{KEY_ROOT}/out/k.npz", b"stale partial output")
    outcome = run(work="fresh")
    assert (outcome.status, counter.calls) == ("computed", 1)
    assert store.read_bytes(f"{KEY_ROOT}/out/k.npz") == b"prepared:catalog-1"


def test_a_marker_with_a_missing_object_reruns(tmp_path: Path) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    run()
    store.delete(f"{KEY_ROOT}/out/summary.json")
    assert run().status == "computed" and counter.calls == 2


def test_a_stale_marker_is_removed_before_promotion(tmp_path: Path, monkeypatch) -> None:
    store, _, _, _, run = _setup(tmp_path)
    run()
    store.write_bytes(store.full_key("in/catalog.bin"), b"catalog-2")
    original = LocalDirectoryStore.promote

    def failing(self, source: str, target: str) -> None:
        raise TransientDependencyError("interrupted")

    monkeypatch.setattr(LocalDirectoryStore, "promote", failing)
    with pytest.raises(TransientDependencyError):
        run()
    assert store.read_bytes(MARKER) is None  # the first run's marker no longer vouches for the outputs
    monkeypatch.setattr(LocalDirectoryStore, "promote", original)


def test_an_absent_required_input_is_an_input_error(tmp_path: Path) -> None:
    store, _, _, _, run = _setup(tmp_path)
    store.delete(store.full_key("in/catalog.bin"))
    with pytest.raises(InputError) as caught:
        run()
    assert caught.value.exit_code == 3


def test_run_key_is_canonical() -> None:
    assert checkpoint.run_key({"b": 1, "a": [1, 2]}) == checkpoint.run_key({"a": [1, 2], "b": 1})
    assert checkpoint.canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}\n'.encode()


def test_directory_outputs_round_trip_through_their_index(tmp_path: Path) -> None:
    source = tmp_path / "dir"
    (source / "sub").mkdir(parents=True)
    (source / "a.txt").write_bytes(b"a")
    (source / "sub" / "b.txt").write_bytes(b"bb")
    index = checkpoint.directory_index(source)
    assert [f["path"] for f in index["files"]] == ["a.txt", "sub/b.txt"]
    store = LocalDirectoryStore("FFRD", tmp_path / "store")
    for entry in index["files"]:
        store.upload(source / entry["path"], f"prefix/{entry['path']}")
    store.write_bytes(f"prefix/{checkpoint.DIRECTORY_INDEX}", checkpoint.canonical_json(index))
    digest = checkpoint.fetch_directory(store, "prefix", tmp_path / "copy", "recipe")
    assert (tmp_path / "copy" / "sub" / "b.txt").read_bytes() == b"bb" and len(digest) == 64
    store.write_bytes("prefix/a.txt", b"tampered")
    with pytest.raises(InputError, match="differs from its index"):
        checkpoint.fetch_directory(store, "prefix", tmp_path / "copy2", "recipe")
    with pytest.raises(InputError, match="has no index"):
        checkpoint.fetch_directory(store, "elsewhere", tmp_path / "copy3", "recipe")


def test_worker_and_download_settings_are_left_out_of_the_run_identity(tmp_path: Path) -> None:
    # How many workers run, their memory budget, and where and whether AORC is downloaded choose how a run executes,
    # not what it computes: a rerun that changes only these skips with the same run key.
    assert checkpoint.NON_IDENTITY_ATTRIBUTES == frozenset({
        "aorc_source", "worker_count", "memory_per_worker_megabytes", "confirm_archive_download", "archive_base_url"})
    _, _, action, counter, run = _setup(tmp_path, {"worker_count": "1", "memory_per_worker_megabytes": "512"})
    first = run()
    action.attributes.update({"worker_count": "2", "memory_per_worker_megabytes": "1024"})
    second = run()
    assert (second.status, second.run_key, counter.calls) == ("skipped", first.run_key, 1)
    identity = json.loads((tmp_path / "stores" / "FFRD" / MARKER).read_text())["identity"]["attributes"]
    assert not {"worker_count", "memory_per_worker_megabytes"} & set(identity)


def _sample_events_run(tmp_path: Path, inputs: list, attributes: dict, body):
    """Run a stand-in under the sample-events schema against one local store ``s`` (key root empty)."""
    payload = SimpleNamespace(attributes={}, stores=[SimpleNamespace(name="s", store_type="S3", params={"root": ""})],
                              inputs=inputs, outputs=[SimpleNamespace(name="recipe", store_name="s",
                                                                      paths={"default": "out/recipe"})], actions=[])
    action = SimpleNamespace(type="sample-events", name="sample-events", attributes=attributes, stores=None,
                             inputs=None, outputs=None)
    return run_action(ActionSpec("sample-events", "stand-in", body), payload, action,
                      DataSourceResolver(payload, action, local_store_factory(tmp_path / "stores")),
                      work_root=tmp_path / "work", environment={"NUMBA_NUM_THREADS": "1"},
                      cgroup_root=tmp_path / "no-cgroup")


def _declared(name: str, path: str) -> SimpleNamespace:
    return SimpleNamespace(name=name, store_name="s", paths={"default": path})


def _write_recipe(context) -> None:
    (context.output("recipe") / "r").write_text("x", encoding="utf-8")


_TRANSPOSITION = {"master_seed": 1, "time_step_hours": 1, "window_steps": 72, "critical_duration_hours": 24,
                  "transposition_design": {"type": "UniformTranspositionDesign"}, "events_per_stratum": 10}
"""Storm-transposition attributes whose family requires catalog, watershed and transposition_domain conditionally."""


def test_a_conditionally_required_input_that_is_absent_is_an_input_error(tmp_path: Path) -> None:
    # The storm-transposition family requires catalog through the schema's conditional block only.
    (tmp_path / "stores" / "s").mkdir(parents=True)
    inputs = [_declared("catalog", "typo/catalog.blob"), _declared("watershed", "w.geojson"),
              _declared("transposition_domain", "d.geojson")]
    with pytest.raises(InputError, match="catalog") as caught:
        _sample_events_run(tmp_path, inputs, _TRANSPOSITION, lambda context: context.input("catalog"))
    assert caught.value.exit_code == 3


def test_a_declared_optional_input_that_is_absent_is_an_input_error(tmp_path: Path) -> None:
    # An optional input is optional to declare, not to supply: a declared one that is absent is never skipped.
    store = tmp_path / "stores" / "s"
    store.mkdir(parents=True)
    for name in ("catalog.blob", "w.geojson", "d.geojson"):
        (store / name).write_text("{}", encoding="utf-8")
    calls = []
    inputs = [_declared("catalog", "catalog.blob"), _declared("watershed", "w.geojson"),
              _declared("transposition_domain", "d.geojson"), _declared("prepared", "typo/prepared.npz")]
    with pytest.raises(InputError, match="prepared") as caught:
        _sample_events_run(tmp_path, inputs, _TRANSPOSITION, lambda context: calls.append(1))
    assert caught.value.exit_code == 3 and not calls


def test_a_corrupt_optional_directory_input_is_an_input_error_not_absent(tmp_path: Path) -> None:
    import hashlib

    slots = tmp_path / "stores" / "s" / "slots"
    slots.mkdir(parents=True)
    for name in ("catalog.blob", "w.geojson", "d.geojson"):
        (slots.parent / name).write_text("{}", encoding="utf-8")
    inputs = [_declared("catalog", "catalog.blob"), _declared("watershed", "w.geojson"),
              _declared("transposition_domain", "d.geojson"), _declared("random_slots", "slots")]
    good = b'{"contract":"stochastics.random-slots"}'
    (slots / "slots.json").write_bytes(b'{"contract":"TAMPERED"}')
    (slots / checkpoint.DIRECTORY_INDEX).write_text(json.dumps(
        {"contract": checkpoint.DIRECTORY_INDEX_CONTRACT, "version": "1.0",
         "files": [{"path": "slots.json", "bytes": len(good), "sha256": hashlib.sha256(good).hexdigest()}]}),
        encoding="utf-8")
    calls = []
    with pytest.raises(InputError, match="differs from its index") as caught:
        _sample_events_run(tmp_path, inputs, _TRANSPOSITION, lambda context: calls.append(1))
    assert caught.value.exit_code == 3 and not calls
    (slots / checkpoint.DIRECTORY_INDEX).write_text("{not json", encoding="utf-8")
    with pytest.raises(InputError, match="malformed"):
        _sample_events_run(tmp_path, inputs, _TRANSPOSITION, _write_recipe)


def test_a_run_killed_after_promotion_before_its_marker_resumes_without_recomputing(tmp_path: Path,
                                                                                     monkeypatch) -> None:
    store, _, _, counter, run = _setup(tmp_path)
    original = LocalDirectoryStore.write_bytes

    def killed(self, key: str, data: bytes) -> None:
        if key.endswith(".checkpoint.json"):
            raise TransientDependencyError("killed before the marker")
        original(self, key, data)

    monkeypatch.setattr(LocalDirectoryStore, "write_bytes", killed)
    with pytest.raises(TransientDependencyError):
        run()
    # Every output is at its final key, but no marker vouches for them.
    assert store.read_bytes(f"{KEY_ROOT}/out/k.npz") == b"prepared:catalog-1" and store.read_bytes(MARKER) is None
    monkeypatch.setattr(LocalDirectoryStore, "write_bytes", original)
    resumed = run()
    assert (resumed.status, counter.calls) == ("republished", 1)
    assert json.loads(store.read_bytes(MARKER))["run_key"] == resumed.run_key
    assert run().status == "skipped"
