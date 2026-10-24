"""Every storm-transposition generator and design through ``sample-events``, against the engine's own calls.

Each recipe the plugin writes is compared with the Stochastics generator called directly on the same binding (the
committed six-storm fixture), grid, seeds and configuration: the plugin only reads the attributes and routes them.
The fixed-quota designs run in PointEstimate and FullUncertainty; the event-sampler generators (the IID event
sampler, its direct annual maxima and the parent strata under every weight scope) run on derived streams from the
master seed and, one storm occurrence per CC event, from ``seeds.json``. The refusals of the generators' input
contract (``docs/design/storm-transposition-input-contract.md``) exit 2 before any input is fetched.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, UnsupportedRequestError
from tests.conftest import FIXTURE, OUTPUT, payload_document, seed_store, write_payload

pytestmark = pytest.mark.engine

PARENT = {"type": "RainfallParentDefinition", "version": 1, "interpretation": "pot_gpd",
          "critical_duration_hours": 1.0, "depth_units": "mm", "reference_arrival_rate": 7.25,
          "distribution": {"family": "GeneralizedPareto", "parameters": [1.0, 5.0, -0.1]}}
"""A POT GPD basin-average parent at the fixture's one-hour step and its arrival rate (7.25 storms a year)."""

MAGNITUDE = {"type": "MagnitudeStratification", "min_aep": 1e-08, "max_aep": 0.99, "number_of_bins": 3,
             "scale": "normal", "rule": "uniform_in_probability", "skip_event_aep": None}
"""Three parent strata."""

DESIGNS: dict[str, dict[str, Any]] = {
    "uniform-1": {"type": "UniformTranspositionDesign", "strata_count": 1},
    "uniform-3": {"type": "UniformTranspositionDesign", "strata_count": 3},
    "enumerated-3": {"type": "EnumeratedDepthDesign", "strata_count": 3, "shallow_tail_mass": 0.5,
                     "deep_tail_mass": 1e-3},
    "parametric-bands": {"type": "ParametricTranspositionDesign", "parent": PARENT, "depth_units": "mm",
                         "band_ends": [0.5, 1.0]},
    "parametric-strata": {"type": "ParametricTranspositionDesign", "parent": PARENT, "depth_units": "mm",
                          "band_ends": [1.0], "magnitude": MAGNITUDE, "pattern_depth_exponent": 1.0},
}
"""Every fixed-quota design: plain SST, depth-rank strata, enumerated pair strata, and the parametric design with
band strata and with parent strata under a conditional pattern tilt."""

SAMPLER = {"depth_units": "mm", "band_ends": [0.5, 1.0]}
"""The plain IID event sampler (whole-block depths, no parent)."""

PARAMETRIC_SAMPLER = {"depth_units": "mm", "band_ends": [0.5, 1.0], "parent": PARENT}
"""The parametric IID event sampler (peak depths at the parent's duration)."""

GRID = (1.0, 5, 1.0)


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _payload(attributes: dict[str, Any], *, per_event: bool = False, name: str = "run") -> dict[str, Any]:
    """The six-storm sample-events payload with its design attributes replaced and the recipe at ``name``."""
    document = payload_document("sample-events-seeds")
    action = document["actions"][0]
    base = {key: action["attributes"][key] for key in ("time_step_hours", "window_steps", "critical_duration_hours",
                                                       "unit_system", "polygon_coordinate_reference_system")}
    if per_event:
        base.update({"seed_source": "seeds-json", "first_event_number": "0"})
    else:
        base["master_seed"] = "4242"
    action["attributes"] = {**base, **{key: value if isinstance(value, str) else json.dumps(value)
                                       for key, value in attributes.items()}}
    action["outputs"] = [{"name": "recipe", "paths": {"default": f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/"
                                                                 f"{name}"}, "data_paths": {}, "store_name": "FFRD"}]
    document["outputs"] = []
    return document


def _binding(sub_basins: bool = False) -> tuple[Any, Any]:
    """The fixture's catalog and prepared kernels, as the plugin binds them."""
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.geometry.spatial import rasterize, valid_placements
    from stochastics.transposition.kernels import ResponseKernels

    catalog, _, valid = load_blob(FIXTURE / "synthetic-six-storm.pyhcatlg")
    watershed = rasterize(read_geojson_polygon(FIXTURE / "watershed.geojson", "TEST", "TEST"), catalog.grid)
    domain = rasterize(read_geojson_polygon(FIXTURE / "transposition-domain.geojson", "TEST", "TEST"),
                       catalog.grid).restrict(valid)
    region = valid_placements(watershed, domain)
    kernels = ResponseKernels(catalog, watershed, region, [watershed] if sub_basins else None).prepare()
    return catalog, kernels


