"""The FFRD tutorial (``tutorials/ffrd-local``, ``docs/guide/ffrd-tutorial.md``) runs as it is written.

Each step folder holds the cccli compute file, the compute manifest and the payload the manifest becomes. The plugin
steps run end to end on the shg-storms fixture through ``cli.run_payload``, one export job per CC event of the
compute file's generator. The kept runners are not run: the fan-in reads a peak table per event job written in
hms-runner's layout as a stand-in.
"""

from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from jsonschema import Draft202012Validator

from stochastics_plugin import cli
from tests.conftest import ROOT, SHG_FIXTURE, SHG_OUTPUT, _seed_directory, seed_shg_store

TUTORIAL = ROOT / "tutorials" / "ffrd-local"
STEPS = sorted(path for path in TUTORIAL.iterdir() if path.is_dir())
SCHEMA = json.loads((ROOT / "manifests" / "schemas" / "compute-manifest-schema.json").read_text(encoding="utf-8"))
RUN = f"{SHG_OUTPUT}/ffrd-tutorial"


def _json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _as_payload(document: dict[str, Any]) -> dict[str, Any]:
    """The payload cccli writes for a compute manifest."""
    return {"attributes": document["inputs"]["payload_attributes"], "stores": document["stores"],
            "inputs": document["inputs"]["data_sources"], "outputs": document["outputs"],
            "actions": document["actions"]}


def test_the_steps_are_the_tutorials() -> None:
    assert [step.name for step in STEPS] == ["1-prepare", "2-sample-events", "3-export-run", "4-export-event",
                                             "5-assemble-frequency"]
    guide = (ROOT / "docs" / "guide" / "ffrd-tutorial.md").read_text(encoding="utf-8")
    for step in STEPS:
        assert f"`{step.name}/`" in guide, step.name


@pytest.mark.parametrize("step", STEPS, ids=lambda p: p.name)
def test_each_step_is_a_valid_cccli_compute(step: Path) -> None:
    manifest = _json(step / "compute-manifest.json")
    errors = sorted(Draft202012Validator(SCHEMA).iter_errors(manifest), key=lambda e: list(e.absolute_path))
    assert not errors, [f"{list(e.absolute_path)}: {e.message}" for e in errors]
    assert manifest["plugin_definition"] == "stochastics-plugin-local"
    assert _json(step / "payload.json") == _as_payload(manifest)
    compute = _json(step / "compute.json")
    assert compute["event"]["compute-manifests"] == ["compute-manifest.json"]
    plugins = [_json(step / plugin) for plugin in compute["plugins"]]
    assert [plugin["name"] for plugin in plugins] == ["stochastics-plugin-local"]
    assert {c["value"] for c in plugins[0]["credentials"]} <= set(compute["secrets-manager"]["secrets"])


@pytest.fixture(scope="module")
def tutorial(tmp_path_factory) -> dict[str, Any]:
    """Every plugin step run in order on the seeded fixture, with a stand-in peak table per event job."""
    work = tmp_path_factory.mktemp("ffrd-tutorial")
    store_root = work / "stores"
    store = seed_shg_store(store_root)
    _seed_directory(SHG_FIXTURE / "aorc-cache", store / SHG_OUTPUT / "catalog" / "aorc-cache")
    outcomes: dict[str, list[str]] = {}

    def run(step: Path, event: int | None = None) -> None:
        suffix = "" if event is None else f"-{event}"
        payload = work / f"{step.name}{suffix}.json"
        payload.write_bytes((step / "payload.json").read_bytes())
        if event is not None:
            os.environ["CC_EVENT_NUMBER"] = str(event)
        try:
            ran = cli.run_payload(cli.load_payload_file(payload), cli.local_store_factory(store_root),
                                  work_root=work / f"work-{step.name}{suffix}")
        finally:
            os.environ.pop("CC_EVENT_NUMBER", None)
        outcomes.setdefault(step.name, []).extend(outcome.status for outcome in ran)

    from stochastics.recipe.parquet import read_recipe

    prepare, sample, export_run, export_event, fan_in = STEPS
    for step in (prepare, sample, export_run):
        run(step)
    base = store / RUN
    generator = _json(export_event / "compute.json")["generator"]
    depths = np.asarray(read_recipe(base / "recipe").events()["basin_average_depth"], dtype=np.float64)
    for event in range(generator["start"], generator["end"] + 1):
        run(export_event, event)
        peaks = base / "events" / str(event) / "hms-runner" / "1h_peaks.csv"  # hms-runner's table, a stand-in
        peaks.parent.mkdir(parents=True, exist_ok=True)
        peak = float(300.0 * depths[event - 1] + 10.0)
        peaks.write_text(f"eventNumber,//OUTLET/FLOW//1Hour/RUN:SST/\n{event},{peak!r},\n", encoding="utf-8")
    run(fan_in)
    return {"base": base, "outcomes": outcomes, "generator": generator}


def test_every_plugin_step_runs(tutorial) -> None:
    assert tutorial["outcomes"] == {"1-prepare": ["computed"], "2-sample-events": ["computed"],
                                    "3-export-run": ["computed"], "4-export-event": ["computed"] * 6,
                                    "5-assemble-frequency": ["computed"]}
    assert {p.name for p in (tutorial["base"] / "frequency").iterdir()} >= {
        "ffrd-tutorial.curves.parquet", "ffrd-tutorial.curves.csv", "ffrd-tutorial.diagnostics.json"}


def test_the_event_jobs_are_the_plans(tutorial) -> None:
    index = _json(tutorial["base"] / "slices" / "index.json")
    # The recipe of the pinned Stochastics release (docs/guide/ffrd-tutorial.md, "A live run").
    assert index["recipe_fingerprint"] == "36113c82823bbfd2cd6029eb457409f4c42430bf66c9a297c33e09489dd468ab"
    attributes = _json(TUTORIAL / "5-assemble-frequency" / "payload.json")["actions"][0]["attributes"]
    jobs = int(attributes["realization_count"]) * int(attributes["events_per_realization"])
    assert index["jobs"] == jobs == tutorial["generator"]["end"] - tutorial["generator"]["start"] + 1


def test_the_runner_files_name_the_same_storms(tutorial) -> None:
    base = tutorial["base"]
    with (base / "run-files" / "storms-csv" / "storms.csv").open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    assert [int(row["event_number"]) for row in rows] == list(range(1, 7))
    for row in rows:
        event = base / "events" / row["event_number"]
        assert (event / "dss-precipitation" / row["storm_path"]).is_file(), row
        assert {"shg.grid", "SST.met", "SST.control"} <= {p.name for p in event.rglob("*")}
    run_files = base / "run-files"
    blocks = _json(run_files / "ffrd-blocks" / "blocks.json")
    assert [n for b in blocks for n in range(b["block_event_start"], b["block_event_end"] + 1)] == list(range(1, 7))
    assert _json(run_files / "ffrd-seeds" / "seeds.json")
    for number in range(1, 7):
        assert (run_files / "failure-elevations" / "event-data" / str(number) / "system-response"
                / "failure_elevations.json").is_file()
