"""A file-backed sampling plan controls whole-run generation and deterministic replay."""
import json

import pytest

from stochastics_plugin.errors import ConfigurationError
from tests.conftest import MODE2_DATA
from tests.test_mode2 import _recipe, _run, _whole, mode2_store

pytestmark = pytest.mark.engine

SETTINGS = {"design_id": "file-run", "revision": 1, "ku_method": "MonteCarlo", "nv_method": "LatinHypercube"}


def test_generate_publish_and_replay_fixed_plan_through_store(tmp_path):
    from stochastics.sampling.plan import SamplingPlan
    store_root, store = mode2_store(tmp_path)
    document = _whole(sampling_plan=SETTINGS)
    action = document["actions"][0]
    action["outputs"].append({"name": "sampling_plan", "paths": {"default": "{ATTR::scenario}/data/mode2/plan.json"},
                              "data_paths": {}, "store_name": "FFRD"})
    first, = _run(document, store_root, tmp_path / "first")
    recipe = _recipe(store, "mode2-point-estimate")
    plan = SamplingPlan.read(store / MODE2_DATA / "plan.json")
    assert first.summary["sampling_plan_identity"] == plan.identity
    assert recipe.manifest.inputs["sampling_plan"]["identity"] == plan.identity
    replay = _whole()
    replay_action = replay["actions"][0]
    replay_action["inputs"].append({"name": "sampling_plan", "paths": {"default": "{ATTR::scenario}/data/mode2/plan.json"},
                                    "data_paths": {}, "store_name": "FFRD"})
    replay_action["outputs"][0]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/recipes/replayed-plan"
    _run(replay, store_root, tmp_path / "replay")
    assert _recipe(store, "replayed-plan").fingerprint == recipe.fingerprint
    replay_action["attributes"]["sampling_plan"] = json.dumps(SETTINGS)
    with pytest.raises(ConfigurationError, match="sampling_plan"):
        _run(replay, store_root, tmp_path / "ambiguous")
