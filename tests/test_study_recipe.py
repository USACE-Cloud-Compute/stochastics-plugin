"""``sample-events`` with ``transposition_generator: study-recipe``: a study bundle composed into a routed recipe.

The bundle is the fixture of ``tests.study_bundle`` (the Stochastics composer's own), published in a local store with
its bundle index (``stochastics_plugin.bundle``). Each test runs the action through the CLI's local runner and compares
what it wrote with the package called directly: the plugin draws nothing of its own.
"""

from __future__ import annotations

import json
import shutil
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.bundle import bundle_index, is_bundle_file, write_bundle_index
from stochastics_plugin.errors import PluginError
from tests.conftest import DATA, OUTPUT, payload_document, write_payload
from tests.study_bundle import GRID_DECLARATION, state_record, write_bundle

SEED = 20261125
BASES = ["2022_Mar", "1996_Feb", "2009_Jan"]
"""The fixture model's calibrated parameter sets, in the order it staged them (not sorted)."""


def _grid_attributes() -> dict[str, Any]:
    g = GRID_DECLARATION
    return {"time_step_hours": g.time_step_hours, "window_steps": g.window_steps,
            "critical_duration_hours": g.critical_duration_hours, "antecedent_offset_steps": g.antecedent_offset_steps,
            "unit_system": g.unit_system}


@pytest.fixture(scope="module")
def bundles(tmp_path_factory) -> dict[str, Path]:
    """The SOP v1, SOP v2 and SOP v2+ bundle folders, each with its bundle index and a stray working file."""
    root = tmp_path_factory.mktemp("bundles")
    out = {}
    for arm in ("sop-v1", "sop-v2", "sop-v2plus"):
        folder = write_bundle(root, arm=arm)
        (folder / "rainfall").mkdir()
        (folder / "rainfall" / "working-array.npz").write_bytes(b"not part of the bundle")
        write_bundle_index(folder)
        out[arm] = folder
    return out


def _index_csv(path: Path) -> Path:
    """A daily basin-file index over water years 1985 to 2000, every date in every base, in their staged order."""
    from stochastics.recipe.basin_files import BasinFile, BasinFileIndex, write_basin_index_csv

    first = date(1984, 10, 1)
    files = []
    for offset in range((date(2000, 10, 1) - first).days):
        day = first + timedelta(days=offset)
        for base in BASES:
            files.append(BasinFile(day, base, f"{day:%Y-%m-%d}_{base}", f"{day:%Y-%m-%d}"))
    return write_basin_index_csv(BasinFileIndex(tuple(files), base_order=tuple(BASES)), path)


def _store(tmp_path: Path, bundles: dict[str, Path], arm: str) -> Path:
    """A local store root holding the bundle (bundle files and index only) and the basin-file index."""
    store = tmp_path / "stores"
    target = store / "FFRD" / DATA / "bundles" / arm
    for entry in json.loads((bundles[arm] / ".files.json").read_text("utf-8"))["files"]:
        (target / entry["path"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(bundles[arm] / entry["path"], target / entry["path"])
    shutil.copyfile(bundles[arm] / ".files.json", target / ".files.json")
    (store / "FFRD" / OUTPUT).mkdir(parents=True, exist_ok=True)
    _index_csv(store / "FFRD" / DATA / "basin-index.csv")
    from stochastics.records.states import write_state_record

    write_state_record(store / "FFRD" / DATA / "state-record.csv", state_record())
    return store


def _payload(arm: str, *, routed: bool = False, index: bool = False, state: bool = False, catalog: bool = False,
             **attributes: Any) -> dict[str, Any]:
    document = payload_document("sample-events-plan")
    action = document["actions"][0]
    values = {"transposition_generator": "study-recipe", "master_seed": SEED, **_grid_attributes(), **attributes}
    action["attributes"] = {k: v if isinstance(v, str) else json.dumps(v) for k, v in values.items()}

    def source(name: str, key: str) -> dict[str, Any]:
        return {"name": name, "paths": {"default": key}, "data_paths": {}, "store_name": "FFRD"}

    action["inputs"] = [source("study_bundle", f"{{ATTR::scenario}}/data/bundles/{arm}")]
    if index:
        action["inputs"].append(source("basin_file_index", "{ATTR::scenario}/data/basin-index.csv"))
    if state:
        action["inputs"].append(source("state_record", "{ATTR::scenario}/data/state-record.csv"))
    if catalog:
        action["inputs"].append(source("catalog", "{ATTR::scenario}/data/basin-index.csv"))
    action["outputs"] = [source("recipe", "{ATTR::scenario}/{ATTR::output_root}/study/recipe")]
    if routed:
        action["outputs"].append(source("routed_recipe", "{ATTR::scenario}/{ATTR::output_root}/study/routed"))
    document["inputs"], document["outputs"] = [], []
    return document


def _run(document: dict[str, Any], store: Path, work: Path) -> Any:
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store), work_root=work)


