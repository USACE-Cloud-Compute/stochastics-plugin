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


def _bundle_steps(ran: list[str], arm: str = "sop-v2", *, gate: str | None = None, retry: bool = False,
                  overflow: bool = False, broken: bool = False):
    """Fake study steps laying the bundle fixture out as the real steps do.

    The catalog step writes the tables to the study's ``out_dir/rainfall``, the normalized blob beside the source
    catalog (or, with ``overflow``, in an overflow folder outside the study, which ``normalized_catalog.json`` names)
    and the rest in the data folder. ``gate`` fails a gate of that name; ``retry`` defers the step's work with a
    retrying warning; ``broken`` raises a ValueError from inside the step.
    """
    from stochastics.study.sst_run import GateVerdict, Step

    def catalog(study, progress):
        ran.append("catalog")
        if broken:
            raise ValueError("a corrupt array inside the step")
        scratch = study.data_dir.parent / "scratch"
        folder = write_bundle(scratch, arm=arm)
        study.tables.mkdir(parents=True, exist_ok=True)
        for table in sorted((folder / "out" / "rainfall").iterdir()):
            shutil.move(table, study.tables / table.name)
        home = scratch.parent / "overflow" if overflow else study.catalog.parent
        home.mkdir(parents=True, exist_ok=True)
        for blob in sorted((folder / "catalog").iterdir()):
            shutil.move(blob, home / blob.name)
        if overflow:
            record = study.tables / "normalized_catalog.json"
            record.write_text(json.dumps(json.loads(record.read_text("utf-8")) | {"folder": str(home)}),
                              encoding="utf-8")
        shutil.rmtree(folder / "out")
        shutil.rmtree(folder / "catalog")
        shutil.copytree(folder, study.data_dir, dirs_exist_ok=True)
        shutil.rmtree(scratch)
        if gate:
            return [GateVerdict(gate, "fixture-check", "Fixture check", "fail", 1.0, "fails at 1", "It failed.",
                                "Fix the fixture.")]
        if retry:
            return [GateVerdict("catalog", "fixture-disk", "Fixture disk", "warn", None, "warn and retry",
                                "Too little free disk.", "Free some disk.", retry=True)]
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
    assert "catalog/fixture.catalog" in listed and "geometry.npz" in listed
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


def test_an_unknown_step_is_refused_before_the_run(steps, tmp_path):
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


@pytest.mark.parametrize("out_dir", ["out", "data/results", "data"])
def test_the_tables_are_published_wherever_the_study_writes_them(steps, tmp_path, out_dir):
    """An out folder beside the data folder, inside it under another name, or the data folder itself (where the
    tables share the working-file folder)."""
    # Arrange
    from stochastics.recipe.study import read_study_bundle

    steps()
    store = _store(tmp_path, out_dir=out_dir)
    # Act
    outcome, = _run(_payload(), store, tmp_path / "work")
    # Assert
    assert outcome.status, outcome
    bundle = store / "FFRD" / OUTPUT / "study" / "bundle"
    listed = {e["path"] for e in json.loads((bundle / ".files.json").read_text("utf-8"))["files"]}
    assert "out/rainfall/recipe.json" in listed and "rainfall/working-array.npz" not in listed
    assert read_study_bundle(bundle).arrival_rate == pytest.approx(3.25)


def test_a_blob_in_the_overflow_folder_is_published_beside_the_catalog(steps, tmp_path):
    # Arrange
    from stochastics.recipe.study import read_study_bundle

    steps(overflow=True)
    store = _store(tmp_path)
    # Act
    outcome, = _run(_payload(), store, tmp_path / "work")
    # Assert
    assert outcome.status, outcome
    bundle = store / "FFRD" / OUTPUT / "study" / "bundle"
    record = json.loads((bundle / "out" / "rainfall" / "normalized_catalog.json").read_text("utf-8"))
    assert record["folder"] is None
    assert (bundle / "catalog" / record["catalog"]).is_file()
    assert read_study_bundle(bundle).arrival_rate == pytest.approx(3.25)


def test_a_deferred_step_is_refused_and_nothing_is_published(steps, tmp_path):
    # Arrange
    steps(retry=True)
    store = _store(tmp_path)
    # Act / Assert
    with pytest.raises(InputError, match=r"deferred the work of the catalog step.*Too little free disk\. Free some"):
        _run(_payload(), store, tmp_path / "work")
    assert not (store / "FFRD" / OUTPUT / "study" / "bundle").exists()


def test_a_failure_inside_a_step_is_not_a_configuration_refusal(steps, tmp_path):
    # Arrange
    steps(broken=True)
    # Act / Assert
    with pytest.raises(Exception, match="corrupt array") as raised:
        _run(_payload(), _store(tmp_path), tmp_path / "work")
    assert not isinstance(raised.value, ConfigurationError)


def test_the_refusal_names_the_gate_of_the_step_that_stopped(tmp_path):
    """An earlier step's stamped failure, kept in the receipt, is not the gate that stopped this run."""
    # Arrange
    gates = [{"gate": "inputs", "step": "older", "grade": "fail", "label": "Old", "detail": "old.", "fix": ""},
             {"gate": "catalog", "step": "catalog", "grade": "fail", "label": "New", "detail": "new.", "fix": "Fix."}]
    (tmp_path / "run_receipt.json").write_text(json.dumps({"stopped_at": "catalog", "gates": gates}), "utf-8")
    # Act
    refusal = action._refusal(tmp_path)
    # Assert
    assert refusal == "The study stopped at the catalog gate in the catalog step. New: new. Fix."
