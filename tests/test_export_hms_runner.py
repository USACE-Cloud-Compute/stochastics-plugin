"""export-event for hms-runner: one storm per event, named without "st", as a live Duwamish run confirmed it.

hms-runner 6ebfd39 takes the storm name from storms.csv's ``storm_path``, upper-cases every "st" in its copy of the
storm's DSS file and in its grid filter but not in the .met, keeps the precipitation and temperature grids whose name
contains the storm name, and overwrites lines 0 and 1 of the grid file. ``storm_naming: hms-runner`` therefore names
each event's storm ``e<NNNNNN>_<YYYYMMDD>`` in storms.csv, the DSS file, the .grid blocks and the .met alike.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin.errors import ConfigurationError
from tests.conftest import PAYLOADS, SHG_OUTPUT, seed_shg_store
from tests.test_export_formats import EVENT_INDEX, _engine, _export_document, _run, _set_output


@pytest.fixture(scope="module")
def chain(tmp_path_factory) -> dict[str, Any]:
    """The HEC payload run once (catalog, recipe and its exports), as tests/test_export_formats.py runs it."""
    root = tmp_path_factory.mktemp("hec-runner")
    store_root = root / "stores"
    store = seed_shg_store(store_root)
    _run(PAYLOADS / "hec-exports.payload.json", store_root, root / "work")
    return {"root": root, "store_root": store_root, "store": store, "out": store / SHG_OUTPUT}


RUNNER = {"storm_naming": "hms-runner", "grid_scope": "event", "grid_schema": "hms-4.13", "storm_center_unit": "metre"}


def _runner_document(**attributes: Any) -> dict[str, Any]:
    """The HEC payload's export-event with the hms-runner naming (the RainyDay days dropped)."""
    return _export_document(**{"export_formats": '["storms-csv", "hms-grid", "hms-met", "dss-precipitation"]',
                               **RUNNER, **attributes})


def _expected_name(engine: dict[str, Any], number: int) -> str:
    storm = engine["catalog"].storms[engine["storm"]]
    return f"e{number:06d}_{storm.storm_date:%Y%m%d}"


def test_every_file_names_the_events_own_storm(chain, tmp_path: Path) -> None:
    # Arrange
    document = _runner_document()
    _set_output(document, "runner")

    # Act
    _run(document, chain["store_root"], tmp_path / "work")

    # Assert: storms.csv, the DSS file, the grid blocks and the met name one storm, holding no "st".
    folder = chain["store"] / SHG_OUTPUT / "events" / "runner"
    engine = _engine(chain)
    number = EVENT_INDEX + 1  # the payload numbers CC events from 1
    name = _expected_name(engine, number)
    rows = (folder / "storms-csv" / "storms.csv").read_text(encoding="utf-8").split("\n")[1:]
    paths = [row.split(",")[1] for row in rows]
    assert not any("st" in path for path in paths)
    event_row = next(row.split(",") for row in rows if row.split(",")[0] == str(number))
    storm = engine["catalog"].storms[engine["storm"]]
    assert event_row[1] == f"{name}.dss" and event_row[5] == f"{storm.storm_date:%Y%m%d}"
    assert (folder / "dss-precipitation" / f"{name}.dss").exists()
    grid = (folder / "hms-grid" / "shg.grid").read_bytes().decode("utf-8").split("\r\n")
    assert grid[1] == "     Grid Manager: shg-storms"
    blocks = [line for line in grid if line.startswith("Grid: ")]
    assert blocks == [f"Grid: {name}", f"Grid: {name}"]
    assert f"     Filename: data/{name}.dss" in grid
    met = (folder / "hms-met" / "SST.met").read_bytes().decode("utf-8")
    assert f"Precip Grid Name: {name}" in met and f"Temperature Grid Name: {name}" in met


def test_the_exported_numbering_numbers_routed_events_from_one(chain, tmp_path: Path) -> None:
    document = _runner_document(export_formats='["storms-csv"]', grid_scope=None, event_index=None,
                                numbering="exported")
    _set_output(document, "exported")
    _run(document, chain["store_root"], tmp_path / "work")
    rows = (chain["store"] / SHG_OUTPUT / "events" / "exported" / "storms-csv" / "storms.csv").read_text(
        encoding="utf-8").split("\n")[1:]
    assert [int(row.split(",")[0]) for row in rows] == list(range(1, len(rows) + 1))


