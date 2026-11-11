"""``export-event`` of flow series for HEC-HMS source elements: volume hydrographs and inflow chains.

A volume-frequency recipe and a chain-inflow-events recipe of the flows fixture are decided by sample-events; the
export writes the event's flow as an HEC-DSS flow series (``stochastics.exports.dss.write_flow_series``), the HEC-HMS
gage file that names it (``stochastics.exports.hms_gage.write_gage_file``) and, with a control specification, the
control rewritten to the series' window. Every file is compared with the same Stochastics calls made directly: the
scaled hydrograph of ``write_volume_event``, the gathered chain of ``gather_chain``, bit for bit.
"""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from tests.conftest import (
    FLOWS_DATA,
    FLOWS_FIXTURE,
    FLOWS_OUTPUT,
    ROOT,
    payload_document,
    seed_flows_store,
    write_payload,
)

pytestmark = pytest.mark.engine

STORE = {"name": "FFRD", "store_type": "S3", "profile": "FFRD", "params": {"root": "/model-library/{ATTR::study}"}}
INFLOW = {"step_hours": 24, "units": {"flow": "cfs"}, "time_basis": "utc", "record_id": "usgs:fixture"}
MODIFIED = "2026-10-24T08:30:00"
CONTROL = ROOT / "tests" / "fixtures" / "shg-storms" / "hms" / "SST.control"
SECONDARY_INPUTS = ("secondary_patterns", "secondary_record")


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _source(name: str, key: str) -> dict[str, Any]:
    return {"name": name, "paths": {"default": key}, "data_paths": {}, "store_name": "FFRD"}


