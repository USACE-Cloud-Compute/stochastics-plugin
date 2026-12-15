"""Decide once, fan out: a planned cloud-compute run through the plugin is the whole run, bit for bit.

``sample-events`` is the planner: it writes the whole recipe at one master seed and its ``recipe_slices``. Every
``export-event`` job reads the plan's side tables and one slice and exports its job's rows; ``assemble-frequency``
joins every job's responses with the planner's recipe. These tests compare each step with the whole run:

- the planner's recipe is the direct generator call, and its slices are ``write_slices`` of that recipe, byte for
  byte, rebuilding it bit for bit;
- the export of a job from its slice equals the export of the same row from the whole recipe (the HEC-HMS ``.met``,
  ``.control`` and ``.grid`` bytes, the DSS grids and series, the notices of rows not routed), for the
  storm-transposition, volume-frequency (with copula-linked and seasonal secondaries) and chain families, a job of
  several rows writing each row as the whole recipe would;
- the fan-in over the jobs' responses (Parquet or peak tables) equals the whole run's assembly, failed and absent
  jobs being missing events with their planned weights;
- and the refusals: both recipe inputs, a realization format from a slice, a job outside the run, another
  numbering, an altered slice, the planner options without their output, and the retired seed source.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import (
    FLOWS_DATA,
    FLOWS_OUTPUT,
    OUTPUT,
    SHG_OUTPUT,
    payload_document,
    seed_flows_store,
    seed_shg_store,
    seed_store,
    write_payload,
)

pytestmark = pytest.mark.engine


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _source(name: str, paths: dict[str, str]) -> dict[str, Any]:
    return {"name": name, "paths": paths, "data_paths": {}, "store_name": "FFRD"}


def _plan_outputs(action: dict[str, Any], name: str) -> None:
    """Point a sample-events action's outputs at ``recipes/<name>/recipe`` and ``recipes/<name>/slices``."""
    base = f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{name}"
    action["outputs"] = [_source("recipe", {"default": f"{base}/recipe"}),
                         _source("recipe_slices", {"default": f"{base}/slices"})]


def _slices_input(name: str) -> dict[str, Any]:
    """The ``recipe_slices`` input of a plan written by ``_plan_outputs``."""
    base = f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{name}"
    return _source("recipe_slices", {"recipe": f"{base}/recipe", "slices": f"{base}/slices"})


