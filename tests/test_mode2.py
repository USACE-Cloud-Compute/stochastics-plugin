"""The rainfall-frequency (Mode 2) family of sample-events, per the owner-accepted input contract.

The fixture (``tests/fixtures/mode2``) holds the persisted inputs as their Stochastics writers write them. Every
recipe the action writes is compared with ``generate_rainfall_frequency`` called directly on the records' readers;
the refusals follow the contract's exit-code table (``docs/design/mode2-input-contract.md`` §4).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError, NumericalError, PluginError
from tests.conftest import MODE2_DATA, MODE2_FIXTURE, MODE2_OUTPUT, payload_document, seed_mode2_store, write_payload

pytestmark = pytest.mark.engine

MAGNITUDE = {"type": "MagnitudeStratification", "min_aep": 0.002, "max_aep": 0.5, "number_of_bins": 2,
             "scale": "normal", "rule": "midpoint", "skip_event_aep": None}
MONTHS = [1, 1, 1, 2, 3, 4, 5, 5, 4, 3, 2, 1]


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def mode2_store(tmp_path: Path) -> tuple[Path, Path]:
    """A store seeded with the mode2 fixture: (store root, FFRD store)."""
    store_root = tmp_path / "stores"
    return store_root, seed_mode2_store(store_root)


def _whole(**attributes: Any) -> dict[str, Any]:
    document = payload_document("rainfall-frequency")
    action = document["actions"][0]["attributes"]
    for name, value in attributes.items():
        if value is None:
            action.pop(name, None)
        else:
            action[name] = value if isinstance(value, str) else json.dumps(value)
    return document


def mode2_event_document(number: int, *, rule: str = "midpoint", **attributes: Any) -> dict[str, Any]:
    """A PointEstimate cc-per-event Mode 2 job of a one-realization run (2 bins x 2 events, numbered from 0)."""
    document = payload_document("rainfall-frequency-seeds")
    action = document["actions"][0]
    values = action["attributes"]
    for name in ("areal_reduction_uncertainty", "run_seed"):
        values.pop(name)
    values.update({"uncertainty_mode": "PointEstimate", "realization_count": "1", "event_number": str(number),
                   "magnitude_stratification": json.dumps({**MAGNITUDE, "rule": rule})})
    values.update({k: v if isinstance(v, str) else json.dumps(v) for k, v in attributes.items()})
    action["outputs"][0]["paths"]["default"] = ("{ATTR::scenario}/{ATTR::output_root}/recipes/mode2-run/events/"
                                                f"{number}")
    return document


def _engine(mode: str = "PointEstimate", **changes: Any) -> Any:
    """The direct generator call on the fixture's records (the summary and units documents)."""
    from stochastics.contracts import ForcingUnitsDocument, PatternSummaryDocument
    from stochastics.frequency.arf_table import ArealReductionFactor
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.recipe.rainfall import generate_rainfall_frequency
    from stochastics.sampling.stratify import MagnitudeStratification

    units = ForcingUnitsDocument.read(MODE2_FIXTURE / "forcing-units")
    summary = PatternSummaryDocument.read(MODE2_FIXTURE / "pattern-summary", units=units)
    arguments = {"curve": FrequencyCurve.from_json(MODE2_FIXTURE / "frequency-curve.json"),
                 "magnitude": MagnitudeStratification.from_dict(MAGNITUDE), "grid": summary.grid,
                 "patterns": summary.summary, "units": units.units, "events_per_bin": 3, "master_seed": 20261022,
                 "seasonality": [float(m) for m in MONTHS], "areal_reduction": ArealReductionFactor.from_dict(
                     {"fixed_factor": 0.9}), "mode": mode}
    arguments.update(changes)
    return generate_rainfall_frequency(**arguments)


def _recipe(store: Path, name: str) -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(store / MODE2_OUTPUT / "recipes" / name)


def test_the_whole_run_is_the_engines_recipe(tmp_path: Path) -> None:
    store_root, store = mode2_store(tmp_path)
    outcome, = _run(payload_document("rainfall-frequency"), store_root, tmp_path / "work")
    recipe = _recipe(store, "mode2-point-estimate")
    assert recipe.manifest.fingerprint == _engine().manifest.fingerprint
    assert recipe.manifest.design == "rainfall-frequency" and recipe.manifest.counts.events_per_realization == 6
    assert outcome.summary["frequency_curve_contract"] == "hydroforcing.frequency.curve"
    assert outcome.summary["inputs"]["grid_fingerprint"] == recipe.manifest.inputs["grid_fingerprint"]