def _grid() -> Any:
    from stochastics.recipe import GridDeclaration

    return GridDeclaration(*GRID, unit_system="Metric")


def _recipe(store: Path, name: str = "run") -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(store / OUTPUT / "recipes" / name)


def _same(ours: Any, theirs: Any) -> None:
    """The plugin's recipe is the engine's: one fingerprint, the same decisions and weights."""
    assert ours.manifest.fingerprint == theirs.manifest.fingerprint
    assert ours.manifest.design == theirs.manifest.design
    assert ours.manifest.weight_scope == theirs.manifest.weight_scope
    mine, engine = ours.events(), theirs.events()
    for column in ("storm_index", "placement_index", "weight", "status"):
        if column in engine.columns:
            assert list(mine.columns[column]) == list(engine.columns[column]), column


@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_store(store_root)


# -- fixed-quota designs -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", ["PointEstimate", "FullUncertainty"])
@pytest.mark.parametrize("name", list(DESIGNS))
def test_every_fixed_quota_design_writes_the_engines_recipe(store, tmp_path: Path, name: str, mode: str) -> None:
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import TranspositionSamplingDesign

    # Arrange
    store_root, seeded = store
    realizations = 1 if mode == "PointEstimate" else 2
    attributes = {"transposition_design": DESIGNS[name], "events_per_stratum": "4", "uncertainty_mode": mode,
                  "realization_count": str(realizations)}

    # Act
    outcome, = _run(_payload(attributes), store_root, tmp_path / "work")

    # Assert
    catalog, kernels = _binding(sub_basins=name.startswith("parametric"))
    engine = generate_sst_fixed_quota(TranspositionSamplingDesign.from_dict(DESIGNS[name]), catalog, kernels,
                                      grid=_grid(), events_per_stratum=4, mode=mode, realizations=realizations,
                                      master_seed=4242)
    ours = _recipe(seeded)
    _same(ours, engine)
    assert outcome.summary["recipe_design"] == engine.manifest.design
    assert ours.manifest.counts.realizations == realizations


def test_parametric_design_restores_the_prepare_cache_bound_with_its_sub_basin(store, tmp_path: Path) -> None:
    # Arrange: prepare with the parametric design, then sample from its cache.
    store_root, seeded = store
    prepare = payload_document("prepare")
    prepare["actions"][0]["attributes"]["transposition_design"] = json.dumps(DESIGNS["parametric-strata"])
    _run(prepare, store_root, tmp_path / "work-prepare")
    document = _payload({"transposition_design": DESIGNS["parametric-strata"], "events_per_stratum": "4"})
    document["inputs"].append({"name": "prepared", "paths": {
        "default": "{ATTR::scenario}/{ATTR::output_root}/prepare/six-storm.prepared.npz"}, "data_paths": {},
        "store_name": "FFRD"})

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert: the cached kernels give the recipe the freshly prepared kernels give.
    shutil.move(seeded / OUTPUT / "recipes" / "run", seeded / OUTPUT / "recipes" / "cached")
    document["inputs"] = [source for source in document["inputs"] if source["name"] != "prepared"]
    _run(document, store_root, tmp_path / "work-fresh")
    assert _recipe(seeded, "cached").manifest.fingerprint == _recipe(seeded).manifest.fingerprint


# -- the event-sampler generators --------------------------------------------------------------------------------

def _event_sampler(spec: dict[str, Any]) -> Any:
    from stochastics.sampling.events import create_event_sampler
    from stochastics.sampling.parent import RainfallParentDefinition

    _, kernels = _binding()
    parent = None if "parent" not in spec else RainfallParentDefinition.from_dict(spec["parent"])
    return create_event_sampler(kernels, depth_units=spec["depth_units"],
                                critical_duration_hours=None if parent is None else parent.critical_duration_hours,
                                band_probability_ends=spec["band_ends"], parent=parent,
                                proposal_probabilities=spec.get("proposal_probabilities"))


def _parent_sampler(exponent: float = 0.0) -> Any:
    from stochastics.sampling.parent_strata import create_parent_sampler
    from stochastics.sampling.stratify import MagnitudeStratification

    return create_parent_sampler(_event_sampler(PARAMETRIC_SAMPLER), MagnitudeStratification.from_dict(MAGNITUDE),
                                 pattern_depth_exponent=exponent)