def test_the_model_grids_snow_states_pass_through(chain, tmp_path: Path) -> None:
    # Arrange: a model grid file holding a storm grid of its own and a snow-state grid.
    model = chain["store"] / SHG_OUTPUT / "model" / "model.grid"
    model.parent.mkdir(parents=True, exist_ok=True)
    model.write_bytes(b"Grid Manager: Duwamish_SST\r\n     Version: 4.13\r\nEnd:\r\n\r\n"
                       b"Grid: AORC 2015-12-07 T001\r\n     Grid Type: Precipitation\r\nEnd:\r\n\r\n"
                       b"Grid: POR SWE Init\r\n     Grid Type: SWE\r\n"
                       b"     Filename: data\\POR_Init_SWE.dss\r\nEnd:\r\n\r\n"
                       b"Grid: AORC_TEMP\r\n     Grid Type: Temperature\r\nEnd:\r\n\r\n"
                       b"Grid: A2 100yr 24hr fill\r\n     Grid Type: Precipitation-Normal\r\nEnd:\r\n"
                       )
    document = _runner_document(export_formats='["hms-grid"]')
    action = document["actions"][0]
    action["inputs"].append({"name": "model_grid", "store_name": "FFRD", "data_paths": {},
                             "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/model/model.grid"}})
    _set_output(document, "model")

    # Act
    _run(document, chain["store_root"], tmp_path / "work")

    # Assert: the event's two grids, then the snow grid and the -Normal grid; the model's own storm and
    # temperature grids are not carried.
    grid = (chain["store"] / SHG_OUTPUT / "events" / "model" / "hms-grid" / "shg.grid").read_bytes().decode("utf-8")
    names = [line for line in grid.split("\r\n") if line.startswith("Grid: ")]
    assert names[2:] == ["Grid: POR SWE Init", "Grid: A2 100yr 24hr fill"]
    assert "AORC 2015-12-07" not in grid and "AORC_TEMP" not in grid


def test_basin_paths_come_from_the_basin_file_index(chain, tmp_path: Path) -> None:
    from stochastics.recipe.basin_files import BasinFile, BasinFileIndex, add_basin_files, write_basin_index_csv
    from stochastics.recipe.parquet import write_recipe

    from stochastics_plugin import checkpoint

    # Arrange: a recipe whose events read basin files dated at their storms, and the index it was decided on.
    engine = _engine(chain)
    dates = sorted({storm.storm_date.date() for storm in engine["catalog"].storms})
    index = BasinFileIndex(tuple(BasinFile(day, "calib", f"basinmodels/{day.isoformat()}_calib",
                                           f"basinmodels/{day.isoformat()}.control") for day in dates))
    recipe = add_basin_files(engine["recipe"], index, date_source="storm-date",
                             storm_dates=[storm.storm_date for storm in engine["catalog"].storms])
    out = chain["store"] / SHG_OUTPUT
    target = out / "recipes" / "shg-basins"
    write_recipe(target, recipe)
    (target / checkpoint.DIRECTORY_INDEX).write_bytes(checkpoint.canonical_json(checkpoint.directory_index(target)))
    write_basin_index_csv(index, out / "basins" / "index.csv")
    document = _runner_document(export_formats='["storms-csv"]', grid_scope=None, event_index=None,
                                basin_path_template=None)
    action = document["actions"][0]
    for item in action["inputs"]:
        if item["name"] == "recipe":
            item["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/recipes/shg-basins"
    action["inputs"].append({"name": "basin_file_index", "store_name": "FFRD", "data_paths": {},
                             "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/basins/index.csv"}})
    _set_output(document, "basins")

    # Act
    _run(document, chain["store_root"], tmp_path / "work")

    # Assert: each row's basin path is the indexed file of its storm's date.
    rows = (out / "events" / "basins" / "storms-csv" / "storms.csv").read_text(encoding="utf-8").split("\n")[1:]
    for row in rows:
        fields = row.split(",")
        day = date(int(fields[5][:4]), int(fields[5][4:6]), int(fields[5][6:]))
        assert fields[6] == f"basinmodels/{day.isoformat()}_calib"
    assert len(rows) == int(np.count_nonzero(np.asarray(recipe.events()["status"]) == 0))


@pytest.mark.parametrize(("attributes", "match"), [
    ({"storm_center_unit": None}, "storm_center_unit"),
    ({"grid_schema": "hms-4.11"}, "hms-4.13"),
    ({"grid_scope": "catalog"}, "grid_scope 'event'"),
    ({"storm_naming": "storm-cloud"}, "storm_naming 'hms-runner'"),
    ({"dss_include_temperature": "false"}, "temperature"),
    ({"numbering": "exported", "event_number_offset": "1"}, "event_number_offset"),
])
def test_refusals(chain, tmp_path: Path, attributes: dict[str, Any], match: str) -> None:
    with pytest.raises(ConfigurationError, match=match):
        _run(_runner_document(**attributes), chain["store_root"], tmp_path / "work")


