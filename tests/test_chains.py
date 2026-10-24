"""The date-index chain families of sample-events, per their input contract.

Every recipe the action writes is compared with ``generate_continuous_met`` or ``generate_inflow_record_events``
called directly on the same record (``read_csv_record`` with the same table spec) and settings; the refusals exit
2 (``docs/design/chain-input-contract.md``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import FLOWS_FIXTURE, FLOWS_OUTPUT, payload_document, seed_flows_store, write_payload

pytestmark = pytest.mark.engine

MET = {"step_hours": 24, "units": {"precip_a": "in", "precip_b": "in", "temperature": "degF"}, "time_basis": "utc",
       "record_id": "met"}
INFLOW = {"step_hours": 24, "units": {"flow": "cfs"}, "time_basis": "utc", "record_id": "usgs:fixture"}


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


@pytest.fixture
def flows(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_flows_store(store_root)


def _document(name: str = "chain", record: str = "met.csv", **attributes: Any) -> dict[str, Any]:
    """The chain-continuous sample payload with attributes replaced (None removes one) and the recipe at ``name``."""
    document = payload_document("chain-continuous")
    action = document["actions"][0]
    values = action["attributes"]
    for key, value in attributes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value if isinstance(value, str) else json.dumps(value)
    action["inputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/data/flows/{record}"
    action["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{name}"
    return document


def _inflow(name: str = "inflow", **attributes: Any) -> dict[str, Any]:
    base = {"recipe_design_family": "chain-inflow-events", "record_table": INFLOW, "chain_method": "block",
            "block_steps": "5", "chain_window_steps": "30", "chain_months": [3, 4], "chain_years": "5",
            "horizon_years": None, "chain_features": None}
    return _document(name, "inflow.csv", **{**base, **attributes})


def _recipe(store: Path, name: str) -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(store / FLOWS_OUTPUT / "recipes" / name)


def _record(spec: dict[str, Any], name: str) -> Any:
    from stochastics.records import read_csv_record

    return read_csv_record(FLOWS_FIXTURE / name, step_hours=float(spec["step_hours"]), units=spec["units"],
                           time_basis=spec["time_basis"], record_id=spec["record_id"])


def test_the_sample_payload_is_the_engines_recipe(flows, tmp_path: Path) -> None:
    from stochastics.recipe.chain_drivers import generate_continuous_met

    store_root, store = flows
    outcome, = _run(payload_document("chain-continuous"), store_root, tmp_path / "work")
    engine = generate_continuous_met(_record(MET, "met.csv"), years=4, horizon_years=2, master_seed=20261024,
                                     method="knn", features=["precip_a", "temperature"])
    ours = _recipe(store, "chain-continuous")
    assert ours.fingerprint == engine.fingerprint
    assert ours.manifest.design == "chain-continuous" and ours.events().rows == 4
    assert outcome.summary["record"]["record_id"] == "met"


@pytest.mark.parametrize("mode", ["FullUncertainty", "Predictive"])
def test_record_knowledge_uncertainty_is_the_engines(flows, tmp_path: Path, mode: str) -> None:
    from stochastics.chains import SeasonWindow
    from stochastics.recipe.chain_drivers import generate_continuous_met

    store_root, store = flows
    attributes: dict[str, Any] = {"uncertainty_mode": mode, "record_uncertainty": "true",
                                  "variant_block_steps": "180",
                                  "season_window": {"kind": "day-of-year", "half_width": 20}}
    options: dict[str, Any] = {}
    if mode == "FullUncertainty":
        attributes["realization_count"] = "2"
        options["realizations"] = 2
    _run(_document(mode, **attributes), store_root, tmp_path / "work")
    engine = generate_continuous_met(_record(MET, "met.csv"), years=4, horizon_years=2, master_seed=20261024,
                                     method="knn", features=["precip_a", "temperature"], mode=mode,
                                     record_uncertainty=True, variant_block_steps=180,
                                     season_window=SeasonWindow.day_of_year(20), **options)
    assert _recipe(store, mode).fingerprint == engine.fingerprint


def test_inflow_event_windows_are_the_engines(flows, tmp_path: Path) -> None:
    from stochastics.recipe.chain_drivers import generate_inflow_record_events

    store_root, store = flows
    _run(_inflow(), store_root, tmp_path / "work")
    engine = generate_inflow_record_events(_record(INFLOW, "inflow.csv"), method="block", block_steps=5, years=5,
                                           window_steps=30, months=[3, 4], master_seed=20261024)
    ours = _recipe(store, "inflow")
    assert ours.fingerprint == engine.fingerprint and ours.events().rows == 10


def test_inflow_horizons_on_a_supplied_grid_are_the_engines(flows, tmp_path: Path) -> None:
    from stochastics.chains import SeasonWindow
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.chain_drivers import generate_inflow_record_events

    store_root, store = flows
    attributes = {"chain_structure": "horizons", "horizon_years": "1", "horizon_start_month": "10",
                  "chain_window_steps": None, "chain_months": None, "chain_method": "stationary",
                  "block_steps": None, "mean_block_steps": "12.5", "chain_years": "3",
                  "season_window": {"kind": "month", "tolerance": 2}, "time_step_hours": "24",
                  "window_steps": "366", "critical_duration_hours": "24", "anchor_year": "2003"}
    _run(_inflow("horizons", **attributes), store_root, tmp_path / "work")
    engine = generate_inflow_record_events(
        _record(INFLOW, "inflow.csv"), method="stationary", mean_block_steps=12.5, years=3, structure="horizons",
        horizon_years=1, horizon_start_month=10, season_window=SeasonWindow.month(2), master_seed=20261024,
        grid=GridDeclaration(24.0, 366, 24.0, anchor_year=2003))
    assert _recipe(store, "horizons").fingerprint == engine.fingerprint


@pytest.mark.parametrize(("attributes", "match"), [
    ({"seed_source": "seeds-json", "event_number": "0", "master_seed": None}, "master-seed"),
    ({"chain_structure": "horizons"}, "chain-inflow-events"),
    ({"horizon_years": None}, "horizon_years"),
    ({"time_step_hours": "24"}, "needs all of"),
    ({"season_window": {"kind": "week"}}, "season_window"),
    ({"season_window": {"kind": "month", "half_width": 3}}, "does not take half_width"),
    ({"secondary_mode": "engine-parity"}, "rainfall-frequency, volume-frequency"),
    ({"events_per_stratum": "3"}, "another family"),
    ({"magnitude_stratification": {"type": "MagnitudeStratification"}}, "another family"),
])
def test_precheck_refusals_exit_2(flows, tmp_path: Path, attributes: dict, match: str) -> None:
    store_root, _ = flows
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(_document(**attributes), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_inflow_needs_its_method(flows, tmp_path: Path) -> None:
    store_root, _ = flows
    with pytest.raises(ConfigurationError, match="needs chain_method"):
        _run(_inflow(chain_method=None), store_root, tmp_path / "work")


def test_input_refusals(flows, tmp_path: Path) -> None:
    store_root, store = flows
    document = _document("x")
    document["actions"][0]["inputs"].append({"name": "frequency_curve", "paths": {
        "default": "{ATTR::scenario}/data/flows/flow-curve.json"}, "data_paths": {}, "store_name": "FFRD"})
    with pytest.raises(ConfigurationError, match="frequency_curve"):
        _run(document, store_root, tmp_path / "work-1")
    with pytest.raises(ConfigurationError, match="record_table"):
        _run(_document("y", record_table=None), store_root, tmp_path / "work-2")
    with pytest.raises(InputError, match="record") as raised:
        _run(_document("z", record_table={**MET, "units": {"rain": "in"}}), store_root, tmp_path / "work-3")
    assert raised.value.exit_code == 3
    with pytest.raises(ConfigurationError, match="engine refused"):
        _run(_document("w", chain_years="3"), store_root, tmp_path / "work-4")