def test_the_archive_and_the_documents_give_the_same_recipe(tmp_path: Path) -> None:
    store_root, store = mode2_store(tmp_path)
    document = payload_document("rainfall-frequency")
    action = document["actions"][0]
    action["inputs"] = [action["inputs"][0], {"name": "storm_patterns", "paths": {
        "default": "{ATTR::scenario}/data/mode2/patterns.stochastics-patterns"}, "data_paths": {},
        "store_name": "FFRD"}]
    action["outputs"][0]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/recipes/from-archive"
    _run(document, store_root, tmp_path / "work")
    assert _recipe(store, "from-archive").manifest.fingerprint == _engine().manifest.fingerprint


def test_the_curve_record_is_chosen_by_its_contract(tmp_path: Path) -> None:
    from stochastics.recipe.rainfall import StoredPointMean

    store_root, store = mode2_store(tmp_path)
    document = _whole()
    action = document["actions"][0]
    action["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/data/mode2/stored-point-mean.json"
    action["outputs"][0]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/recipes/stored"
    outcome, = _run(document, store_root, tmp_path / "work")
    assert outcome.summary["frequency_curve_contract"] == "stochastics.recipe.stored-point-mean"
    stored = StoredPointMean.from_document(json.loads((MODE2_FIXTURE / "stored-point-mean.json").read_text()))
    assert _recipe(store, "stored").manifest.fingerprint == _engine(curve=stored).manifest.fingerprint
    (store / MODE2_DATA / "stored-point-mean.json").write_text(json.dumps({"contract": "something.else",
                                                                         "version": "1.0"}))
    with pytest.raises(InputError, match="not a frequency-curve record") as caught:
        _run(document, store_root, tmp_path / "work-unknown")
    assert caught.value.exit_code == 3


def test_the_nureg_table_factor_and_its_warnings(tmp_path: Path) -> None:
    from stochastics.frequency.arf_table import estimate_areal_reduction

    store_root, store = mode2_store(tmp_path)
    document = _whole(areal_reduction_source="nureg-cr7271-table", areal_reduction_factor=None,
                      drainage_area="40", hydrologic_unit_region="12")
    document["actions"][0]["outputs"][0]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/recipes/nureg"
    outcome, = _run(document, store_root, tmp_path / "work")
    factor, warnings = estimate_areal_reduction(40.0, 12, "USCustomary")
    assert outcome.summary["areal_reduction_warnings"] == list(warnings)
    assert _recipe(store, "nureg").manifest.fingerprint == _engine(areal_reduction=factor).manifest.fingerprint


def test_a_cc_event_is_the_engines_row(tmp_path: Path) -> None:
    from stochastics.contracts import PatternsArchive
    from stochastics.frequency.arf_table import ArealReductionFactor, ArealReductionSource
    from stochastics.random import CloudComputeEvent, CloudComputeSeeds

    store_root, store = mode2_store(tmp_path)
    outcome, = _run(payload_document("rainfall-frequency-seeds"), store_root, tmp_path / "work")
    recipe = _recipe(store, "mode2-run/events/5")
    prepared = PatternsArchive.read(MODE2_FIXTURE / "patterns.stochastics-patterns").prepared
    entry = json.loads((MODE2_FIXTURE / "seeds.json").read_text())[5]["seeds"]["stochastics-plugin"]
    engine = _engine("FullUncertainty", grid=prepared.grid, patterns=prepared.summary, units=prepared.units,
                     events_per_bin=2, master_seed=None, realizations=1,
                     areal_reduction=ArealReductionFactor.from_dict({"fixed_factor": 0.9}),
                     areal_reduction_uncertainty=ArealReductionSource.from_dict(
                         json.loads((MODE2_FIXTURE / "areal-reduction-uncertainty.json").read_text())),
                     cc_seeds=CloudComputeSeeds.from_seed_set(entry),
                     cc_event=CloudComputeEvent(1, 4, 1, 3, 7346509873450981237))
    assert recipe.manifest.fingerprint == engine.manifest.fingerprint
    assert outcome.summary["cc_event"]["realization_index"] == 1 and outcome.summary["cc_event"]["stratum"] == 0


def test_a_latin_hypercube_with_consumers_needs_the_run_seed(tmp_path: Path) -> None:
    store_root, _ = mode2_store(tmp_path)
    document = payload_document("rainfall-frequency-seeds")
    del document["actions"][0]["attributes"]["run_seed"]
    with pytest.raises(ConfigurationError, match="run_seed") as caught:
        _run(document, store_root, tmp_path / "work")
    assert caught.value.exit_code == 2


@pytest.mark.parametrize(("attributes", "match"), [
    ({"events_per_stratum": "3"}, "storm-transposition family"),
    ({"uncertainty_mode": "Predictive"}, "Predictive"),
    ({"realization_count": "2", "uncertainty_mode": "PointEstimate"}, "one realization"),
    ({"drainage_area": "40"}, "do not apply"),
    ({"magnitude_stratification": {"type": "SeverityBands"}}, "magnitude_stratification"),
    ({"event_number": "12"}, "outside the run"),
])
def test_precheck_refusals_exit_2(tmp_path: Path, attributes: dict, match: str) -> None:
    store_root, _ = mode2_store(tmp_path)
    document = payload_document("rainfall-frequency-seeds")
    action = document["actions"][0]["attributes"]
    action.update({k: v if isinstance(v, str) else json.dumps(v) for k, v in attributes.items()})
    with pytest.raises(ConfigurationError, match=match) as caught:
        _run(document, store_root, tmp_path / "work")
    assert caught.value.exit_code == 2


def test_grid_attributes_must_match_the_documents(tmp_path: Path) -> None:
    store_root, _ = mode2_store(tmp_path)
    with pytest.raises(ConfigurationError, match="window_steps 7"):
        _run(_whole(window_steps="7"), store_root, tmp_path / "work")
    with pytest.raises(ConfigurationError, match="unit_system"):
        _run(_whole(unit_system="Metric"), store_root, tmp_path / "work-units")


def test_no_event_manifest_and_no_storm_transposition_inputs(tmp_path: Path) -> None:
    store_root, _ = mode2_store(tmp_path)
    document = _whole()
    document["actions"][0]["outputs"].append({"name": "event_manifest", "paths": {
        "default": "{ATTR::scenario}/{ATTR::output_root}/manifests"}, "data_paths": {}, "store_name": "FFRD"})
    with pytest.raises(ConfigurationError, match="event-manifest"):
        _run(document, store_root, tmp_path / "work")


def test_an_unrepresentable_value_exits_6_and_a_broken_binding_exits_1(tmp_path: Path, monkeypatch) -> None:
    import stochastics.recipe.rainfall as rainfall
    from stochastics.contracts import ForcingUnitsDocument

    store_root, _ = mode2_store(tmp_path)

    def unrepresentable(**_: Any) -> Any:
        raise RuntimeError("quantile not representable")

    with monkeypatch.context() as patch:
        patch.setattr(rainfall, "generate_rainfall_frequency", unrepresentable)
        with pytest.raises(NumericalError, match="could not represent") as caught:
            _run(_whole(), store_root, tmp_path / "work")
        assert caught.value.exit_code == 6

    def broken(self, recipe) -> None:
        raise ValueError("binding")

    monkeypatch.setattr(ForcingUnitsDocument, "check_recipe", broken)
    with pytest.raises(PluginError, match="does not bind") as caught:
        _run(_whole(), store_root, tmp_path / "work-binding")
    assert caught.value.exit_code == 1


def test_the_payloads_rule_reaches_the_per_event_rows(tmp_path: Path) -> None:
    store_root, store = mode2_store(tmp_path)
    outcome, = _run(mode2_event_document(3, rule="importance_weighted"), store_root, tmp_path / "work")
    assert outcome.summary["cc_event"]["within_stratum_weights"] == "raw-times-mass-share"
    assert _recipe(store, "mode2-run/events/3").manifest.counts.events_per_realization == 1


@pytest.mark.parametrize(("error", "code"), [(NotImplementedError("scheme not supported"), 2),
                                             (RecursionError("deep"), 1)], ids=["not-implemented", "recursion"])
def test_runtime_errors_that_are_not_unrepresentable_values_keep_their_class(error: BaseException, code: int,
                                                                           monkeypatch) -> None:
    import stochastics.recipe.rainfall as rainfall

    from stochastics_plugin.actions import _mode2
    from stochastics_plugin.exit_codes import classify

    def raising(**_: Any) -> Any:
        raise error

    monkeypatch.setattr(rainfall, "generate_rainfall_frequency", raising)
    with pytest.raises(BaseException) as caught:
        _mode2._generate()
    assert int(classify(caught.value).code) == code


def test_the_events_per_realization_come_from_the_engine(tmp_path: Path, spy) -> None:
    calls = spy("stochastics.recipe.rainfall", "magnitude_events_per_realization")
    store_root, _ = mode2_store(tmp_path)
    outcome, = _run(payload_document("rainfall-frequency-seeds"), store_root, tmp_path / "work")
    assert calls and calls[0][0][1] == 2 and outcome.summary["cc_event"]["event_count"] == 4