def _whole_input(name: str) -> dict[str, Any]:
    """The whole-recipe input of a plan written by ``_plan_outputs``."""
    return _source("recipe", {"default": f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{name}/recipe"})


def _read_plan(output: Path, name: str) -> tuple[Any, Any]:
    from stochastics.recipe.parquet import read_recipe
    from stochastics.recipe.slices import read_slice_index

    return read_recipe(output / "recipes" / name / "recipe"), read_slice_index(output / "recipes" / name / "slices")


def _files(directory: Path) -> dict[str, bytes]:
    """Every file an export wrote below a directory, by relative path (not the directory index, which records the
    DSS files' digests, nor the run's checkpoint marker)."""
    return {p.relative_to(directory).as_posix(): p.read_bytes() for p in sorted(directory.rglob("*"))
            if p.is_file() and p.name != ".files.json" and not p.name.endswith(".checkpoint.json")}


# -- the planner -------------------------------------------------------------------------------------------------

@pytest.fixture
def six_storm(tmp_path: Path) -> dict[str, Any]:
    store_root = tmp_path / "stores"
    return {"store_root": store_root, "store": seed_store(store_root)}


def test_the_planner_writes_the_whole_recipe_and_its_slices(six_storm, tmp_path: Path) -> None:
    from stochastics.recipe.slices import join_slices, read_slice_index, write_slices
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import UniformTranspositionDesign

    from tests.test_sst_generators import _binding, _grid

    # Arrange: the plan payload (two strata of five events, four jobs per slice, job 0 numbered 1).
    store = six_storm["store"]
    catalog, kernels = _binding()
    direct = generate_sst_fixed_quota(UniformTranspositionDesign(2), catalog, kernels, grid=_grid(),
                                      events_per_stratum=5, master_seed=4242)
    expected = write_slices(direct, tmp_path / "direct", events_per_slice=4, first_job_number=1)

    # Act
    outcome, = _run(payload_document("sample-events-plan"), six_storm["store_root"], tmp_path / "work")
    recipe, index = _read_plan(store / OUTPUT, "plan")

    # Assert
    assert recipe.fingerprint == direct.fingerprint
    assert index == read_slice_index(tmp_path / "direct") == expected
    for record in index.slices:
        assert (store / OUTPUT / "recipes" / "plan" / "slices" / record.file).read_bytes() == \
            (tmp_path / "direct" / record.file).read_bytes()
    joined = join_slices(store / OUTPUT / "recipes" / "plan" / "slices", recipe=recipe)
    assert [c.content_sha256 for c in joined.chunks] == [c.content_sha256 for c in recipe.chunks]
    assert outcome.summary["recipe_slices"] == {
        "jobs": 10, "rows_per_job": 1, "events_per_slice": 4, "slices": 3, "first_job_number": 1,
        "routed": index.routed, "index_fingerprint": index.fingerprint}


def test_the_planner_cuts_a_single_pass_recipe_into_strata(six_storm, tmp_path: Path) -> None:
    # Arrange
    document = payload_document("sample-events-plan")
    document["actions"][0]["attributes"].update({"strata_per_chunk": "1", "rows_per_job": "2"})

    # Act
    _run(document, six_storm["store_root"], tmp_path / "work")
    recipe, index = _read_plan(six_storm["store"] / OUTPUT, "plan")

    # Assert: two chunks of whole strata, the same fingerprint, jobs of two rows.
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import UniformTranspositionDesign

    from tests.test_sst_generators import _binding, _grid

    catalog, kernels = _binding()
    direct = generate_sst_fixed_quota(UniformTranspositionDesign(2), catalog, kernels, grid=_grid(),
                                      events_per_stratum=5, master_seed=4242)
    assert len(recipe.chunks) == 2 and recipe.fingerprint == direct.fingerprint
    assert (index.rows_per_job, index.jobs, index.events_per_slice) == (2, 5, 4)


@pytest.mark.parametrize(("changes", "match"), [
    ({"events_per_slice": "4", "drop_slices": True}, "declare it"),
    ({"rows_per_job": "3"}, "whole number of jobs"),
    ({"uncertainty_mode": "FullUncertainty", "realization_count": "2", "strata_per_chunk": "1"}, "single-pass"),
])
def test_planner_refusals_exit_2(six_storm, tmp_path: Path, changes: dict, match: str) -> None:
    # Arrange
    document = payload_document("sample-events-plan")
    action = document["actions"][0]
    if changes.pop("drop_slices", False):
        action["outputs"] = [o for o in action.get("outputs", []) if o["name"] != "recipe_slices"]
        document["outputs"] = [o for o in document["outputs"] if o["name"] != "recipe_slices"]
    action["attributes"].update(changes)

    # Act / Assert
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(document, six_storm["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


def test_the_retired_seed_source_is_refused(six_storm, tmp_path: Path) -> None:
    # Arrange
    document = payload_document("sample-events-plan")
    document["actions"][0]["attributes"]["seed_source"] = "seeds-json"

    # Act / Assert
    with pytest.raises(ConfigurationError, match="'seeds-json' is not one of") as raised:
        _run(document, six_storm["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


# -- export-event: the storm-transposition HEC formats -----------------------------------------------------------

@pytest.fixture(scope="module")
def hec(tmp_path_factory) -> dict[str, Any]:
    """The shg-storms HEC chain, planned: sample-events with slices of two jobs, job 0 numbered 1."""
    root = tmp_path_factory.mktemp("hec-plan")
    store_root = root / "stores"
    store = seed_shg_store(store_root)
    document = payload_document("hec-exports")
    sample = document["actions"][0]
    sample["attributes"].update({"events_per_slice": "2", "first_event_number": "1"})
    _plan_outputs(sample, "plan")
    document["actions"] = [sample]
    _run(document, store_root, root / "work")
    return {"root": root, "store_root": store_root, "store": store, "out": store / SHG_OUTPUT}


def _hec_export(source: dict[str, Any], number: int, name: str, formats: list[str], **attributes: str) -> dict:
    """The HEC payload's export-event action alone, reading ``source`` for event job ``number``."""
    document = payload_document("hec-exports")
    export = document["actions"][1]
    export["attributes"].update({"export_formats": json.dumps(formats), "event_index": str(number), **attributes})
    export["inputs"] = [source] + [i for i in export["inputs"] if i["name"] != "recipe"]
    export["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/events/{name}"
    document["actions"] = [export]
    return document


def _dss_cells(path: Path) -> dict[str, np.ndarray]:
    from tests.test_export_formats import _dss_cells as cells

    return cells(path)


@pytest.mark.parametrize("number", [1, 2, 4])
def test_a_storm_transposition_job_exports_the_whole_runs_event(hec, tmp_path: Path, number: int) -> None:
    # Arrange
    formats = ["hms-met", "hms-grid", "dss-precipitation"]
    planned = _hec_export(_slices_input("plan"), number, f"planned-{number}", formats)
    whole = _hec_export(_whole_input("plan"), number, f"whole-{number}", formats, first_event_number="1")

    # Act
    ours, = _run(planned, hec["store_root"], tmp_path / "work-planned")
    theirs, = _run(whole, hec["store_root"], tmp_path / "work-whole")

    # Assert: the text files byte for byte, the DSS grids cell for cell, the same file list.
    a, b = hec["out"] / "events" / f"planned-{number}", hec["out"] / "events" / f"whole-{number}"
    mine, expected = _files(a), _files(b)
    assert mine.keys() == expected.keys()
    for name, data in expected.items():
        if name.endswith(".dss"):
            mine_cells, their_cells = _dss_cells(a / name), _dss_cells(b / name)
            assert mine_cells.keys() == their_cells.keys()
            assert all(np.array_equal(mine_cells[k], their_cells[k], equal_nan=True) for k in their_cells)
        else:
            assert mine[name] == data, name
    assert ours.summary["job"] == {"job": number - 1, "rows": [number - 1], "first_job_number": 1}
    assert ours.summary["files"] == theirs.summary["files"]


@pytest.mark.parametrize(("formats", "match"), [(["storms-csv"], "every row of a realization"),
                                                (["event-manifest"], "every row of a realization"),
                                                (["event-manifest-row"], "every row of a realization")])
def test_a_realization_format_needs_the_whole_recipe(hec, tmp_path: Path, formats: list[str], match: str) -> None:
    # Arrange
    document = _hec_export(_slices_input("plan"), 1, "realization", formats)

    # Act / Assert
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(document, hec["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


@pytest.mark.parametrize(("change", "error", "match", "code"), [
    ("both", ConfigurationError, "exactly one of the inputs", 2),
    ("outside", ConfigurationError, "not a job of this run", 2),
    ("numbering", ConfigurationError, "first_job_number", 2),
    ("altered", InputError, "differs from its index", 3),
])
def test_export_refusals(hec, tmp_path: Path, change: str, error: type, match: str, code: int) -> None:
    # Arrange
    formats = ["hms-met"]
    document = _hec_export(_slices_input("plan"), 1, f"refused-{change}", formats)
    action = document["actions"][0]
    if change == "both":
        action["inputs"].append(_whole_input("plan"))
    elif change == "outside":
        action["attributes"]["event_index"] = "99"
    elif change == "numbering":
        action["attributes"]["first_event_number"] = "0"
    else:
        # A copy of the plan whose first slice lost a byte: the directory index refuses it.
        copy = hec["out"] / "recipes" / "altered"
        if not copy.exists():
            shutil.copytree(hec["out"] / "recipes" / "plan", copy)
            path = copy / "slices" / "slice-00000.parquet"
            data = path.read_bytes()
            path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
        action["inputs"][0] = _slices_input("altered")

    # Act / Assert
    with pytest.raises(error, match=match) as raised:
        _run(document, hec["store_root"], tmp_path / "work")
    assert raised.value.exit_code == code


# -- export-event: volume-frequency with secondaries, and chains -------------------------------------------------

@pytest.fixture
def flows(tmp_path: Path) -> dict[str, Any]:
    """The flows store, planned: a volume-frequency run with secondaries and a chain-inflow-events run."""
    from tests.test_flow_export import CONTROL, INFLOW

    store_root = tmp_path / "stores"
    store = seed_flows_store(store_root)
    shutil.copyfile(CONTROL, store / FLOWS_DATA / "Event.control")
    volume = payload_document("volume-frequency")
    action = volume["actions"][0]
    action["attributes"].update({"events_per_slice": "4", "first_event_number": "0"})
    _plan_outputs(action, "volume")
    _run(volume, store_root, tmp_path / "work-volume")
    pairs = payload_document("volume-frequency")
    action = pairs["actions"][0]
    action["attributes"].update({"events_per_slice": "4", "first_event_number": "0", "rows_per_job": "2"})
    _plan_outputs(action, "volume-pairs")
    _run(pairs, store_root, tmp_path / "work-pairs")
    inflow = payload_document("chain-continuous")
    action = inflow["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] not in ("secondary_patterns", "secondary_record")]
    action["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/data/flows/inflow.csv"
    action["attributes"].update({"recipe_design_family": "chain-inflow-events", "record_table": json.dumps(INFLOW),
                                 "chain_method": "block", "block_steps": "5", "chain_window_steps": "30",
                                 "chain_months": json.dumps([3, 4]), "chain_years": "5", "events_per_slice": "3",
                                 "first_event_number": "0"})
    for name in ("horizon_years", "chain_features"):
        action["attributes"].pop(name, None)
    _plan_outputs(action, "inflow")
    _run(inflow, store_root, tmp_path / "work-inflow")
    return {"store_root": store_root, "store": store, "out": store / FLOWS_OUTPUT}


def _flow_export(kind: str, source: dict[str, Any], number: int, name: str, **attributes: Any) -> dict:
    """A volume-hydrograph (with its secondaries) or chain-gages export of event job ``number`` from ``source``."""
    from tests.test_flow_export import GAGES, INFLOW, TRIBUTARY, _export

    if kind == "volume":
        inputs = [_source("hydrograph_patterns", {"default": "{ATTR::scenario}/data/flows/hydrograph-patterns.json"}),
                  _source("secondary_patterns", {"default": "{ATTR::scenario}/data/flows/secondary-patterns.json"}),
                  _source("record", {"default": "{ATTR::scenario}/data/flows/records/tributary.csv"})]
        values = {"export_formats": ["volume-hydrograph"], "secondary_gages": GAGES, "record_table": TRIBUTARY}
    else:
        inputs = [_source("record", {"default": "{ATTR::scenario}/data/flows/inflow.csv"})]
        values = {"export_formats": ["chain-gages"], "record_table": INFLOW,
                  "chain_gage_series": {"flow": {"variable": "flow", "location": "Inflow"}}}
    attributes.setdefault("first_event_number", None)  # a planned job's numbering is its slice index's
    document = _export("unused", inputs, output=f"events/{name}", event_index=number, **values, **attributes)
    action = document["actions"][0]
    action["inputs"] = [source] + [i for i in action["inputs"] if i["name"] != "recipe"]
    return document


def _series_of(directory: Path, summary: dict[str, Any]) -> dict[str, np.ndarray]:
    """Every DSS series a flow export wrote, by pathname."""
    from tests.test_flow_export import _series

    out = {}
    for entry in summary.get("files", []):
        if entry.endswith(".dss"):
            for pathname in summary["pathnames"]:
                out[f"{entry}|{pathname}"] = np.asarray(_series(directory / entry, pathname).values,
                                                        dtype=np.float64)
    return out


@pytest.mark.parametrize(("kind", "plan"), [("volume", "volume"), ("chain", "inflow")])
def test_a_flow_job_exports_the_whole_runs_event(flows, tmp_path: Path, kind: str, plan: str) -> None:
    # Arrange: every job of the run, routed or not.
    _, index = _read_plan(flows["out"], plan)
    for number in range(index.jobs):
        planned = _flow_export(kind, _slices_input(plan), number, f"{plan}-planned-{number}")
        whole = _flow_export(kind, _whole_input(plan), number, f"{plan}-whole-{number}", first_event_number=0)

        # Act
        ours, = _run(planned, flows["store_root"], tmp_path / f"work-planned-{number}")
        theirs, = _run(whole, flows["store_root"], tmp_path / f"work-whole-{number}")

        # Assert
        a, b = flows["out"] / "events" / f"{plan}-planned-{number}", flows["out"] / "events" / f"{plan}-whole-{number}"
        assert sorted(_files(a)) == sorted(_files(b))
        assert ours.summary.get("files") == theirs.summary.get("files")
        assert ours.summary.get("pathnames") == theirs.summary.get("pathnames")
        mine, expected = _series_of(a, ours.summary), _series_of(b, theirs.summary)
        assert mine.keys() == expected.keys()
        assert all(mine[k].tobytes() == expected[k].tobytes() for k in expected)
        for name in _files(b):
            if name.endswith(".json"):
                assert (a / name).read_bytes() == (b / name).read_bytes()


def test_a_job_of_two_rows_exports_each_row_as_the_whole_recipe(flows, tmp_path: Path) -> None:
    # Arrange
    _, index = _read_plan(flows["out"], "volume-pairs")
    assert index.rows_per_job == 2

    # Act: job 1 holds rows 2 and 3.
    planned = _flow_export("volume", _slices_input("volume-pairs"), 1, "pairs-planned")
    ours, = _run(planned, flows["store_root"], tmp_path / "work-planned")

    # Assert
    assert ours.summary["rows"] == [2, 3]
    for row, summary in zip([2, 3], ours.summary["events"], strict=True):
        whole = _flow_export("volume", _whole_input("volume-pairs"), row, f"pairs-whole-{row}", first_event_number=0)
        theirs, = _run(whole, flows["store_root"], tmp_path / f"work-whole-{row}")
        a = flows["out"] / "events" / "pairs-planned" / f"row-{row}"
        b = flows["out"] / "events" / f"pairs-whole-{row}"
        assert sorted(_files(a)) == sorted(_files(b))
        assert summary.get("files") == theirs.summary.get("files")
        mine, expected = _series_of(a, summary), _series_of(b, theirs.summary)
        assert mine.keys() == expected.keys() and all(mine[k].tobytes() == expected[k].tobytes() for k in expected)


# -- assemble-frequency over the jobs' responses -----------------------------------------------------------------

def _planned_fan_in(six_storm: dict[str, Any], tmp_path: Path) -> tuple[Any, Any]:
    """Plan the six-storm run and return its recipe and slice index."""
    _run(payload_document("sample-events-plan"), six_storm["store_root"], tmp_path / "work-plan")
    return _read_plan(six_storm["store"] / OUTPUT, "plan")


@pytest.mark.parametrize("policy", ["renormalize_within_bin", "treat_as_non_exceeding"])
@pytest.mark.parametrize("kind", ["parquet", "peaks"])
def test_the_fan_in_of_the_jobs_is_the_whole_runs_assembly(six_storm, tmp_path: Path, kind: str, policy: str) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.results import read_frequency_curves
    from stochastics.postprocess.table import EventTable
    from stochastics.recipe.slices import read_job

    from tests.test_assemble_frequency import RUNS, _peak_text, _put_responses, _relative, _responses, _values

    # Arrange: every job's responses from its own rows; job 3 absent, job 5 failed.
    store = six_storm["store"]
    recipe, index = _planned_fan_in(six_storm, tmp_path)
    tables = __import__("stochastics.recipe.parquet", fromlist=["read_recipe"]).read_recipe(
        store / OUTPUT / "recipes" / "plan" / "recipe", events=False)
    absent, failed = 3, 5
    kept = []
    for job in range(index.jobs):
        number = index.first_job_number + job
        rows = read_job(store / OUTPUT / "recipes" / "plan" / "slices", job, recipe=tables, index=index)
        if job == absent:
            continue
        values = _values(rows)
        if kind == "parquet":
            _put_responses(store, f"{RUNS}/jobs/{number}.parquet", _responses(rows, values))
        else:
            row = int(rows.events()["event_index"][0])
            entries = {row + index.first_job_number: float(values[0])} if np.isfinite(values[0]) else {}
            path = store / RUNS / "jobs" / f"24h_peaks_{number}.csv"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(_peak_text(entries), encoding="utf-8")
        if job != failed:
            kept.append(int(rows.events()["event_index"][0]))
    (store / RUNS / "statuses.json").write_text(json.dumps({str(index.first_job_number + failed): "FAILED"}),
                                                encoding="utf-8")
    inputs = {"recipe": {"default": "baseline/simulations/recipes/plan/recipe"},
              "slice_index": {"default": "baseline/simulations/recipes/plan/slices/index.json"},
              "job_statuses": {"default": _relative(f"{RUNS}/statuses.json")}}
    attributes = {"level_nodes": "12", "aep_nodes": "10", "first_event_number": str(index.first_job_number),
                  "realization_count": "1", "events_per_realization": str(index.jobs),
                  "missing_event_policy": policy}
    if kind == "parquet":
        inputs["event_responses"] = {"default": _relative(f"{RUNS}/jobs/{{event_number}}.parquet")}
        target = "J1/Outflow"
    else:
        inputs["event_peaks"] = {"default": _relative(f"{RUNS}/jobs/24h_peaks_{{event_number}}.csv")}
        attributes["peak_duration_steps"] = "24"
        attributes["peak_units"] = {"J1/FLOW": "cfs"}
        target = "J1/FLOW@24"
    attributes["targets"] = [target]
    from tests.test_assemble_frequency import _payload

    # Act
    outcome, = _run(_payload(inputs, attributes, f"planned-{kind}-{policy}"), six_storm["store_root"],
                    tmp_path / "work-fan-in")

    # Assert: the whole run's assembly with the absent and failed jobs' rows missing.
    whole = _responses(recipe)
    events = recipe.events()
    keep = np.isin(np.asarray(whole.table["event_index"]), kept)
    from stochastics.responses.model import ResponseTable, RoutedResponses

    trimmed = RoutedResponses(whole.metadata, ResponseTable({n: np.asarray(whole.table[n])[keep]
                                                             for n in whole.table.names}))
    table = EventTable.from_recipe(recipe, trimmed)
    curve = assemble(table, measures.StratifiedAnnual(missing_event_policy=policy), level_nodes=12, aep_nodes=10)
    ours, _ = read_frequency_curves(store / RUNS / f"planned-{kind}-{policy}" / "frequency.curves.parquet")
    level_rows = np.asarray(ours["axis"]) == "aep-at-level"
    assert np.asarray(ours["value"])[level_rows].tobytes() == curve.aep_at_level[0].tobytes()
    diagnostics = json.loads((store / RUNS / f"planned-{kind}-{policy}" / "frequency.diagnostics.json").read_text())
    record = diagnostics["events"]
    assert record["layout"] == "planned" and record["jobs"] == index.jobs
    assert record["absent_job_numbers"] == [index.first_job_number + absent]
    assert record["failed_job_numbers"] == [index.first_job_number + failed]
    assert record["events"] == events.rows and outcome.summary["events"] == events.rows


@pytest.mark.parametrize(("change", "match"), [("first", "first_job_number"), ("count", "jobs")])
def test_a_fan_in_against_another_plan_is_refused(six_storm, tmp_path: Path, change: str, match: str) -> None:
    from tests.test_assemble_frequency import RUNS, _payload, _relative

    # Arrange
    _, index = _planned_fan_in(six_storm, tmp_path)
    inputs = {"recipe": {"default": "baseline/simulations/recipes/plan/recipe"},
              "slice_index": {"default": "baseline/simulations/recipes/plan/slices/index.json"},
              "event_responses": {"default": _relative(f"{RUNS}/jobs/{{event_number}}.parquet")}}
    attributes = {"first_event_number": str(index.first_job_number), "realization_count": "1",
                  "events_per_realization": str(index.jobs)}
    if change == "first":
        attributes["first_event_number"] = "0"
    else:
        attributes["events_per_realization"] = str(index.jobs + 1)

    # Act / Assert
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(_payload(inputs, attributes), six_storm["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2
