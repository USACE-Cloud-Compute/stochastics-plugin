"""HMS exports no live run confirmed are provisional, and Mode 2 is not routed through hms-runner.

A live hms-runner run confirmed the storms-table route for storm-transposition events under the hms-runner naming
(``tests/test_export_hms_runner.py``). Every other HMS export records the qualification ``provisional-hms-contract``
in its run report (and in the ``delivery.json`` sidecar of ``hms-gage-dss``): the storm-cloud naming, the bias grid,
the gage files. A rainfall-frequency (Mode 2) recipe is refused on the hms-runner route: the storms-table formats of
``export-event`` and the hms-runner peak tables of ``assemble-frequency``. Producing the recipe and exporting
``hms-gage-dss`` still work.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from stochastics_plugin.actions.export_event import HMS_FORMATS, QUALIFICATION
from stochastics_plugin.errors import ConfigurationError
from tests.conftest import MODE2_DATA, MODE2_OUTPUT, MODE2_STUDY_ROOT
from tests.test_export_formats import (
    _export_document,
    _set_output,
    chain,  # noqa: F401  (the module-scoped HEC chain fixture)
)
from tests.test_export_formats import _run as _run_hec
from tests.test_flow_export import _recipe as _flow_recipe
from tests.test_flow_export import (
    _routed_row,
    _volume,
    flows,  # noqa: F401  (the flows store fixture)
)
from tests.test_mode2 import _recipe, _run, _whole, mode2_store
from tests.test_rainfall_export import setup as rainfall_setup

pytestmark = pytest.mark.engine


def _input(name: str, key: str) -> dict[str, Any]:
    return {"name": name, "store_name": "FFRD", "paths": {"default": key.removeprefix(MODE2_STUDY_ROOT + "/")},
            "data_paths": {}}


def test_hms_exports_marked_provisional(chain, tmp_path) -> None:  # noqa: F811
    assert QUALIFICATION == "provisional-hms-contract"
    assert set(HMS_FORMATS) == {"storms-csv", "hms-grid", "hms-met", "hms-bias-grid", "dss-precipitation",
                                "hms-gage-dss", "hms-specified-hyetograph"}
    exported = chain["outcomes"][1]
    assert exported.action == "export-event"
    assert exported.summary["qualification"] == QUALIFICATION

    # A run with no HMS format carries no HMS qualification.
    document = _export_document(export_formats='["netcdf"]')
    _set_output(document, "no-hms")
    (outcome,) = _run_hec(document, chain["store_root"], tmp_path / "no-hms")
    assert "qualification" not in outcome.summary

    # The Mode 2 gage route records it in its run report and its delivery.json sidecar.
    root, store, _, gage_document = rainfall_setup(tmp_path / "gage")
    (delivered,) = _run(gage_document, root, tmp_path / "gage" / "export")
    assert delivered.summary["qualification"] == QUALIFICATION
    delivery = json.loads((store / MODE2_OUTPUT / "rainfall" / "hms-gage-dss" / "delivery.json").read_text())
    assert delivery["qualification"] == QUALIFICATION


# Staged stand-ins for the inputs each format's schema requires: the request is refused before any of them is read.
_STAND_IN_FILE = MODE2_DATA + "/frequency-curve.json"
_STAND_IN_DIRECTORY = MODE2_DATA + "/pattern-summary"


@pytest.mark.parametrize("formats, extra, inputs", [
    (["storms-csv"], {"basin_path_template": "basins/{storm_date:%Y-%m-%d}", "storm_center_unit": "metre"}, []),
    (["hms-grid"], {"grid_manager_name": "Model", "dss_area_name": "AREA",
                    "grid_modified_time": "2000-01-01T00:00:00", "storm_center_unit": "metre"}, []),
    (["hms-met"], {"storm_center_unit": "metre"}, []),
    (["hms-bias-grid"], {"hms_applies_bias_grid": "true"},
     [_input("normalization_record", _STAND_IN_FILE), _input("normal_grid", _STAND_IN_FILE)]),
    (["dss-precipitation"], {"dss_area_name": "AREA"},
     [_input("aorc_cache", _STAND_IN_DIRECTORY),
      {"name": "domain", "store_name": "FFRD", "data_paths": {},
       "paths": {"geometry": _STAND_IN_DIRECTORY.removeprefix(MODE2_STUDY_ROOT + "/"),
                 "sampling_map": _STAND_IN_DIRECTORY.removeprefix(MODE2_STUDY_ROOT + "/")}}]),
])
def test_mode2_hms_routing_refused(tmp_path, formats: list[str], extra: dict[str, Any],
                                   inputs: list[dict[str, Any]]) -> None:
    root, store, _, document = rainfall_setup(tmp_path)
    action = document["actions"][0]
    attributes = {k: v for k, v in action["attributes"].items()
                  if k not in ("rainfall_gages", "gage_modified_time", "gage_manager_name")}
    attributes.update({"export_formats": json.dumps(formats), **extra})
    action["attributes"] = attributes
    action["inputs"] = [i for i in action["inputs"] if i["name"] != "rainfall_patterns"]
    action["inputs"].extend([_input("catalog", _STAND_IN_FILE), *inputs])
    with pytest.raises(ConfigurationError, match="hms-runner's storms-table route") as caught:
        _run(document, root, tmp_path / "export")
    assert "rainfall-frequency" in str(caught.value) and "hms-gage-dss" in str(caught.value)
    assert not (store / MODE2_OUTPUT / "rainfall").exists()


def test_mode2_hms_runner_peak_tables_refused(tmp_path) -> None:
    store_root, store = mode2_store(tmp_path)
    _run(_whole(), store_root, tmp_path / "sample")
    peaks = store / MODE2_DATA / "72h_peaks.csv"
    peaks.write_text("eventNumber,/A/B/FLOW/01JAN2000/1HOUR/RUN:X/\n1,1.0,\n", encoding="utf-8")
    document = _whole()
    action = document["actions"][0]
    action["type"] = action["name"] = "assemble-frequency"
    action["attributes"] = {"peak_duration_steps": "72"}
    action["inputs"] = [_input("recipe", MODE2_OUTPUT + "/recipes/mode2-point-estimate"),
                        _input("peaks", MODE2_DATA + "/72h_peaks.csv")]
    action["outputs"] = [{"name": "frequency_curves", "store_name": "FFRD", "data_paths": {},
                          "paths": {"default": (MODE2_OUTPUT + "/curves").removeprefix(MODE2_STUDY_ROOT + "/")}}]
    with pytest.raises(ConfigurationError, match="hms-runner's storms-table peak tables"):
        _run(document, store_root, tmp_path / "assemble")


def test_gage_file_exports_marked_provisional(flows, tmp_path) -> None:  # noqa: F811
    row, _ = _routed_row(_flow_recipe(flows["store"], "volume"))
    (outcome,) = _run(_volume(event_index=row), flows["store_root"], tmp_path / "volume")
    assert any(name.endswith(".gage") for name in outcome.summary["files"])
    assert outcome.summary["qualification"] == QUALIFICATION


def test_mode2_recipe_still_produced(tmp_path) -> None:
    store_root, store = mode2_store(tmp_path)
    (outcome,) = _run(_whole(), store_root, tmp_path / "sample")
    assert outcome.status == "computed"
    recipe = _recipe(store, "mode2-point-estimate")
    assert recipe.manifest.design == "rainfall-frequency"
    # The gage export of that recipe still runs.
    root, gage_store, _, document = rainfall_setup(tmp_path / "gage")
    (delivered,) = _run(document, root, tmp_path / "gage" / "export")
    assert delivered.status == "computed"
    assert (gage_store / MODE2_OUTPUT / "rainfall" / "hms-gage-dss" / "delivery.json").is_file()


def test_a_single_quantile_recipe_is_refused_on_the_storms_table_route(tmp_path) -> None:
    changes = {"recipe_design_family": "rainfall-single-quantile", "single_quantile_aep": 0.01,
               "magnitude_stratification": None, "events_per_magnitude_bin": 100, "sampling_plan": None}
    root, _, recipe, document = rainfall_setup(tmp_path, sample_changes=changes)
    assert recipe.manifest.design == "rainfall-single-quantile"
    action = document["actions"][0]
    attributes = {k: v for k, v in action["attributes"].items()
                  if k not in ("rainfall_gages", "gage_modified_time", "gage_manager_name")}
    attributes.update({"export_formats": json.dumps(["storms-csv"]), "storm_center_unit": "metre",
                       "basin_path_template": "basins/{storm_date:%Y-%m-%d}"})
    action["attributes"] = attributes
    action["inputs"] = [i for i in action["inputs"] if i["name"] != "rainfall_patterns"]
    action["inputs"].append(_input("catalog", _STAND_IN_FILE))
    with pytest.raises(ConfigurationError, match="hms-runner's storms-table route") as caught:
        _run(document, root, tmp_path / "export")
    assert "rainfall-single-quantile" in str(caught.value) and "model's own forcing" in str(caught.value)
    assert "hms-gage-dss" not in str(caught.value)  # the gage formats refuse it too
