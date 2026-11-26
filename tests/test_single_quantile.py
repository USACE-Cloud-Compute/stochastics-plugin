"""The rainfall single-quantile family of ``sample-events``: R events at one AEP, the direct generator's recipe.

The fixture is the Mode 2 one (``tests/fixtures/mode2``): its depth curve, pattern summary and forcing units.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin.errors import ConfigurationError
from tests.test_mode2 import MONTHS, _recipe, _run, _whole, mode2_store

pytestmark = pytest.mark.engine

FAMILY = "rainfall-single-quantile"


def _document(**changes: Any) -> dict[str, Any]:
    """The Mode 2 sample payload as a PointEstimate single-quantile run of 100 events at AEP 0.01."""
    base = {"recipe_design_family": FAMILY, "single_quantile_aep": 0.01, "magnitude_stratification": None,
            "events_per_magnitude_bin": 100}
    return _whole(**{**base, **changes})


def _engine(mode: str = "PointEstimate", realizations: int = 100, **changes: Any) -> Any:
    """The direct generator call on the fixture's records."""
    from stochastics.contracts import ForcingUnitsDocument, PatternSummaryDocument
    from stochastics.frequency.arf_table import ArealReductionFactor
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.recipe.single_quantile import generate_rainfall_single_quantile

    from tests.conftest import MODE2_FIXTURE

    units = ForcingUnitsDocument.read(MODE2_FIXTURE / "forcing-units")
    summary = PatternSummaryDocument.read(MODE2_FIXTURE / "pattern-summary", units=units)
    arguments = {"curve": FrequencyCurve.from_json(MODE2_FIXTURE / "frequency-curve.json"), "aep": 0.01,
                 "realizations": realizations, "patterns": summary.summary, "grid": summary.grid,
                 "units": units.units, "master_seed": 20261022, "mode": mode,
                 "seasonality": [float(m) for m in MONTHS],
                 "areal_reduction": ArealReductionFactor.from_dict({"fixed_factor": 0.9})}
    arguments.update(changes)
    return generate_rainfall_single_quantile(**arguments)


def test_the_single_quantile_run_is_the_engines_recipe(tmp_path: Path) -> None:
    store_root, store = mode2_store(tmp_path)
    outcome, = _run(_document(), store_root, tmp_path / "work")
    recipe = _recipe(store, "mode2-point-estimate")
    assert recipe.manifest.design == FAMILY and recipe.events().rows == 100
    assert recipe.manifest.fingerprint == _engine().manifest.fingerprint
    assert outcome.summary["frequency_curve_contract"] == "stochastics.frequency.curve"


def test_fewer_events_than_rrft_samples_warn_and_generate(tmp_path: Path, caplog) -> None:
    store_root, store = mode2_store(tmp_path)
    with caplog.at_level(logging.WARNING):
        _run(_document(events_per_magnitude_bin=20), store_root, tmp_path / "work")
    assert _recipe(store, "mode2-point-estimate").events().rows == 20
    assert any("RRFT" in record.getMessage() for record in caplog.records)


@pytest.mark.parametrize(("changes", "match"), [
    ({"single_quantile_aep": None}, "single_quantile_aep"),
    ({"magnitude_stratification": {"type": "MagnitudeStratification", "min_aep": 0.002, "max_aep": 0.5,
                                   "number_of_bins": 2, "scale": "normal", "rule": "midpoint",
                                   "skip_event_aep": None}}, "magnitude_stratification"),
    ({"events_per_magnitude_bin": None}, "events_per_magnitude_bin"),
    ({"uncertainty_mode": "FullUncertainty", "realization_count": 100}, "events_per_magnitude_bin"),
    ({"uncertainty_mode": "Predictive"}, "Predictive"),
    ({"uncertainty_mode": "FullUncertainty", "realization_count": 100, "events_per_magnitude_bin": None},
     "served parameter ensemble"),  # the fixture's curve is certain: the generator refuses (exit 2)
])
def test_the_single_quantile_family_refuses_what_it_does_not_take(tmp_path: Path, changes, match) -> None:
    store_root, _ = mode2_store(tmp_path)
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(_document(**changes), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_single_quantile_aep_belongs_to_its_family(tmp_path: Path) -> None:
    store_root, _ = mode2_store(tmp_path)
    with pytest.raises(ConfigurationError, match="single_quantile_aep") as raised:
        _run(_whole(single_quantile_aep=0.01), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_a_curve_that_is_no_frequency_curve_record_is_refused(tmp_path: Path) -> None:
    store_root, _ = mode2_store(tmp_path)
    document = _document()
    action = document["actions"][0]
    action["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/data/mode2/stored-point-mean.json"
    with pytest.raises(ConfigurationError, match="stochastics.frequency.curve") as raised:
        _run(document, store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_a_single_quantile_recipe_has_no_event_manifest(tmp_path: Path) -> None:
    store_root, _ = mode2_store(tmp_path)
    document = _document()
    document["actions"][0]["outputs"].append({"name": "event_manifest", "paths": {
        "default": "{ATTR::scenario}/{ATTR::output_root}/manifests"}, "data_paths": {}, "store_name": "FFRD"})
    with pytest.raises(ConfigurationError, match="event-manifest"):
        _run(document, store_root, tmp_path / "work")


def test_an_unrepresentable_value_exits_6_and_other_warnings_pass_through(tmp_path: Path, monkeypatch) -> None:
    import warnings

    import stochastics.recipe.single_quantile as single_quantile

    from stochastics_plugin.errors import NumericalError

    store_root, _ = mode2_store(tmp_path)

    def unrepresentable(**_: Any) -> Any:
        warnings.warn("a note the plugin does not own", UserWarning, stacklevel=1)
        raise RuntimeError("scale not representable")

    monkeypatch.setattr(single_quantile, "generate_rainfall_single_quantile", unrepresentable)
    with pytest.warns(UserWarning, match="does not own"), pytest.raises(NumericalError) as raised:
        _run(_document(), store_root, tmp_path / "work")
    assert raised.value.exit_code == 6
