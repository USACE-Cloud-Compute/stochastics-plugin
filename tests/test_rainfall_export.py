"""Mode 2 gage exports preserve decided values, bindings and explicit dates."""

import hashlib
import json
from datetime import datetime, timedelta

import numpy as np
import pytest

from stochastics_plugin.errors import PluginError
from tests.conftest import MODE2_DATA, MODE2_OUTPUT, MODE2_STUDY_ROOT
from tests.test_mode2 import MAGNITUDE, _recipe, _run, _whole, mode2_store

pytestmark = pytest.mark.engine


def setup(tmp_path, sample_changes=None, **attributes):
    store_root, store = mode2_store(tmp_path)
    plan = {"design_id": "hms", "revision": 1, "ku_method": "MonteCarlo", "nv_method": "LatinHypercube"}
    _run(
        _whole(**{"sampling_plan": plan, **(sample_changes or {})}),
        store_root,
        tmp_path / "sample",
    )
    recipe = _recipe(store, "mode2-point-estimate")
    names = recipe.units["name"].tolist()
    gages = {unit: "Gage" + str(i) for i, unit in enumerate(recipe.units["unit_id"])}
    met = "Meteorology: Rain\n     Unit System: English\n     Precipitation Method: Specified Average\nEnd:\n\n"
    met += "\n".join(
        f"Subbasin: {name}\n     Gage: {gages[unit]}\nEnd:\n"
        for name, unit in zip(names, recipe.units["unit_id"], strict=True)
    )
    (store / MODE2_DATA / "Rain.met").write_text(met)
    (store / MODE2_DATA / "Run.control").write_text(
        "Control: Run\n     Start Date: 1 January 2000\n"
        "     Start Time: 01:00\n     End Date: 2 January 2000\n     End Time: 24:00\nEnd:\n"
    )
    document = _whole()
    action = document["actions"][0]
    action["type"] = action["name"] = "export-event"
    args = dict(
        export_formats=["hms-gage-dss"],
        event_index=0,
        first_event_number=0,
        rainfall_gages=gages,
        gage_modified_time="2000-01-01T00:00:00",
        gage_manager_name="Model",
        **attributes,
    )
    action["attributes"] = {k: v if isinstance(v, str) else json.dumps(v) for k, v in args.items()}
    action["inputs"] = [
        dict(name=name, store_name="FFRD", paths={"default": path.removeprefix(MODE2_STUDY_ROOT + "/")}, data_paths={})
        for name, path in [
            ("recipe", MODE2_OUTPUT + "/recipes/mode2-point-estimate"),
            ("rainfall_patterns", MODE2_DATA + "/patterns.stochastics-patterns"),
            ("meteorologic_model", MODE2_DATA + "/Rain.met"),
            ("control_specification", MODE2_DATA + "/Run.control"),
        ]
    ]
    action["outputs"] = [
        dict(
            name="event_products",
            store_name="FFRD",
            paths={"default": (MODE2_OUTPUT + "/rainfall").removeprefix(MODE2_STUDY_ROOT + "/")},
            data_paths={},
        )
    ]
    return store_root, store, recipe, document


def test_rainfall_export_preserves_values_and_explicit_forced_dates(tmp_path):
    from hecdss import HecDss
    from stochastics.apply.materialized import rainfall_event
    from stochastics.contracts.patterns import PatternsArchive

    root, store, recipe, document = setup(tmp_path, hms_forced_start="2000-01-01T00:00:00")
    (outcome,) = _run(document, root, tmp_path / "export")
    target = store / MODE2_OUTPUT / "rainfall" / "hms-gage-dss"
    expected = rainfall_event(
        recipe, 0, PatternsArchive.read(store / MODE2_DATA / "patterns.stochastics-patterns").prepared
    )
    with HecDss(str(target / "event-event-0.dss")) as dss:
        for i, path in enumerate(outcome.summary["pathnames"]):
            row = dss.get(path)
            np.testing.assert_array_equal(row.get_values(), expected.values[i])
            assert row.get_dates()[0] == datetime(2000, 1, 1) + timedelta(hours=recipe.manifest.grid.time_step_hours)
    assert (target / "Rain.met").read_bytes() == (store / MODE2_DATA / "Rain.met").read_bytes()
    control = (target / "Run.control").read_text()
    assert "Start Time: 00:00" in control
    assert "Filename: data\\event-event-0.dss" in (target / "event.gage").read_text()
    assert outcome.summary["sampling_plan_identity"] == recipe.manifest.inputs["sampling_plan"]["identity"]
    hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in target.iterdir()}
    (second,) = _run(document, root, tmp_path / "retry")
    assert second.status == "skipped" and second.run_key == outcome.run_key
    assert hashes == {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in target.iterdir()}


