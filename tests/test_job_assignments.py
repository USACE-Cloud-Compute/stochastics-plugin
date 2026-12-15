"""The planner publishes seeds.json; real event jobs consume its stored assignments."""
import json
from copy import deepcopy

import numpy as np
import pytest

from stochastics_plugin.errors import PluginError
from tests.conftest import MODE2_OUTPUT, MODE2_STUDY_ROOT
from tests.test_mode2 import _run, _whole
from tests.test_rainfall_export import setup

pytestmark = pytest.mark.engine


def source(name, paths):
    return dict(name=name, store_name="FFRD", data_paths={}, paths=paths)


def prepare(tmp_path, first=2):
    root, store, _, export = setup(tmp_path)
    base = (MODE2_OUTPUT + "/assigned").removeprefix(MODE2_STUDY_ROOT + "/")
    sample = _whole(first_event_number=first, events_per_slice=2,
                    sampling_plan={"design_id": "assigned", "revision": 1,
                                   "ku_method": "MonteCarlo", "nv_method": "LatinHypercube"})
    sample["actions"][0]["outputs"] = [source("recipe", {"default": base + "/recipe"}),
        source("recipe_slices", {"default": base + "/slices"}),
        source("seeds_json", {"default": base + "/seeds.json"})]
    outcome, = _run(sample, root, tmp_path / "assign")
    action = export["actions"][0]
    action["attributes"].pop("first_event_number", None)  # a planned job's numbering is its slice index's
    action["inputs"] = [i for i in action["inputs"] if i["name"] != "recipe"] + [
        source("recipe_slices", {"recipe": base + "/recipe", "slices": base + "/slices"}),
        source("seeds_json", {"default": base + "/seeds.json"})]
    return root, store, export, outcome


def test_seeds_json_drives_jobs_reordered_and_retried_as_whole_recipe(tmp_path):
    from hecdss import HecDss
    from stochastics.recipe.parquet import read_recipe
    from stochastics.sampling.jobs import JobAssignments

    root, store, export, planner = prepare(tmp_path)
    path = store / MODE2_OUTPUT / "assigned"
    assignments = JobAssignments.read(path / "seeds.json")
    recipe = read_recipe(path / "recipe")
    assert planner.summary["job_assignments_identity"] == assignments.identity
    seen = {}
    for row in [5, 0, 3, 0]:
        job = deepcopy(export)
        action = job["actions"][0]
        action["attributes"]["event_index"] = str(row + 2)
        action["outputs"][0]["paths"]["default"] += f"/job-{row}"
        actual, = _run(job, root, tmp_path / f"job-{row}")
        if row in seen:
            assert actual.status == "skipped" and actual.run_key == seen[row]
            continue
        seen[row] = actual.run_key
        whole = deepcopy(job)
        action = whole["actions"][0]
        action["inputs"] = [i for i in action["inputs"] if i["name"] not in ("recipe_slices", "seeds_json")]
        base = (MODE2_OUTPUT + "/assigned/recipe").removeprefix(MODE2_STUDY_ROOT + "/")
        action["inputs"].append(source("recipe", {"default": base}))
        action["attributes"]["first_event_number"] = "2"
        action["outputs"][0]["paths"]["default"] += "-whole"
        expected, = _run(whole, root, tmp_path / f"whole-{row}")
        assert actual.summary["recipe_fingerprint"] == expected.summary["recipe_fingerprint"] == recipe.fingerprint
        assert actual.summary["job_assignment"]["sample_id"] == \
            assignments.to_document()["assignments"][row]["sample_id"]
        for filename in actual.summary["files"]:
            if filename.endswith('.dss'):
                a = store / MODE2_OUTPUT / "rainfall" / f"job-{row}" / filename
                b = store / MODE2_OUTPUT / "rainfall" / f"job-{row}-whole" / filename
                with HecDss(str(a)) as left, HecDss(str(b)) as right:
                    for pathname in actual.summary["pathnames"]:
                        np.testing.assert_array_equal(left.get(pathname).get_values(), right.get(pathname).get_values())


@pytest.mark.parametrize("change", ["legacy", "wrong-first", "outside", "whole-input", "missing"])
def test_assignment_refusals_prevent_legacy_or_misaligned_job_execution(tmp_path, change):
    root, store, export, _ = prepare(tmp_path)
    action = export["actions"][0]
    action["attributes"]["event_index"] = "2"
    if change == "missing":
        next(i for i in action["inputs"] if i["name"] == "seeds_json")["paths"]["default"] += ".missing"
    elif change == "legacy":
        # Publish via a distinct file source so the stored original and its checksum remain intact.
        path = store / MODE2_OUTPUT / "legacy-seeds.json"
        path.write_text(json.dumps({"event_seed": 123, "realization_seed": 456}))
        next(i for i in action["inputs"] if i["name"] == "seeds_json")["paths"]["default"] = str(
            path.relative_to(store / MODE2_STUDY_ROOT)).replace("\\", "/")
    elif change == "wrong-first":
        action["attributes"]["first_event_number"] = "1"
    elif change == "outside":
        action["attributes"]["event_index"] = "8"
    else:
        action["inputs"] = [i for i in action["inputs"] if i["name"] != "recipe_slices"]
        base = (MODE2_OUTPUT + "/assigned/recipe").removeprefix(MODE2_STUDY_ROOT + "/")
        action["inputs"].append(source("recipe", {"default": base}))
    with pytest.raises(PluginError):
        _run(export, root, tmp_path / "refused")