@pytest.fixture(scope="module")
def planned_chain(tmp_path_factory) -> dict[str, Any]:
    """The HEC chain planned in slices of two jobs, job 0 numbered 1, as tests/test_fan_out.py plans it."""
    from tests.conftest import payload_document
    from tests.test_fan_out import _plan_outputs

    root = tmp_path_factory.mktemp("hec-runner-plan")
    store_root = root / "stores"
    store = seed_shg_store(store_root)
    document = payload_document("hec-exports")
    sample = document["actions"][0]
    sample["attributes"].update({"events_per_slice": "2", "first_event_number": "1"})
    _plan_outputs(sample, "plan")
    document["actions"] = [sample]
    _run(document, store_root, root / "work")
    return {"store_root": store_root, "out": store / SHG_OUTPUT}


def test_a_slice_job_names_its_storm_as_the_whole_run_does(planned_chain, tmp_path: Path) -> None:
    from tests.test_fan_out import _hec_export, _slices_input, _whole_input

    formats = ["dss-precipitation", "hms-grid", "hms-met"]
    for number in (2, 4):
        planned = _hec_export(_slices_input("plan"), number, f"p-{number}", formats, **RUNNER,
                              dss_include_temperature="true")
        whole = _hec_export(_whole_input("plan"), number, f"w-{number}", formats, first_event_number="1", **RUNNER,
                            dss_include_temperature="true")
        _run(planned, planned_chain["store_root"], tmp_path / f"a-{number}")
        _run(whole, planned_chain["store_root"], tmp_path / f"b-{number}")
        names = [sorted(p.name for p in (planned_chain["out"] / "events" / f"{side}-{number}").rglob("*.dss"))
                 for side in "pw"]
        assert names[0] == names[1] and names[0][0].startswith(f"e{number:06d}_")
    exported = _hec_export(_slices_input("plan"), 2, "x-2", formats, **RUNNER, dss_include_temperature="true",
                           numbering="exported")
    with pytest.raises(ConfigurationError, match="recipe_slices"):
        _run(exported, planned_chain["store_root"], tmp_path / "x")


def test_the_route_run_live_is_qualified_confirmed(chain, tmp_path: Path) -> None:
    from stochastics_plugin.actions.export_event import CONFIRMED_QUALIFICATION, QUALIFICATION

    # The four formats under the hms-runner naming are the files the live Duwamish run (hms-runner 6ebfd39) read.
    document = _runner_document()
    _set_output(document, "confirmed")
    (outcome,) = _run(document, chain["store_root"], tmp_path / "work")
    assert outcome.summary["qualification"] == CONFIRMED_QUALIFICATION == "hms-runner-confirmed"
    assert "provisional_formats" not in outcome.summary

    # The storm-cloud naming, whose names lost their grids live, stays provisional.
    document = _export_document(export_formats='["storms-csv", "dss-precipitation"]', storm_center_unit="metre")
    _set_output(document, "storm-cloud")
    (outcome,) = _run(document, chain["store_root"], tmp_path / "w2")
    assert outcome.summary["qualification"] == QUALIFICATION
    assert outcome.summary["provisional_formats"] == ["storms-csv", "dss-precipitation"]


@pytest.mark.parametrize(("attributes", "provisional"), [
    ({"storm_center_unit": "us-survey-foot"}, ["storms-csv", "hms-met", "dss-precipitation"]),
    ({"dss_include_temperature": "false"}, ["dss-precipitation"]),
])
def test_the_confirmed_qualification_needs_what_the_live_run_had(chain, tmp_path: Path, attributes: dict[str, str],
                                                                provisional: list[str]) -> None:
    from stochastics_plugin.actions.export_event import QUALIFICATION

    # The live run had storm centres in metres and each event's temperature in its storm DSS.
    document = _export_document(export_formats='["storms-csv", "hms-met", "dss-precipitation"]',
                                **{**RUNNER, "dss_include_temperature": "true", **attributes})
    _set_output(document, "unconfirmed")
    (outcome,) = _run(document, chain["store_root"], tmp_path / "work")
    assert outcome.summary["qualification"] == QUALIFICATION
    assert outcome.summary["provisional_formats"] == provisional