@pytest.mark.parametrize(
    "change",
    ["missing-map", "wrong-met", "depth-override", "aware-date", "wrong-pattern", "missing-pattern", "stale-pattern"],
)
def test_rainfall_export_refuses_inconsistent_inputs(tmp_path, change):
    root, store, recipe, document = setup(tmp_path)
    action = document["actions"][0]
    if change == "missing-map":
        action["attributes"]["rainfall_gages"] = "{}"
    elif change == "wrong-met":
        path = store / MODE2_DATA / "Rain.met"
        path.write_text(path.read_text().replace("Gage0", "Missing"))
    elif change == "depth-override":
        path = store / MODE2_DATA / "Rain.met"
        path.write_text(path.read_text().replace(
            "Precipitation Method: Specified Average",
            "Precipitation Method: Specified Average\n     Allow Depth Override: Yes",
        ))
    elif change == "aware-date":
        action["attributes"]["hms_forced_start"] = "2000-01-01T00:00:00+00:00"
    elif change == "missing-pattern":
        (store / MODE2_DATA / "patterns.stochastics-patterns").unlink()
    elif change == "stale-pattern":
        from stochastics.contracts.patterns import PatternsArchive
        from stochastics.patterns import PreparedStormPatterns

        wrong = PreparedStormPatterns(
            recipe.manifest.grid,
            recipe.units,
            np.ones((1, recipe.units.rows, recipe.manifest.grid.window_steps)),
            pattern_keys=["other"],
            weights=[1.0],
            eligible_months=[[True] * 12],
        )
        PatternsArchive(wrong, {"name": "other"}).write(store / MODE2_DATA / "patterns.stochastics-patterns")
    else:
        (store / MODE2_DATA / "patterns.stochastics-patterns").write_bytes(b"broken")
    with pytest.raises(PluginError):
        _run(document, root, tmp_path / "export")


def test_sampled_nonrouted_row_exports_notice_and_keeps_sample_identity(tmp_path):
    root, store, recipe, document = setup(
        tmp_path, sample_changes={"magnitude_stratification": {**MAGNITUDE, "skip_event_aep": 0.01}}
    )
    assert recipe.events()["status"][0] != 0
    (outcome,) = _run(document, root, tmp_path / "export")
    assert outcome.summary["not_routed"]["status"] == int(recipe.events()["status"][0])
    assert outcome.summary["sampling_plan_identity"] == recipe.manifest.inputs["sampling_plan"]["identity"]
    assert not list((store / MODE2_OUTPUT / "rainfall").rglob("*.dss"))


def test_interrupted_rainfall_publication_resumes_without_resampling(tmp_path, monkeypatch):
    from stochastics_plugin.actions import _rainfall_export
    from stochastics_plugin.errors import TransientDependencyError
    from stochastics_plugin.storage import LocalDirectoryStore

    root, store, recipe, document = setup(tmp_path)
    original = LocalDirectoryStore.promote
    calls = []

    def interrupted(self, source, target):
        calls.append(target)
        if len(calls) == 2:
            raise TransientDependencyError("interrupted sampled publication")
        return original(self, source, target)

    monkeypatch.setattr(LocalDirectoryStore, "promote", interrupted)
    with pytest.raises(TransientDependencyError):
        _run(document, root, tmp_path / "export")
    monkeypatch.setattr(LocalDirectoryStore, "promote", original)

    def no_recomputation(*args):
        raise AssertionError("retry must use the already materialized sample")

    monkeypatch.setattr(_rainfall_export, "run", no_recomputation)
    (resumed,) = _run(document, root, tmp_path / "export")
    assert resumed.status == "republished"
    delivery = json.loads((store / MODE2_OUTPUT / "rainfall" / "hms-gage-dss" / "delivery.json").read_text())
    assert delivery["sampling_plan_identity"] == recipe.manifest.inputs["sampling_plan"]["identity"]


def test_the_written_specified_hyetograph_met_is_one_the_gage_route_accepts(tmp_path):
    # Mode 2 through hms-runner: the met model is written from the recipe's sub-basins and their gages, not supplied.
    from stochastics_plugin.actions._rainfall_export import specified_hyetograph_met

    root, store, recipe, document = setup(tmp_path)
    gages = json.loads(document["actions"][0]["attributes"]["rainfall_gages"])
    text = specified_hyetograph_met(recipe, gages, name="Rain", modified=datetime(2000, 1, 1),
                                    basin_models=["Basin"])
    assert "Precipitation Method: Specified Average" in text and "Allow Depth Override: No" in text
    assert "Use Basin Model: Basin" in text
    assert text == specified_hyetograph_met(recipe, gages, name="Rain", modified=datetime(2000, 1, 1),
                                            basin_models=["Basin"])  # deterministic
    (store / MODE2_DATA / "Rain.met").write_bytes(text.encode("utf-8"))
    (outcome,) = _run(document, root, tmp_path / "export")
    target = store / MODE2_OUTPUT / "rainfall" / "hms-gage-dss"
    assert (target / "Rain.met").read_bytes() == text.encode("utf-8")
    assert outcome.summary["qualification"] == "provisional-hms-contract"


def test_the_specified_hyetograph_met_needs_every_unit_mapped(tmp_path):
    from stochastics_plugin.actions._rainfall_export import specified_hyetograph_met
    from stochastics_plugin.errors import InputError

    _, _, recipe, document = setup(tmp_path)
    gages = json.loads(document["actions"][0]["attributes"]["rainfall_gages"])
    gages.pop(next(iter(gages)))
    with pytest.raises(InputError, match="rainfall_gages") as caught:
        specified_hyetograph_met(recipe, gages, name="Rain", modified=datetime(2000, 1, 1))
    assert caught.value.exit_code == 3


def test_a_single_quantile_recipe_is_refused_by_the_gage_route_until_stochastics_materializes_it(tmp_path):
    changes = {"recipe_design_family": "rainfall-single-quantile", "single_quantile_aep": 0.01,
               "magnitude_stratification": None, "events_per_magnitude_bin": 100, "sampling_plan": None}
    root, _, recipe, document = setup(tmp_path, sample_changes=changes)
    assert recipe.manifest.design == "rainfall-single-quantile"
    with pytest.raises(PluginError, match="materializes rainfall-frequency events only") as raised:
        _run(document, root, tmp_path / "export")
    assert raised.value.exit_code == 2