def _written(store: Path, name: str = "recipe") -> Path:
    return store / "FFRD" / OUTPUT / "study" / name


def _same_files(first: Path, second: Path) -> None:
    names = sorted(p.name for p in first.iterdir() if p.name != ".files.json")
    assert names == sorted(p.name for p in second.iterdir() if p.name != ".files.json")
    for name in names:
        assert (first / name).read_bytes() == (second / name).read_bytes(), name


def _direct(bundle: Path, **options: Any) -> Any:
    from stochastics.recipe.study import compose_study_recipe, read_study_bundle

    return compose_study_recipe(read_study_bundle(bundle), grid=GRID_DECLARATION, master_seed=SEED, **options)


# -- the bundle index ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("relative, expected", [
    ("out/rainfall/recipe.json", True), ("out/rainfall/normalized_catalog.json", True),
    ("out/rainfall/storm_weights_atlas14-100.csv", True), ("out/rainfall/met_lapse_rate.csv", True),
    ("out/rainfall/curves.csv", False), ("catalog/x.normalized.catalog", True), ("catalog/x.catalog-flags.csv", False),
    ("elevation/elevation-0a.npz", True), ("elevation/lapse-0a.json", True), ("normal-grid/aorc-mean.npz", True),
    ("geometry.npz", True), ("rainfall/aorc-2-qc.npz", False), ("archive/day-cube.zarr/0.0", False),
    ("out/rainfall/parametric.json", True), ("out/rainfall/parametric_curves.csv", False),
])
def test_the_bundle_files_are_the_composers_inputs(relative, expected):
    assert is_bundle_file(relative) is expected


def test_the_bundle_index_lists_the_bundle_alone(bundles):
    # Act
    paths = [entry["path"] for entry in bundle_index(bundles["sop-v2"])["files"]]
    # Assert
    assert "rainfall/working-array.npz" not in paths
    assert {"geometry.npz", "out/rainfall/recipe.json", "out/rainfall/normalized_catalog.json",
            "catalog/fixture-sop-v2.normalized.catalog", "normal-grid/atlas14-100.npz"} <= set(paths)


def test_the_cli_writes_the_bundle_index_where_asked(bundles, tmp_path):
    # Act
    code = cli.main(["index-bundle", str(bundles["sop-v1"]), "--output", str(tmp_path / "index.json")])
    # Assert
    assert code == 0
    assert json.loads((tmp_path / "index.json").read_text("utf-8")) == bundle_index(bundles["sop-v1"])


def test_a_folder_without_a_recipe_is_not_a_bundle(tmp_path):
    with pytest.raises(FileNotFoundError, match="recipe.json"):
        bundle_index(tmp_path)


