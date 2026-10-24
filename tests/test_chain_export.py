"""``export-event`` of chain-gathered forcing (``chain-gages``) and the volume-hydrograph stub.

A chain recipe of an hourly meteorologic record is decided by sample-events; export-event gathers one row's chain
(``stochastics.apply.chains.gather_chain``) and writes its precipitation and temperature series as HEC-DSS gages
(``stochastics.exports.dss.write_gage_series``). The series are compared with the same two calls made directly;
the flow series and the volume hydrograph are the stub of the missing flow gage writer.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from tests.conftest import FLOWS_DATA, FLOWS_OUTPUT, payload_document, seed_flows_store, write_payload

pytestmark = pytest.mark.engine

HOURLY = {"step_hours": 1, "units": {"rain_a": "mm", "rain_b": "mm", "air": "DEG C"}, "time_basis": "utc",
          "record_id": "met-hourly"}
SERIES = {"rain_a": {"variable": "precipitation", "location": "Upper"},
          "rain_b": {"variable": "precipitation", "location": "Lower"},
          "air": {"variable": "temperature", "location": "Basin"}}
STORE = {"name": "FFRD", "store_type": "S3", "profile": "FFRD", "params": {"root": "/model-library/{ATTR::study}"}}


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _hourly_record(path: Path) -> None:
    """Two years of synthetic hourly rain at two sites and air temperature."""
    rng = np.random.default_rng(7)
    hours = 2 * 8784
    start = datetime(2000, 1, 1)
    wet = rng.random(hours) < 0.1
    rain_a = np.where(wet, rng.gamma(0.8, 1.5, hours), 0.0).round(4)
    rain_b = (rain_a * rng.uniform(0.5, 1.5, hours)).round(4)
    air = (10.0 + 12.0 * np.sin(2.0 * np.pi * (np.arange(hours) / 8766.0 - 0.3))).round(3)
    lines = ["date,rain_a,rain_b,air"]
    for k in range(hours - 24):  # 2001 has 8760 hours: the record ends at 2001-12-31T23:00
        lines.append(f"{(start + timedelta(hours=k)).isoformat(timespec='minutes')},{float(rain_a[k])!r},"
                     f"{float(rain_b[k])!r},{float(air[k])!r}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def chain(tmp_path: Path) -> dict[str, Any]:
    """A chain-continuous recipe over the hourly record, decided by sample-events."""
    store_root = tmp_path / "stores"
    store = seed_flows_store(store_root)
    _hourly_record(store / FLOWS_DATA / "met-hourly.csv")
    document = payload_document("chain-continuous")
    action = document["actions"][0]
    action["attributes"] = {"recipe_design_family": "chain-continuous", "master_seed": "11",
                            "record_table": json.dumps(HOURLY), "chain_method": "block", "block_steps": "24",
                            "chain_years": "2", "horizon_years": "1"}
    action["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/data/flows/met-hourly.csv"
    _run(document, store_root, tmp_path / "work-sample")
    return {"store_root": store_root, "store": store}


def _export(**attributes: Any) -> dict[str, Any]:
    values = {"export_formats": ["chain-gages"], "event_index": 1, "first_event_number": 0,
              "record_table": HOURLY, "chain_gage_series": SERIES, "gage_basin_name": "FLOWS",
              "gage_version": "ROW 1", "gage_output_unit": "IN"}
    for key, value in attributes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value
    source = {"name": "recipe", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/chain-continuous"},
              "data_paths": {}, "store_name": "FFRD"}
    record = {"name": "record", "paths": {"default": "{ATTR::scenario}/data/flows/met-hourly.csv"},
              "data_paths": {}, "store_name": "FFRD"}
    return {"attributes": {"study": "flows-fixture", "scenario": "baseline", "output_root": "simulations"},
            "stores": [STORE], "inputs": [], "outputs": [],
            "actions": [{"name": "export-event", "type": "export-event", "description": "Export one chain row.",
                         "attributes": {k: v if isinstance(v, str) else json.dumps(v) for k, v in values.items()},
                         "stores": [], "inputs": [source, record],
                         "outputs": [{"name": "event_products", "paths": {
                             "default": "{ATTR::scenario}/{ATTR::output_root}/events/chain-row"},
                             "data_paths": {}, "store_name": "FFRD"}]}]}


def test_chain_gages_are_the_gathered_record_series(chain, tmp_path: Path) -> None:
    from hecdss import HecDss
    from stochastics.apply.chains import gather_chain
    from stochastics.identity import datetime_from_ticks
    from stochastics.recipe.parquet import read_recipe
    from stochastics.records import read_csv_record

    store = chain["store"]
    outcome, = _run(_export(), chain["store_root"], tmp_path / "work")
    recipe = read_recipe(store / FLOWS_OUTPUT / "recipes" / "chain-continuous")
    record = read_csv_record(store / FLOWS_DATA / "met-hourly.csv", step_hours=1.0, units=HOURLY["units"],
                             time_basis="utc", record_id="met-hourly")
    gathered = gather_chain(recipe, record, 1, names=sorted(SERIES))
    start = datetime_from_ticks(int(gathered.start_ticks))
    assert outcome.summary["files"] == ["chain-gages/event-event-1.dss"]
    assert outcome.summary["chain"]["steps"] == gathered.steps
    dss = HecDss(str(store / FLOWS_OUTPUT / "events" / "chain-row" / "chain-gages" / "event-event-1.dss"))
    try:
        for name, entry in SERIES.items():
            part = "PRECIP-INC" if entry["variable"] == "precipitation" else "TEMPERATURE"
            series = dss.get(f"/FLOWS/{entry['location']}/{part}//1HOUR/ROW 1/")
            expected = np.asarray(gathered.series(name), dtype=np.float64)
            expected = expected / 25.4 if part == "PRECIP-INC" else expected
            assert np.array_equal(np.asarray(series.values, dtype=np.float64), expected), name
            assert series.times[0] == start + timedelta(hours=1)
    finally:
        dss.close()


@pytest.mark.parametrize(("attributes", "error", "match"), [
    ({"chain_gage_series": {"air": {"variable": "flow", "location": "Out"}}}, UnsupportedRequestError, "flow"),
    ({"export_formats": ["volume-hydrograph"]}, UnsupportedRequestError, "flow variable"),
    ({"export_formats": ["chain-gages", "event-manifest"]}, ConfigurationError, "catalog"),
    ({"chain_gage_series": None}, ConfigurationError, "chain_gage_series"),
    ({"chain_gage_series": {"air": {"variable": "wind", "location": "Out"}}}, ConfigurationError, "variable"),
    ({"event_index": None}, ConfigurationError, "event_index"),
])
def test_refusals_exit_2(chain, tmp_path: Path, attributes: dict, error: type, match: str) -> None:
    with pytest.raises(error, match=match) as raised:
        _run(_export(**attributes), chain["store_root"], tmp_path / "work")
    assert raised.value.exit_code == 2


def test_a_foreign_record_and_a_daily_chain_are_refused(chain, tmp_path: Path) -> None:
    store_root, store = chain["store_root"], chain["store"]
    lines = (store / FLOWS_DATA / "met-hourly.csv").read_text(encoding="utf-8").splitlines()
    lines[5] = lines[5].split(",", 1)[0] + ",,0.0,1.0"  # a gap: the record's validity is no longer the decided one
    (store / FLOWS_DATA / "met-hourly-gap.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")
    other = _export()
    other["actions"][0]["inputs"][1]["paths"]["default"] = "{ATTR::scenario}/data/flows/met-hourly-gap.csv"
    with pytest.raises(InputError, match="fingerprint") as raised:
        _run(other, store_root, tmp_path / "work-1")
    assert raised.value.exit_code == 3
    _run(payload_document("chain-continuous"), store_root, tmp_path / "work-daily")
    daily = _export(record_table={"step_hours": 24, "units": {"precip_a": "in", "precip_b": "in",
                                                              "temperature": "degF"}, "time_basis": "utc",
                                  "record_id": "met"},
                    chain_gage_series={"precip_a": {"variable": "precipitation", "location": "A"}},
                    chain_features=["precip_a", "temperature"])
    daily["actions"][0]["inputs"][1]["paths"]["default"] = "{ATTR::scenario}/data/flows/met.csv"
    with pytest.raises(ConfigurationError, match="interval_hours") as raised:
        _run(daily, store_root, tmp_path / "work-2")
    assert raised.value.exit_code == 2
