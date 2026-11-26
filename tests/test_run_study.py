"""``run-study``: the Stochastics study runner over a study folder, publishing the bundle ``sample-events`` reads.

The runner's own steps are tested in Stochastics; here they are fake steps (``run_study._steps`` patched) that write
the bundle fixture of ``tests.study_bundle`` into the study's data folder, so the action's wiring is tested at fixture
scale: the study file read from the fetched folder, the runner called, the bundle files published, the run record, a
stopped gate refused, and the published bundle composed by ``sample-events``.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.actions import run_study as action
from stochastics_plugin.checkpoint import directory_index
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import DATA, OUTPUT, payload_document, write_payload
from tests.study_bundle import GRID_DECLARATION, write_bundle

STUDY = {"name": "fixture", "basin": {"basin": "Fixture Basin", "short_name": "Fixture", "record": "AORC",
                                      "record_period": "1980-2024", "record_years": 45},
         "watershed": "watershed.geojson", "domain": "domain.geojson", "data_dir": "data", "out_dir": "data/out",
         "catalog": "inputs/fixture.catalog"}


def _study_folder(root: Path, **changes: Any) -> Path:
    """A study folder: the study file, its source catalog, and a working file the bundle must leave out."""
    folder = root / "study"
    (folder / "data").mkdir(parents=True)
    (folder / "study.json").write_text(json.dumps(STUDY | changes), encoding="utf-8")
    (folder / "inputs").mkdir()
    (folder / "inputs" / "fixture.catalog").write_bytes(b"the study's source catalog")
    (folder / "data" / "rainfall").mkdir()
    (folder / "data" / "rainfall" / "working-array.npz").write_bytes(b"a working array")
    return folder


def _store(tmp_path: Path, **changes: Any) -> Path:
    """A local store holding the study folder (with its directory index) under the data key."""
    store = tmp_path / "stores"
    target = store / "FFRD" / DATA / "studies" / "fixture"
    shutil.copytree(_study_folder(tmp_path / "source", **changes), target)
    (target / ".files.json").write_text(json.dumps(directory_index(target)), encoding="utf-8")
    (store / "FFRD" / OUTPUT).mkdir(parents=True, exist_ok=True)
    return store


def _source(name: str, key: str) -> dict[str, Any]:
    return {"name": name, "paths": {"default": key}, "data_paths": {}, "store_name": "FFRD"}


def _payload(record: bool = True, **attributes: Any) -> dict[str, Any]:
    document = payload_document("run-study")
    document["attributes"]["study"] = "six-storm-fixture"
    step = document["actions"][0]
    step["attributes"] = {k: v if isinstance(v, str) else json.dumps(v) for k, v in attributes.items()}
    step["inputs"] = [_source("study_folder", "{ATTR::scenario}/data/studies/fixture")]
    step["outputs"] = [_source("study_bundle", "{ATTR::scenario}/{ATTR::output_root}/study/bundle")]
    if record:
        step["outputs"].append(_source("run_record", "{ATTR::scenario}/{ATTR::output_root}/study/run"))
    document["inputs"], document["outputs"] = [], []
    return document


def _run(document: dict[str, Any], store: Path, work: Path) -> Any:
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store), work_root=work)


def _bundle_steps(ran: list[str], arm: str = "sop-v2", *, gate: str | None = None):
    """Fake study steps: the catalog step writes the bundle fixture into the data folder; ``gate`` fails a gate."""
    from stochastics.study.sst_run import GateVerdict, Step

    def catalog(study, progress):
        ran.append("catalog")
        scratch = study.data_dir.parent / "scratch"
        shutil.copytree(write_bundle(scratch, arm=arm), study.data_dir, dirs_exist_ok=True)
        shutil.rmtree(scratch)
        if gate:
            return [GateVerdict(gate, "fixture-check", "Fixture check", "fail", 1.0, "fails at 1", "It failed.",
                                "Fix the fixture.")]
        return None

    def report(study, progress):
        ran.append("report")
        study.out_dir.mkdir(parents=True, exist_ok=True)
        (study.out_dir / "report.html").write_text("<html>report</html>", encoding="utf-8")

    return [Step("catalog", "materializing", catalog), Step("report", "writing_results", report, after_stop=True)]


@pytest.fixture
def steps(monkeypatch):
    """Patch the action's steps; returns the list of the steps that ran."""
    ran: list[str] = []

    def use(arm: str = "sop-v2", **kwargs: Any) -> list[str]:
        monkeypatch.setattr(action, "_steps", lambda: _bundle_steps(ran, arm, **kwargs))
        return ran

    return use


def test_the_published_bundle_is_the_one_the_package_reads(steps, tmp_path):
    # Arrange
    ran = steps()
    store = _store(tmp_path)
    # Act
    outcome, = _run(_payload(), store, tmp_path / "work")
    # Assert
    from stochastics.recipe.study import read_study_bundle

    assert outcome.status, outcome
    assert ran == ["catalog", "report"]
    bundle = store / "FFRD" / OUTPUT / "study" / "bundle"
    listed = sorted(e["path"] for e in json.loads((bundle / ".files.json").read_text("utf-8"))["files"])
    assert "rainfall/working-array.npz" not in listed and not any(p.startswith("recipe-stamps") for p in listed)
    assert "out/rainfall/recipe.json" in listed and "catalog/fixture-sop-v2.normalized.catalog" in listed
    read = read_study_bundle(bundle)
    assert read.arrival_rate == pytest.approx(3.25)
    assert outcome.summary["study"] == "fixture"
    assert outcome.summary["steps"] == {"catalog": "ran", "report": "ran"}