# -- composing -----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("arm", ["sop-v1", "sop-v2", "sop-v2plus"])
def test_the_naive_recipe_is_the_composers(bundles, tmp_path, arm):
    # Arrange
    store = _store(tmp_path, bundles, arm)
    # Act
    outcome, = _run(_payload(arm, study_layout="naive", synthetic_years=30), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import write_recipe

    assert outcome.status, outcome
    write_recipe(tmp_path / "direct", _direct(bundles[arm], layout="naive", years=30).recipe)
    _same_files(tmp_path / "direct", _written(store))


def test_the_parametric_arm_composes_as_the_preset_runs_it(bundles, tmp_path):
    """The SOP v2+ preset's shape: the arm named, dates drawn over the basin files, the calibrated parameter sets."""
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2plus")
    # Act
    outcome, = _run(_payload("sop-v2plus", index=True, study_layout="naive", study_arm="sop-v2plus",
                             synthetic_years=20, starting_state="resampled-date", parameter_sets=BASES),
                    store, tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    recipe = read_recipe(_written(store))
    record = recipe.manifest.configuration["study_recipe"]
    assert record["arm"] == "sop-v2plus" and record["parametric"]["generator"] == "generate_sst_poisson_years"
    assert recipe.manifest.design == "sst-parametric"
    assert {"resampled_date", "parameter_set", "basin_file"} <= set(recipe.events().names)
    assert outcome.summary["study_recipe"]["parametric"] == record["parametric"]


def test_the_parametric_arms_requests_it_does_not_serve_are_refused(bundles, tmp_path):
    """An event count for Poisson years, and another arm named, are refused before anything is written."""
    # Act / Assert
    with pytest.raises(PluginError, match="Poisson years; give years"):
        _run(_payload("sop-v2plus", study_layout="naive", event_count=40), _store(tmp_path, bundles, "sop-v2plus"),
             tmp_path / "work")
    with pytest.raises(PluginError, match="sop-v2 was asked for"):
        _run(_payload("sop-v2plus", study_layout="naive", study_arm="sop-v2", synthetic_years=4),
             _store(tmp_path / "again", bundles, "sop-v2plus"), tmp_path / "again" / "work")


def test_prepare_lists_the_parametric_record_in_the_receipt(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2plus")
    # Act
    outcome, = _run(_prepare_payload("sop-v2plus"), store, tmp_path / "work")
    # Assert
    assert outcome.status, outcome
    receipt = json.loads((store / "FFRD" / OUTPUT / "study" / "bundle-receipt.json").read_text("utf-8"))
    assert receipt["arm"] == "sop-v2plus" and "out/rainfall/parametric.json" in receipt["files"]


def test_the_parametric_arms_importance_layout_is_refused_by_the_composer(bundles, tmp_path):
    # Act / Assert
    with pytest.raises(PluginError, match="composes the naive layout"):
        _run(_payload("sop-v2plus", routed=True, study_layout="importance", event_count=40),
             _store(tmp_path, bundles, "sop-v2plus"), tmp_path / "work")


def test_the_importance_recipe_and_its_routing_view_are_the_composers(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    # Act
    outcome, = _run(_payload("sop-v2", routed=True, study_layout="importance", event_count=120), store,
                   tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import write_recipe

    assert outcome.status, outcome
    direct = _direct(bundles["sop-v2"], layout="importance", events=120)
    write_recipe(tmp_path / "direct", direct.recipe)
    write_recipe(tmp_path / "direct-routed", direct.routed)
    _same_files(tmp_path / "direct", _written(store))
    _same_files(tmp_path / "direct-routed", _written(store, "routed"))


def test_the_same_payload_and_seed_write_the_same_bytes(bundles, tmp_path):
    """The smoke acceptance: one master seed reproduces the recipe and the routing view byte for byte."""
    # Arrange
    runs = []
    for name in ("first", "second"):
        store = _store(tmp_path / name, bundles, "sop-v2")
        outcome, = _run(_payload("sop-v2", routed=True, index=True, study_layout="importance", event_count=80,
                                starting_state="resampled-date", parameter_sets=BASES), store, tmp_path / name / "work")
        assert outcome.status, outcome
        runs.append(store)
    # Assert
    _same_files(_written(runs[0]), _written(runs[1]))
    _same_files(_written(runs[0], "routed"), _written(runs[1], "routed"))


def test_each_event_gets_a_parameter_set_and_the_basin_file_of_its_date(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    # Act
    outcome, = _run(_payload("sop-v2", index=True, study_layout="naive", synthetic_years=30,
                            starting_state="resampled-date", parameter_sets=BASES), store, tmp_path / "work")
    # Assert: the package's own chain, called directly
    from stochastics.recipe.basin_files import add_basin_files, read_basin_index_csv
    from stochastics.recipe.initial_conditions import basin_state_record
    from stochastics.recipe.parameter_sets import add_parameter_sets
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    index = read_basin_index_csv(store / "FFRD" / DATA / "basin-index.csv")
    composed = _direct(bundles["sop-v2"], layout="naive", years=30, state_record=basin_state_record(index.dates))
    expected = add_basin_files(add_parameter_sets(composed.recipe, BASES, master_seed=SEED), index)
    written = read_recipe(_written(store))
    for name in ("resampled_date", "parameter_set", "basin_file", "storm_index", "placement_index", "year_id"):
        assert np.array_equal(np.asarray(written.events()[name]), np.asarray(expected.events()[name])), name
    labels = written.manifest.configuration["parameter_sets"]["labels"]
    assert labels == BASES


def test_storm_dates_choose_the_storms_own_basin_files(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v1")
    # Act
    outcome, = _run(_payload("sop-v1", index=True, study_layout="naive", synthetic_years=20,
                            starting_state="storm-date", parameter_sets=BASES), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    from stochastics.recipe.basin_files import add_basin_files, read_basin_index_csv
    from stochastics.recipe.parameter_sets import add_parameter_sets
    from stochastics.recipe.study import read_study_bundle

    index = read_basin_index_csv(store / "FFRD" / DATA / "basin-index.csv")
    dates = [storm.storm_date for storm in read_study_bundle(bundles["sop-v1"]).catalog.storms]
    composed = _direct(bundles["sop-v1"], layout="naive", years=20)
    expected = add_basin_files(add_parameter_sets(composed.recipe, BASES, master_seed=SEED), index,
                               date_source="storm-date", storm_dates=dates, day_tolerance=0)
    events = read_recipe(_written(store)).events()
    assert "resampled_date" not in events.names
    for name in ("parameter_set", "basin_file", "storm_index", "placement_index"):
        assert np.array_equal(np.asarray(events[name]), np.asarray(expected.events()[name])), name


def test_a_metric_grid_draws_basin_dates_in_its_own_units(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    # Act
    outcome, = _run(_payload("sop-v2", index=True, study_layout="naive", synthetic_years=20, unit_system="Metric",
                             starting_state="resampled-date", parameter_sets=BASES), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    assert read_recipe(_written(store)).manifest.grid.unit_system == "Metric"


def test_a_state_record_draws_the_events_states(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    # Act
    outcome, = _run(_payload("sop-v2", state=True, study_layout="naive", synthetic_years=20), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    events = read_recipe(_written(store)).events()
    assert "resampled_date" in events.names and "basin_file" not in events.names


def test_the_index_order_names_the_sets_and_must_agree(bundles, tmp_path):
    """The index records its staged order (``base_order``); it names the sets, and another order is refused."""
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    # Act: no parameter_sets, the order is the index's
    outcome, = _run(_payload("sop-v2", index=True, study_layout="naive", synthetic_years=20,
                             starting_state="resampled-date"), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    assert read_recipe(_written(store)).manifest.configuration["parameter_sets"]["labels"] == BASES
    with pytest.raises(PluginError, match="staged order"):
        _run(_payload("sop-v2", index=True, study_layout="naive", synthetic_years=20, starting_state="resampled-date",
                      parameter_sets=sorted(BASES)), _store(tmp_path / "again", bundles, "sop-v2"),
             tmp_path / "again" / "work")


def test_working_files_outside_the_bundle_are_never_fetched(bundles, tmp_path):
    """A store's full directory index lists a working file the store does not hold; the bundle fetch never asks."""
    # Arrange
    store = _store(tmp_path, bundles, "sop-v1")
    index_path = store / "FFRD" / DATA / "bundles" / "sop-v1" / ".files.json"
    document = json.loads(index_path.read_text("utf-8"))
    document["files"].append({"path": "rainfall/working-array.npz", "bytes": 21, "sha256": "0" * 64})
    index_path.write_text(json.dumps(document), encoding="utf-8")
    # Act
    outcome, = _run(_payload("sop-v1", study_layout="naive", synthetic_years=10), store, tmp_path / "work")
    # Assert
    assert outcome.status, outcome


def test_prepare_refuses_a_normalization_setting_beside_a_bundle(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    document = _prepare_payload("sop-v2")
    document["actions"][0]["attributes"] = {"normalization_applied_by": "hec_hms"}
    # Act / Assert
    with pytest.raises(PluginError, match="normalization_applied_by") as raised:
        _run(document, store, tmp_path / "work")
    assert raised.value.exit_code == 2


# -- prepare -------------------------------------------------------------------------------------------------------

def _prepare_payload(arm: str, **inputs: str) -> dict[str, Any]:
    document = payload_document("prepare")
    action = document["actions"][0]
    action["attributes"] = {}

    def source(name: str, key: str) -> dict[str, Any]:
        return {"name": name, "paths": {"default": key}, "data_paths": {}, "store_name": "FFRD"}

    action["inputs"] = [source("study_bundle", f"{{ATTR::scenario}}/data/bundles/{arm}")]
    action["inputs"] += [source(name, key) for name, key in inputs.items()]
    action["outputs"] = [source("bundle_receipt", "{ATTR::scenario}/{ATTR::output_root}/study/bundle-receipt.json")]
    document["inputs"], document["outputs"] = [], []
    return document


def test_prepare_writes_the_bundles_receipt(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    # Act
    outcome, = _run(_prepare_payload("sop-v2"), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.study import read_study_bundle

    assert outcome.status, outcome
    receipt = json.loads((store / "FFRD" / OUTPUT / "study" / "bundle-receipt.json").read_text("utf-8"))
    bundle = read_study_bundle(bundles["sop-v2"])
    assert receipt["arm"] == "sop-v2" and receipt["arrival_rate"] == bundle.arrival_rate
    assert receipt["files"] == dict(bundle.files)
    assert receipt["normalization"]["applied_by"] == "stochastics"
    assert receipt["normalization"]["hms_bias_grid"] is False
    assert receipt["normalization"]["normal_grid_fingerprint"] == bundle.normal_grid.fingerprint


def test_prepare_refuses_a_bundle_beside_a_catalog_binding(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    document = _prepare_payload("sop-v2", catalog="{ATTR::scenario}/data/basin-index.csv")
    # Act / Assert
    with pytest.raises(PluginError) as raised:
        _run(document, store, tmp_path / "work")
    assert raised.value.exit_code == 2, raised.value


# -- refusals ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("arm, kwargs, attributes, reason", [
    ("sop-v2", {}, {}, "study_layout"),
    ("sop-v2", {}, {"study_layout": "naive", "synthetic_years": 10, "event_count": 10}, "not both"),
    ("sop-v2", {}, {"study_layout": "importance", "synthetic_years": 10}, "synthetic_years belongs"),
    ("sop-v2", {}, {"study_layout": "naive", "synthetic_years": 10, "starting_state": "resampled-date"},
     "basin_file_index input"),
    ("sop-v2", {"index": True}, {"study_layout": "naive", "synthetic_years": 10}, "starting_state is 'none'"),
    ("sop-v2", {}, {"study_layout": "importance", "event_count": 10}, "routed_recipe"),
    ("sop-v2", {"routed": True}, {"study_layout": "naive", "synthetic_years": 10}, "routed_recipe"),
    ("sop-v1", {}, {"study_layout": "naive", "synthetic_years": 10, "study_arm": "sop-v2"}, "sop-v2 was asked for"),
    ("sop-v2", {"index": True}, {"study_layout": "naive", "synthetic_years": 10, "starting_state": "storm-date",
                                 "parameter_sets": ["1996_Feb"]}, "staged order"),
    ("sop-v2", {}, {"study_layout": "naive", "synthetic_years": 10, "basin_day_tolerance": 2}, "storm-date"),
    ("sop-v2", {}, {"study_layout": "naive", "synthetic_years": 10,
                    "transposition_design": {"type": "UniformTranspositionDesign"}}, "do not belong"),
    ("sop-v2", {}, {"study_layout": "naive", "synthetic_years": 10, "depth_method": "exact"}, "depth_method"),
    ("sop-v2", {"state": True, "index": True}, {"study_layout": "naive", "synthetic_years": 10,
                                                "starting_state": "storm-date", "parameter_sets": BASES},
     "one or the other"),
    ("sop-v2", {"catalog": True}, {"study_layout": "naive", "synthetic_years": 10}, "catalog binding"),
])
def test_a_request_that_cannot_compose_is_refused(bundles, tmp_path, arm, kwargs, attributes, reason):
    # Arrange
    store = _store(tmp_path, bundles, arm)
    # Act / Assert
    with pytest.raises(PluginError, match=reason) as raised:
        _run(_payload(arm, **kwargs, **attributes), store, tmp_path / "work")
    assert raised.value.exit_code == 2, raised.value


def test_study_attributes_are_refused_under_another_generator(bundles, tmp_path):
    # Arrange
    store = _store(tmp_path, bundles, "sop-v2")
    document = _payload("sop-v2", study_layout="naive", synthetic_years=10)
    document["actions"][0]["attributes"]["transposition_generator"] = "fixed-quota"
    # Act / Assert
    with pytest.raises(PluginError) as raised:
        _run(document, store, tmp_path / "work")
    assert raised.value.exit_code == 2, raised.value