@pytest.mark.parametrize("spec", [SAMPLER, PARAMETRIC_SAMPLER,
                                  {**PARAMETRIC_SAMPLER, "proposal_probabilities": [0.25, 0.75]}],
                         ids=["plain", "parametric", "band-proposal"])
def test_iid_events_write_the_engines_recipe(store, tmp_path: Path, spec: dict[str, Any]) -> None:
    from stochastics.recipe.sst import generate_sst_iid

    store_root, seeded = store
    outcome, = _run(_payload({"transposition_generator": "iid-events", "event_sampler": spec, "event_count": "12"}),
                    store_root, tmp_path / "work")
    engine = generate_sst_iid(_event_sampler(spec), grid=_grid(), master_seed=4242, events=12)
    ours = _recipe(seeded)
    _same(ours, engine)
    assert (ours.manifest.design, ours.manifest.weight_scope) == ("sst-iid", "iid-event")
    assert ours.manifest.seeds.stream_layout == "engine-single-pass"
    assert outcome.summary["events_per_realization"] == 12


@pytest.mark.parametrize("policy", ["zero-event", "scale"])
def test_annual_maxima_write_the_engines_recipe(store, tmp_path: Path, policy: str) -> None:
    from stochastics.recipe.sst import generate_sst_annual_maxima

    store_root, seeded = store
    _run(_payload({"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER,
                   "event_count": "9", "below_threshold": policy}), store_root, tmp_path / "work")
    engine = generate_sst_annual_maxima(_event_sampler(PARAMETRIC_SAMPLER), below_threshold=policy, grid=_grid(),
                                        master_seed=4242, years=9)
    ours = _recipe(seeded)
    _same(ours, engine)
    assert (ours.manifest.design, ours.manifest.weight_scope) == ("sst-annual-maxima", "annual-maximum")


@pytest.mark.parametrize("scope", ["iid-event", "annual-maximum", "fixed-quota-event", "fixed-quota-annual"])
def test_parent_events_keep_their_weight_scope(store, tmp_path: Path, scope: str) -> None:
    from stochastics.recipe.sst import generate_sst_parent_events

    store_root, seeded = store
    strata = {"magnitude": MAGNITUDE, "weight_scope": scope, "pattern_depth_exponent": 1.0}
    proposal = None
    if not scope.startswith("fixed-quota"):
        proposal = [0.5, 0.3, 0.2]
        strata["proposal_probabilities"] = proposal
    _run(_payload({"transposition_generator": "parent-events", "event_sampler": PARAMETRIC_SAMPLER,
                   "event_count": "6", "parent_strata": strata}), store_root, tmp_path / "work")
    engine = generate_sst_parent_events(_parent_sampler(1.0), weight_scope=scope, grid=_grid(), master_seed=4242,
                                        events=6, proposal_probabilities=proposal)
    ours = _recipe(seeded)
    _same(ours, engine)
    assert (ours.manifest.design, ours.manifest.weight_scope) == ("sst-parametric", scope)