def test_the_run_record_holds_the_report_and_the_receipts(steps, tmp_path):
    # Arrange
    steps()
    store = _store(tmp_path)
    # Act
    _run(_payload(), store, tmp_path / "work")
    # Assert
    record = store / "FFRD" / OUTPUT / "study" / "run"
    assert (record / "report.html").read_text("utf-8") == "<html>report</html>"
    receipt = json.loads((record / "run_receipt.json").read_text("utf-8"))
    assert receipt["ended"] == "finished" and receipt["study"] == "fixture"
    assert (record / "gates.json").is_file() and (record / "timings.csv").is_file()


def test_sample_events_composes_the_published_bundle(steps, tmp_path):
    # Arrange
    steps("sop-v1")
    store = _store(tmp_path)
    _run(_payload(), store, tmp_path / "work")
    document = payload_document("sample-events-plan")
    sample = document["actions"][0]
    g = GRID_DECLARATION
    values = {"transposition_generator": "study-recipe", "study_layout": "naive", "master_seed": 7,
              "synthetic_years": 4, "starting_state": "none", "time_step_hours": g.time_step_hours,
              "window_steps": g.window_steps, "critical_duration_hours": g.critical_duration_hours,
              "antecedent_offset_steps": g.antecedent_offset_steps, "unit_system": g.unit_system}
    sample["attributes"] = {k: v if isinstance(v, str) else json.dumps(v) for k, v in values.items()}
    sample["inputs"] = [_source("study_bundle", "{ATTR::scenario}/{ATTR::output_root}/study/bundle")]
    sample["outputs"] = [_source("recipe", "{ATTR::scenario}/{ATTR::output_root}/study/recipe")]
    document["inputs"], document["outputs"] = [], []
    # Act
    outcome, = _run(document, store, tmp_path / "compose")
    # Assert
    from stochastics.recipe.parquet import read_recipe

    assert outcome.status, outcome
    recipe = read_recipe(store / "FFRD" / OUTPUT / "study" / "recipe")
    assert recipe.manifest.configuration["study_recipe"]["arm"] == "sop-v1"


def test_a_stopped_gate_is_refused_by_its_gate_and_step(steps, tmp_path):
    # Arrange
    ran = steps(gate="catalog")
    store = _store(tmp_path)
    # Act / Assert
    with pytest.raises(InputError, match=r"catalog gate.*catalog step.*Fixture check.*It failed\..*Fix the fixture\."):
        _run(_payload(), store, tmp_path / "work")
    assert ran == ["catalog", "report"]
    assert not (store / "FFRD" / OUTPUT / "study" / "bundle").exists()


def test_chosen_steps_and_force_reach_the_runner(steps, tmp_path, monkeypatch):
    # Arrange
    steps()
    store = _store(tmp_path)
    seen = {}
    real = action._run_study

    def spy(study, chosen, **kwargs):
        seen.update(kwargs)
        return real(study, chosen, **kwargs)

    monkeypatch.setattr(action, "_run_study", spy)
    # Act
    _run(_payload(steps=["catalog", "report"], force=True), store, tmp_path / "work")
    # Assert
    assert seen["only"] == ["catalog", "report"] and seen["force"] is True


def test_an_unknown_step_is_refused_by_the_runner(steps, tmp_path):
    # Arrange
    steps()
    # Act / Assert
    with pytest.raises(ConfigurationError, match="Unknown steps"):
        _run(_payload(steps=["nonsense"]), _store(tmp_path), tmp_path / "work")


def test_a_missing_study_file_is_refused(steps, tmp_path):
    # Arrange
    steps()
    # Act / Assert
    with pytest.raises(InputError, match="other.json"):
        _run(_payload(study_file="other.json"), _store(tmp_path), tmp_path / "work")


def test_a_study_file_outside_the_folder_is_refused(steps, tmp_path):
    # Arrange
    steps()
    # Act / Assert
    with pytest.raises(ConfigurationError, match="inside the study folder"):
        _run(_payload(study_file="../study.json"), _store(tmp_path), tmp_path / "work")


def test_a_refused_study_file_is_a_configuration_error(steps, tmp_path):
    # Arrange
    steps()
    store = _store(tmp_path, unknown_key=1)
    # Act / Assert
    with pytest.raises(ConfigurationError, match="the study file"):
        _run(_payload(), store, tmp_path / "work")


def test_a_run_without_the_run_record_output_publishes_the_bundle_alone(steps, tmp_path):
    # Arrange
    steps()
    store = _store(tmp_path)
    # Act
    outcome, = _run(_payload(record=False), store, tmp_path / "work")
    # Assert
    assert outcome.status, outcome
    assert (store / "FFRD" / OUTPUT / "study" / "bundle" / ".files.json").is_file()
    assert not (store / "FFRD" / OUTPUT / "study" / "run").exists()


def test_an_out_folder_outside_the_data_folder_is_published_as_the_bundles_tables(tmp_path, monkeypatch):
    # Arrange: the study writes its tables to out/, a sibling of data/
    from stochastics.recipe.study import read_study_bundle

    ran: list[str] = []
    base = _bundle_steps(ran)

    def catalog(study, progress):
        base[0].run(study, progress)
        study.out_dir.mkdir(parents=True, exist_ok=True)
        shutil.move(study.data_dir / "out" / "rainfall", study.out_dir / "rainfall")

    from stochastics.study.sst_run import Step

    action_steps = [Step("catalog", "materializing", catalog), base[1]]
    store = _store(tmp_path, out_dir="out")
    monkeypatch.setattr(action, "_steps", lambda: action_steps)
    # Act
    outcome, = _run(_payload(), store, tmp_path / "work")
    # Assert
    assert outcome.status, outcome
    assert read_study_bundle(store / "FFRD" / OUTPUT / "study" / "bundle").arrival_rate == pytest.approx(3.25)