def _sample(store_root: Path, work: Path, family: str, name: str, record: str | None = None,
            **attributes: Any) -> None:
    """Decide a recipe of the flows fixture with sample-events (None removes an attribute)."""
    document = payload_document(family)
    action = document["actions"][0]
    for key, value in attributes.items():
        if value is None:
            action["attributes"].pop(key, None)
        else:
            action["attributes"][key] = value if isinstance(value, str) else json.dumps(value)
    if "secondaries" not in action["attributes"]:
        action["inputs"] = [s for s in action["inputs"] if s["name"] not in SECONDARY_INPUTS]
    if record is not None:
        action["inputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/data/flows/{record}"
    action["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{name}"
    _run(document, store_root, work)


@pytest.fixture
def flows(tmp_path: Path) -> dict[str, Any]:
    """The flows store with a volume-frequency recipe (no secondaries) and a chain-inflow-events recipe."""
    store_root = tmp_path / "stores"
    store = seed_flows_store(store_root)
    shutil.copyfile(CONTROL, store / FLOWS_DATA / "Event.control")
    _sample(store_root, tmp_path / "work-volume", "volume-frequency", "volume", secondaries=None,
            secondary_mode=None)
    _sample(store_root, tmp_path / "work-inflow", "chain-continuous", "inflow", record="inflow.csv",
            recipe_design_family="chain-inflow-events", record_table=INFLOW, chain_method="block", block_steps="5",
            chain_window_steps="30", chain_months=[3, 4], chain_years="5", horizon_years=None, chain_features=None)
    return {"store_root": store_root, "store": store}


def _recipe(store: Path, name: str) -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(store / FLOWS_OUTPUT / "recipes" / name)


def _export(recipe: str, inputs: list[dict[str, Any]], output: str = "events/flow", **attributes: Any) -> dict:
    """An export-event payload of one recipe (attributes given as values; None removes one)."""
    # The whole-recipe exports here number the recipe's rows from 0 (row = event_index).
    values: dict[str, Any] = {"event_index": 0, "first_event_number": 0, "gage_basin_name": "FLOWS",
                              "gage_version": "EVENT",
                              "gage_modified_time": MODIFIED}
    for key, value in attributes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    sources = [_source("recipe", f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{recipe}"), *inputs]
    return {"attributes": {"study": "flows-fixture", "scenario": "baseline", "output_root": "simulations"},
            "stores": [STORE], "inputs": [], "outputs": [],
            "actions": [{"name": "export-event", "type": "export-event", "description": "Export one event's flow.",
                         "attributes": {k: v if isinstance(v, str) else json.dumps(v) for k, v in values.items()},
                         "stores": [], "inputs": sources,
                         "outputs": [_source("event_products", f"{{ATTR::scenario}}/{{ATTR::output_root}}/{output}")]}]}


def _volume(**attributes: Any) -> dict:
    inputs = [_source("hydrograph_patterns", "{ATTR::scenario}/data/flows/hydrograph-patterns.json")]
    if attributes.pop("control", False):
        inputs.append(_source("control_specification", "{ATTR::scenario}/data/flows/Event.control"))
    return _export("volume", inputs, **{"export_formats": ["volume-hydrograph"], **attributes})


def _chain(**attributes: Any) -> dict:
    inputs = [_source("record", "{ATTR::scenario}/data/flows/inflow.csv")]
    if attributes.pop("control", False):
        inputs.append(_source("control_specification", "{ATTR::scenario}/data/flows/Event.control"))
    values = {"export_formats": ["chain-gages"], "record_table": INFLOW,
              "chain_gage_series": {"flow": {"variable": "flow", "location": "Inflow"}}, **attributes}
    return _export("inflow", inputs, **values)


def _series(path: Path, pathname: str) -> Any:
    from hecdss import HecDss

    HecDss.set_global_debug_level(1)
    dss = HecDss(str(path))
    try:
        return dss.get(pathname)
    finally:
        dss.close()


def _routed_row(recipe: Any) -> tuple[int, int]:
    """A routed and an unrouted event row of a recipe."""
    columns = recipe.events().columns
    status = np.asarray(columns["status"])
    index = np.asarray(columns["event_index"])
    return int(index[np.flatnonzero(status == 0)[0]]), int(index[np.flatnonzero(status != 0)[0]])


def _expected_inflow(recipe: Any, row: int) -> np.ndarray:
    """The scaled hydrograph of a row, from the Stochastics calls directly."""
    from stochastics.apply.hydrograph import write_volume_event
    from stochastics.hydrograph_preparation import prepare_hydrograph_patterns, primary_source_units

    from stochastics_plugin.actions._records import hydrograph_entries

    read = hydrograph_entries(json.loads((FLOWS_FIXTURE / "hydrograph-patterns.json").read_text(encoding="utf-8")))
    grid = recipe.manifest.grid
    preparation = prepare_hydrograph_patterns(read["entries"], time_step_hours=grid.time_step_hours,
                                              window_steps=grid.window_steps,
                                              critical_duration_hours=grid.critical_duration_hours,
                                              default_base=read["base"])
    prepared = preparation.to_prepared(grid, primary_source_units(str(recipe.units["name"][0])))
    inflow = np.empty(recipe.manifest.grid.window_steps)
    write_volume_event(recipe, row, prepared, inflow)
    return inflow


def test_the_volume_hydrograph_is_the_scaled_event_inflow(flows, tmp_path: Path) -> None:
    from stochastics.exports.dss import flow_series_window
    from stochastics.exports.hms_gage import GageRecord, write_gage_file
    from stochastics.exports.hms_met import rewrite_control
    from stochastics.identity import datetime_from_ticks

    store = flows["store"]
    recipe = _recipe(store, "volume")
    row, _ = _routed_row(recipe)
    outcome, = _run(_volume(event_index=row, control=True), flows["store_root"], tmp_path / "work")
    folder = store / FLOWS_OUTPUT / "events" / "flow" / "volume-hydrograph"
    stem = f"event-event-{row}"
    assert outcome.summary["files"] == [f"volume-hydrograph/{stem}.dss", f"volume-hydrograph/{stem}.gage",
                                        "volume-hydrograph/Event.control"]
    assert outcome.summary["pathnames"] == ["/FLOWS/Inflow/FLOW//1DAY/EVENT/"]
    expected = _expected_inflow(recipe, row)
    series = _series(folder / f"{stem}.dss", "/FLOWS/Inflow/FLOW//1Day/EVENT/")
    columns = recipe.events().columns
    start = datetime_from_ticks(int(columns["event_start"][list(columns["event_index"]).index(row)]))
    assert (series.units, series.data_type) == ("CFS", "INST-VAL")
    assert list(series.times) == [start + timedelta(days=k) for k in range(expected.size)]
    assert np.array_equal(np.asarray(series.values, dtype=np.float64).view(np.uint64), expected.view(np.uint64))
    window = flow_series_window(start, expected.size, interval_hours=24)
    gage = write_gage_file([GageRecord(name="Inflow", gage_type="Flow", dss_file_name=f"data\\{stem}.dss",
                                       dss_pathname="/FLOWS/Inflow/FLOW//1DAY/EVENT/", windows=[window])],
                           manager_name="event", modified=datetime.fromisoformat(MODIFIED))
    assert (folder / f"{stem}.gage").read_bytes() == gage.encode("utf-8")
    control = rewrite_control(CONTROL.read_bytes().decode("utf-8"), start=window[0], end=window[1])
    assert (folder / "Event.control").read_bytes() == control.encode("utf-8")
    assert outcome.summary["control"] == {"start": window[0].isoformat(), "end": window[1].isoformat()}
    assert (outcome.summary["primary_source"], outcome.summary["flow_unit"]) == ("Inflow", "cfs")


def test_a_volume_hydrograph_takes_its_location_manager_and_directory(flows, tmp_path: Path) -> None:
    store = flows["store"]
    row, _ = _routed_row(_recipe(store, "volume"))
    _run(_volume(event_index=row, gage_location="Lake Inflow", gage_manager_name="Study", gage_dss_directory="dss",
                 output_stem="vh"), flows["store_root"], tmp_path / "work")
    text = (store / FLOWS_OUTPUT / "events" / "flow" / "volume-hydrograph" / f"vh-event-{row}.gage").read_bytes(
        ).decode("utf-8")
    assert text.startswith("Gage Manager: Study\r\n")
    assert f"     Filename: dss\\vh-event-{row}.dss\r\n" in text
    assert "     Pathname: /FLOWS/Lake Inflow/FLOW//1DAY/EVENT/\r\n" in text


def test_an_unrouted_volume_event_writes_its_notice(flows, tmp_path: Path) -> None:
    store = flows["store"]
    _, skipped = _routed_row(_recipe(store, "volume"))
    outcome, = _run(_volume(event_index=skipped), flows["store_root"], tmp_path / "work")
    assert outcome.summary["files"] == [f"volume-hydrograph/event-event-{skipped}.not-routed.json"]
    assert outcome.summary["not_routed"]["formats"] == ["volume-hydrograph"]
    assert not list((store / FLOWS_OUTPUT / "events" / "flow" / "volume-hydrograph").glob("*.dss"))


COPULA = "a" * 64 + "#0"
SEASONAL = "b" * 64 + "#0"
TRIBUTARY = {"step_hours": 24, "units": {"flow": "cfs"}, "time_basis": "utc", "record_id": "tributary"}
GAGES = {COPULA: {"location": "Tributary"}, SEASONAL: {"location": "Creek"}}


def _with_secondaries(**attributes: Any) -> dict:
    """A volume-hydrograph export of the recipe with secondaries, with every secondary input."""
    document = _volume(**{"secondary_gages": GAGES, "record_table": TRIBUTARY, **attributes})
    document["actions"][0]["inputs"] += [
        _source("secondary_patterns", "{ATTR::scenario}/data/flows/secondary-patterns.json"),
        _source("record", "{ATTR::scenario}/data/flows/records/tributary.csv")]
    return document


def _expected_secondaries(store: Path, recipe: Any, row: int) -> dict[str, np.ndarray]:
    """Each secondary's inflow of a row, from the Stochastics calls directly."""
    from stochastics.apply.secondaries import write_copula_secondary_event, write_seasonal_secondary_event
    from stochastics.hydrograph_preparation import prepare_hydrograph_patterns, primary_source_units
    from stochastics.records import read_csv_record

    from stochastics_plugin.actions._records import hydrograph_entries

    grid = recipe.manifest.grid
    document = json.loads((FLOWS_FIXTURE / "secondary-patterns.json").read_text(encoding="utf-8"))[COPULA]
    read = hydrograph_entries(document)
    prepared = prepare_hydrograph_patterns(read["entries"], time_step_hours=grid.time_step_hours,
                                           window_steps=grid.window_steps,
                                           critical_duration_hours=grid.critical_duration_hours,
                                           default_base=read["base"]).to_prepared(grid, primary_source_units(COPULA))
    copula = np.empty(grid.window_steps)
    write_copula_secondary_event(recipe, row, COPULA, prepared, copula)
    record = read_csv_record(store / FLOWS_DATA / "records" / "tributary.csv", step_hours=24.0,
                             units=TRIBUTARY["units"], time_basis="utc", record_id="tributary")
    seasonal = np.empty(grid.window_steps)
    write_seasonal_secondary_event(recipe, row, SEASONAL, np.asarray(record.values["flow"], dtype=np.float64),
                                   seasonal, record=record.chain_record())
    return {"Tributary": copula, "Creek": seasonal}


def test_every_source_of_a_volume_event_is_exported(flows, tmp_path: Path) -> None:
    """The primary and both secondaries (copula-linked and seasonal kNN) become one flow gage each."""
    store_root, store = flows["store_root"], flows["store"]
    _sample(store_root, tmp_path / "work-secondaries", "volume-frequency", "volume")
    recipe = _recipe(store, "volume")
    row, _ = _routed_row(recipe)
    outcome, = _run(_with_secondaries(event_index=row), store_root, tmp_path / "work")
    assert outcome.summary["pathnames"] == ["/FLOWS/Inflow/FLOW//1DAY/EVENT/", "/FLOWS/Tributary/FLOW//1DAY/EVENT/",
                                            "/FLOWS/Creek/FLOW//1DAY/EVENT/"]
    assert [s["source"] for s in outcome.summary["series"]] == ["primary", COPULA, SEASONAL]
    assert "secondaries_not_exported" not in outcome.summary
    folder = store / FLOWS_OUTPUT / "events" / "flow" / "volume-hydrograph"
    expected = {"Inflow": _expected_inflow(recipe, row), **_expected_secondaries(store, recipe, row)}
    times = None
    for location, values in expected.items():
        series = _series(folder / f"event-event-{row}.dss", f"/FLOWS/{location}/FLOW//1Day/EVENT/")
        assert (series.units, series.data_type) == ("CFS", "INST-VAL")
        assert np.array_equal(np.asarray(series.values, dtype=np.float64).view(np.uint64), values.view(np.uint64))
        times = times or list(series.times)
        assert list(series.times) == times
    text = (folder / f"event-event-{row}.gage").read_bytes().decode("utf-8")
    assert [line for line in text.split("\r\n") if line.startswith("Gage: ")] == [
        "Gage: Inflow", "Gage: Tributary", "Gage: Creek"]


@pytest.mark.parametrize("scaling_mode", ["entire_pattern", "peak_duration_window"])
@pytest.mark.parametrize("duration", [24, 72])
def test_a_copula_secondary_is_exported_on_its_own_critical_duration(flows, tmp_path: Path, duration: int,
                                                                    scaling_mode: str) -> None:
    """A copula-linked secondary whose critical duration differs from the primary's 48 hours is prepared on its own."""
    from dataclasses import replace

    from stochastics.apply.secondaries import write_copula_secondary_event
    from stochastics.hydrograph_preparation import prepare_hydrograph_patterns, primary_source_units

    from stochastics_plugin.actions._records import hydrograph_entries

    # Arrange: the sample payload's secondaries with the copula-linked one at its own duration.
    store_root, store = flows["store_root"], flows["store"]
    secondaries = json.loads(payload_document("volume-frequency")["actions"][0]["attributes"]["secondaries"])
    for declaration in secondaries:
        if declaration["token"] == COPULA:
            declaration["critical_duration_hours"] = duration
    _sample(store_root, tmp_path / "work-secondaries", "volume-frequency", "volume", secondaries=secondaries)
    recipe = _recipe(store, "volume")
    row, _ = _routed_row(recipe)
    gages = {**GAGES, COPULA: {"location": "Tributary", "scaling_mode": scaling_mode}}

    # Act
    _run(_with_secondaries(event_index=row, secondary_gages=gages), store_root, tmp_path / "work")

    # Assert: the copula series equals the kernel fed with the patterns prepared at the secondary's duration, and
    # that preparation differs from the primary duration's (so the duration matters).
    read = hydrograph_entries(json.loads((FLOWS_FIXTURE / "secondary-patterns.json").read_text(encoding="utf-8"))
                              [COPULA])
    grid = recipe.manifest.grid
    assert grid.critical_duration_hours == 48.0

    def prepared_at(hours: float) -> Any:
        at = replace(grid, critical_duration_hours=hours)
        return prepare_hydrograph_patterns(read["entries"], time_step_hours=at.time_step_hours,
                                           window_steps=at.window_steps, critical_duration_hours=hours,
                                           default_base=read["base"]).to_prepared(at, primary_source_units(COPULA))

    own = prepared_at(float(duration))
    assert own.summary.content_sha256 == recipe.secondary_patterns[COPULA].content_sha256
    assert not np.array_equal(own.summary["peak_value"], prepared_at(48.0).summary["peak_value"])
    expected = np.empty(grid.window_steps)
    write_copula_secondary_event(recipe, row, COPULA, own, expected, scaling_mode=scaling_mode)
    folder = store / FLOWS_OUTPUT / "events" / "flow" / "volume-hydrograph"
    series = _series(folder / f"event-event-{row}.dss", "/FLOWS/Tributary/FLOW//1Day/EVENT/")
    assert np.array_equal(np.asarray(series.values, dtype=np.float64).view(np.uint64), expected.view(np.uint64))


@pytest.mark.parametrize(("changes", "error", "match", "code"), [
    ({"secondary_gages": {COPULA: {"location": "Tributary"}}}, ConfigurationError, "missing", 2),
    ({"secondary_gages": {**GAGES, "c" * 64 + "#0": {"location": "X"}}}, ConfigurationError, "not decided", 2),
    ({"secondary_gages": {COPULA: {"location": "Tributary"}, SEASONAL: {"location": "Tributary"}}},
     ConfigurationError, "own gage location", 2),
    ({"secondary_gages": {**GAGES, SEASONAL: {"location": "Creek", "series": "stage"}}}, ConfigurationError,
     "series", 2),
    ({"secondary_gages": {**GAGES, COPULA: {"location": "T", "scaling_mode": "window"}}}, ConfigurationError,
     "scaling_mode", 2),
    ({"record_table": None}, ConfigurationError, "record_table", 2),
])
def test_secondary_refusals(flows, tmp_path: Path, changes: dict, error: type, match: str, code: int) -> None:
    store_root, store = flows["store_root"], flows["store"]
    _sample(store_root, tmp_path / "work-secondaries", "volume-frequency", "volume")
    row, _ = _routed_row(_recipe(store, "volume"))
    with pytest.raises(error, match=match) as raised:
        _run(_with_secondaries(event_index=row, **changes), store_root, tmp_path / "work")
    assert raised.value.exit_code == code


def test_a_record_other_than_the_recipe_s_is_refused(flows, tmp_path: Path) -> None:
    store_root, store = flows["store_root"], flows["store"]
    _sample(store_root, tmp_path / "work-secondaries", "volume-frequency", "volume")
    row, _ = _routed_row(_recipe(store, "volume"))
    lines = (store / FLOWS_DATA / "records" / "tributary.csv").read_text(encoding="utf-8").splitlines()
    date, value = lines[40].split(",")
    lines[40] = f"{date},{float(value) * 2.0!r}"
    (store / FLOWS_DATA / "records" / "tributary-other.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    document = _with_secondaries(event_index=row)
    document["actions"][0]["inputs"][-1]["paths"]["default"] = "{ATTR::scenario}/data/flows/records/tributary-other.csv"
    with pytest.raises(ConfigurationError, match="fingerprint") as raised:
        _run(document, store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_a_record_without_seasonal_secondaries_is_refused(flows, tmp_path: Path) -> None:
    row, _ = _routed_row(_recipe(flows["store"], "volume"))
    document = _volume(event_index=row)
    document["actions"][0]["inputs"].append(_source("record", "{ATTR::scenario}/data/flows/records/tributary.csv"))
    with pytest.raises(ConfigurationError, match="seasonal") as raised:
        _run(document, flows["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


@pytest.mark.parametrize("data_type", [None, "PER-AVER", "INST-VAL"])
def test_an_inflow_chain_exports_its_flow_series(flows, tmp_path: Path, data_type: str | None) -> None:
    from stochastics.apply.chains import gather_chain
    from stochastics.exports.dss import flow_series_window
    from stochastics.identity import datetime_from_ticks
    from stochastics.records import read_csv_record

    store = flows["store"]
    entry = {"variable": "flow", "location": "Inflow"}
    if data_type is not None:
        entry["data_type"] = data_type
    kind = data_type or "PER-AVER"
    outcome, = _run(_chain(event_index=2, chain_gage_series={"flow": entry}, control=True), flows["store_root"],
                    tmp_path / "work")
    recipe = _recipe(store, "inflow")
    record = read_csv_record(store / FLOWS_DATA / "inflow.csv", step_hours=24.0, units=INFLOW["units"],
                             time_basis="utc", record_id=INFLOW["record_id"])
    gathered = gather_chain(recipe, record, 2, names=["flow"])
    start = datetime_from_ticks(int(gathered.start_ticks))
    folder = store / FLOWS_OUTPUT / "events" / "flow" / "chain-gages"
    assert outcome.summary["files"] == ["chain-gages/event-event-2.dss", "chain-gages/event-event-2.gage",
                                        "chain-gages/Event.control"]
    series = _series(folder / "event-event-2.dss", "/FLOWS/Inflow/FLOW//1Day/EVENT/")
    expected = np.asarray(gathered.series("flow"), dtype=np.float64)
    offset = 1 if kind == "PER-AVER" else 0
    assert (series.units, series.data_type) == ("CFS", kind)
    assert list(series.times) == [start + timedelta(days=k + offset) for k in range(expected.size)]
    assert np.array_equal(np.asarray(series.values, dtype=np.float64).view(np.uint64), expected.view(np.uint64))
    window = flow_series_window(start, expected.size, interval_hours=24, data_type=kind)
    assert outcome.summary["series"][0]["window"] == [window[0].isoformat(), window[1].isoformat()]
    text = (folder / "event-event-2.gage").read_bytes().decode("utf-8")
    assert "     Gage Type: Flow\r\n" in text and "     Data Source Type: External DSS\r\n" in text
    assert outcome.summary["control"] == {"start": window[0].isoformat(), "end": window[1].isoformat()}


@pytest.mark.parametrize(("document", "error", "match", "code"), [
    (lambda: _volume(gage_modified_time=None), ConfigurationError, "gage_modified_time", 2),
    (lambda: _volume(gage_modified_time="yesterday at noon"), ConfigurationError, "ISO 8601", 2),
    (lambda: _volume(event_index=None), ConfigurationError, "event_index", 2),
    (lambda: _volume(export_formats=["volume-hydrograph", "event-manifest"]), ConfigurationError, "catalog", 2),
    (lambda: _export("inflow", [_source("hydrograph_patterns", "{ATTR::scenario}/data/flows/hydrograph-patterns.json")],
                     export_formats=["volume-hydrograph"]), InputError, "volume-frequency recipe", 3),
    (lambda: _chain(gage_modified_time=None), ConfigurationError, "gage_modified_time", 2),
    (lambda: _chain(chain_gage_series={"flow": {"variable": "flow", "location": "In", "data_type": "PER-CUM"}}),
     ConfigurationError, "data_type", 2),
    (lambda: _chain(chain_gage_series={"flow": {"variable": "precipitation", "location": "In",
                                                "data_type": "PER-AVER"}}), ConfigurationError, "data_type", 2),
])
def test_refusals(flows, tmp_path: Path, document: Any, error: type, match: str, code: int) -> None:
    with pytest.raises(error, match=match) as raised:
        _run(document(), flows["store_root"], tmp_path / "work")
    assert raised.value.exit_code == code


def test_patterns_other_than_the_recipe_s_are_refused(flows, tmp_path: Path) -> None:
    store = flows["store"]
    row, _ = _routed_row(_recipe(store, "volume"))
    document = json.loads((FLOWS_FIXTURE / "hydrograph-patterns.json").read_text(encoding="utf-8"))
    document["patterns"] = document["patterns"][:2]
    (store / FLOWS_DATA / "other-patterns.json").write_text(json.dumps(document), encoding="utf-8")
    payload = _volume(event_index=row)
    payload["actions"][0]["inputs"][1]["paths"]["default"] = "{ATTR::scenario}/data/flows/other-patterns.json"
    with pytest.raises(ConfigurationError, match="pattern table") as raised:
        _run(payload, flows["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


def test_a_build_without_the_flow_writer_is_the_stub(flows, tmp_path: Path, monkeypatch) -> None:
    from stochastics_plugin.actions import export_event

    module, names, issue = export_event.GAGE_EXPORTERS["flow-series"]
    monkeypatch.setitem(export_event.GAGE_EXPORTERS, "flow-series", (module, (*names, "write_flow_records"), issue))
    with pytest.raises(UnsupportedRequestError, match="write_flow_records") as raised:
        _run(_volume(), flows["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


@pytest.mark.parametrize("family", ["volume", "inflow"])
def test_flow_exports_use_the_shared_gage_entry_point(flows, tmp_path: Path, monkeypatch, family: str) -> None:
    from stochastics.exports import dss

    calls = []
    original = dss.write_gage_series

    def observed(*args, **kwargs):
        calls.append((kwargs["variable"], kwargs["data_type"]))
        return original(*args, **kwargs)

    monkeypatch.setattr(dss, "write_gage_series", observed)
    if family == "volume":
        row, _ = _routed_row(_recipe(flows["store"], "volume"))
        document = _volume(event_index=row)
    else:
        document = _chain(event_index=2)
    _run(document, flows["store_root"], tmp_path / "work")
    assert calls == [("flow", "INST-VAL" if family == "volume" else "PER-AVER")]


def test_an_upstream_without_shared_flow_support_is_refused(flows, tmp_path: Path, monkeypatch) -> None:
    from stochastics.exports import dss

    monkeypatch.setattr(dss, "GAGE_VARIABLES", ("precipitation", "temperature"))
    with pytest.raises(UnsupportedRequestError, match="flow"):
        _run(_volume(), flows["store_root"], tmp_path / "work")


def test_the_sample_payload_decides_and_exports_an_event(tmp_path: Path) -> None:
    """``payloads/volume-hydrograph.payload.json``: sample-events, then the flow series of a routed event."""
    store_root = tmp_path / "stores"
    store = seed_flows_store(store_root)
    outcomes = _run(payload_document("volume-hydrograph"), store_root, tmp_path / "work")
    assert [outcome.summary["formats"] for outcome in outcomes[1:]] == [["volume-hydrograph"]]
    recipe = _recipe(store, "volume-hydrograph")
    row = 7
    assert recipe.events()["status"][row] == 0
    expected = {"Inflow": _expected_inflow(recipe, row), **_expected_secondaries(store, recipe, row)}
    for location, values in expected.items():
        series = _series(store / FLOWS_OUTPUT / "events" / "event-7" / "volume-hydrograph" / "event-event-7.dss",
                         f"/FLOWS/{location}/FLOW//1Day/EVENT 7/")
        assert np.array_equal(np.asarray(series.values, dtype=np.float64), values), location


def test_a_build_without_the_secondary_kernels_is_the_stub(flows, tmp_path: Path, monkeypatch) -> None:
    from stochastics_plugin.actions import export_event

    module, names, issue = export_event.GAGE_EXPORTERS["secondary-apply"]
    monkeypatch.setitem(export_event.GAGE_EXPORTERS, "secondary-apply", ("stochastics.apply.absent", names, issue))
    with pytest.raises(UnsupportedRequestError, match="stochastics.apply.absent") as raised:
        _run(_volume(), flows["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2