@pytest.mark.parametrize(("generator", "extra"), [
    ("iid-events", {"event_sampler": SAMPLER}),
    ("annual-maxima", {"event_sampler": PARAMETRIC_SAMPLER, "below_threshold": "zero-event"}),
    ("parent-events", {"event_sampler": PARAMETRIC_SAMPLER,
                       "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "iid-event"}}),
])
def test_each_cc_event_is_one_storm_occurrence_from_its_event_seed(store, tmp_path: Path, generator: str,
                                                                   extra: dict[str, Any]) -> None:
    from stochastics.random import CloudComputeSeeds
    from stochastics.recipe import sst

    store_root, seeded = store
    number = 1
    attributes = {"transposition_generator": generator, "event_count": "2", "event_number": str(number), **extra}
    outcome, = _run(_payload(attributes, per_event=True), store_root, tmp_path / "work")
    entry = json.loads((seeded / OUTPUT / "seeds.json").read_text())[number]["seeds"]["stochastics-plugin"]
    seeds = CloudComputeSeeds.from_seed_set(entry)
    if generator == "iid-events":
        engine = sst.generate_sst_iid(_event_sampler(SAMPLER), grid=_grid(), cc_seeds=seeds)
    elif generator == "annual-maxima":
        engine = sst.generate_sst_annual_maxima(_event_sampler(PARAMETRIC_SAMPLER), below_threshold="zero-event",
                                                grid=_grid(), cc_seeds=seeds)
    else:
        engine = sst.generate_sst_parent_events(_parent_sampler(), weight_scope="iid-event", grid=_grid(),
                                                cc_seeds=seeds)
    ours = _recipe(seeded)
    _same(ours, engine)
    assert ours.manifest.seeds.stream_layout == "cc-per-event"
    assert outcome.summary["cc_position"]["offset"] == number


# -- refusals ----------------------------------------------------------------------------------------------------

_IID = {"transposition_generator": "iid-events", "event_sampler": SAMPLER, "event_count": "4"}


@pytest.mark.parametrize(("attributes", "per_event", "error", "match"), [
    ({**_IID, "uncertainty_mode": "FullUncertainty", "realization_count": "2"}, False, UnsupportedRequestError,
     "PointEstimate"),
    ({**_IID, "catalog_uncertainty": "year-block-bootstrap"}, False, UnsupportedRequestError, "catalog_uncertainty"),
    ({**_IID, "events_per_stratum": "4"}, False, ConfigurationError, "events_per_stratum"),
    ({**_IID, "transposition_design": DESIGNS["uniform-1"]}, False, ConfigurationError, "transposition_design"),
    ({**_IID, "minimum_basin_depth": "1"}, False, ConfigurationError, "minimum_basin_depth"),
    ({**_IID, "below_threshold": "scale"}, False, ConfigurationError, "below_threshold"),
    ({**_IID, "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "iid-event"}}, False, ConfigurationError,
     "parent_strata"),
    ({"transposition_generator": "annual-maxima", "event_sampler": SAMPLER, "event_count": "4",
      "below_threshold": "zero-event"}, False, ConfigurationError, "needs a parent"),
    ({"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER, "event_count": "4"}, False,
     ConfigurationError, "below_threshold"),
    ({"transposition_generator": "parent-events", "event_sampler": PARAMETRIC_SAMPLER, "event_count": "6",
      "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "fixed-quota-event",
                        "proposal_probabilities": [0.5, 0.3, 0.2]}}, False, ConfigurationError, "takes none"),
    ({"transposition_generator": "parent-events", "event_sampler": PARAMETRIC_SAMPLER, "event_count": "6",
      "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "fixed-quota-event"}, "event_number": "0"}, True,
     ConfigurationError, "master-seed"),
    ({**_IID, "event_number": "4"}, True, ConfigurationError, "outside the run"),
    ({**_IID, "event_number": "0", "run_seed": "7"}, True, ConfigurationError, "run_seed"),
    ({"transposition_design": DESIGNS["uniform-1"], "events_per_stratum": "4", "event_count": "4"}, False,
     ConfigurationError, "event_count"),
    ({"transposition_generator": "parent-events", "event_sampler": PARAMETRIC_SAMPLER, "event_count": "5",
      "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "fixed-quota-event"}}, False, ConfigurationError,
     "equal positive counts"),
])
def test_generator_refusals_exit_2(store, tmp_path: Path, attributes: dict, per_event: bool, error: type,
                                   match: str) -> None:
    store_root, seeded = store
    with pytest.raises(error, match=match) as raised:
        _run(_payload(attributes, per_event=per_event), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2
    assert not (seeded / OUTPUT / "recipes" / "run").exists()


def test_event_samplers_refuse_the_event_manifest_view(store, tmp_path: Path) -> None:
    store_root, seeded = store
    document = _payload(_IID)
    document["actions"][0]["outputs"].append({"name": "event_manifest", "paths": {
        "default": "{ATTR::scenario}/{ATTR::output_root}/recipes/run-manifests"}, "data_paths": {},
        "store_name": "FFRD"})
    with pytest.raises(ConfigurationError, match="no event-manifest view"):
        _run(document, store_root, tmp_path / "work")


def test_rainfall_frequency_refuses_the_generator_attributes() -> None:
    from stochastics_plugin.actions import _mode2

    assert {"transposition_generator", "event_sampler", "event_count", "below_threshold",
            "parent_strata"} <= set(_mode2.SST_ONLY)


def test_iid_sample_payload_writes_the_engines_recipe(store, tmp_path: Path) -> None:
    from stochastics.recipe.sst import generate_sst_iid

    store_root, seeded = store
    _run(payload_document("sample-events-iid"), store_root, tmp_path / "work")
    engine = generate_sst_iid(_event_sampler(PARAMETRIC_SAMPLER), grid=_grid(), master_seed=12345, events=12)
    _same(_recipe(seeded, "iid-events"), engine)
