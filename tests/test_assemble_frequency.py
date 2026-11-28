"""``assemble-frequency`` against direct ``stochastics.postprocess`` calls on the committed six-storm fixture.

Every artifact the action writes is compared byte for byte with the same Stochastics calls made directly: the
stratified measure of a fixed-quota design, the Poisson-events measure of IID and importance-weighted parent events
(ordinary and self-normalized estimators) over supplied Poisson year counts, the annual-maximum measure of annual
draws (weighted plotting positions, both estimators, both inversions), the Kish effective sample size, the Beta
limits at an equivalent record length given as an input (the planned cloud-compute fan-in is
``tests/test_fan_out.py``). hms-runner peak tables become the same responses as their Parquet twin. Refusals exit 2
before any input is fetched.
"""

from __future__ import annotations

import dataclasses
import json
import re
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import __version__, cli
from stochastics_plugin.actions import _peaks
from stochastics_plugin.checkpoint import DIRECTORY_INDEX, canonical_json, directory_index
from stochastics_plugin.errors import ConfigurationError, InputError, PluginError
from tests.conftest import FIXTURE, OUTPUT, payload_document, seed_store, write_payload

pytestmark = pytest.mark.engine

PARENT = {"type": "RainfallParentDefinition", "version": 1, "interpretation": "pot_gpd",
          "critical_duration_hours": 1.0, "depth_units": "mm", "reference_arrival_rate": 7.25,
          "distribution": {"family": "GeneralizedPareto", "parameters": [1.0, 5.0, -0.1]}}
TARGET = "J1/Outflow"
RUNS = f"{OUTPUT}/fan-in"
"""Where the tests place recipes and responses in the store (below the seeded study)."""

STORE = {"name": "FFRD", "store_type": "S3", "profile": "FFRD", "params": {"root": "/model-library/{ATTR::study}"}}


# -- fixtures: recipes and responses made by the engine ----------------------------------------------------------

def _binding() -> tuple[Any, Any]:
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.geometry.spatial import rasterize, valid_placements
    from stochastics.transposition.kernels import ResponseKernels

    catalog, _, valid = load_blob(FIXTURE / "synthetic-six-storm.pyhcatlg")
    watershed = rasterize(read_geojson_polygon(FIXTURE / "watershed.geojson", "TEST", "TEST"), catalog.grid)
    domain = rasterize(read_geojson_polygon(FIXTURE / "transposition-domain.geojson", "TEST", "TEST"),
                       catalog.grid).restrict(valid)
    return catalog, ResponseKernels(catalog, watershed, valid_placements(watershed, domain)).prepare()


def _grid() -> Any:
    from stochastics.recipe import GridDeclaration

    return GridDeclaration(1.0, 5, 1.0, unit_system="Metric")


def _sampler(proposal: list[float] | None = None) -> Any:
    from stochastics.sampling.events import create_event_sampler
    from stochastics.sampling.parent import RainfallParentDefinition

    _, kernels = _binding()
    return create_event_sampler(kernels, depth_units="mm", critical_duration_hours=1.0,
                                band_probability_ends=[0.5, 1.0], parent=RainfallParentDefinition.from_dict(PARENT),
                                proposal_probabilities=proposal, pattern_neighbours=3)


def _fixed_quota(mode: str = "PointEstimate", realizations: int = 1) -> Any:
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import UniformTranspositionDesign

    catalog, kernels = _binding()
    return generate_sst_fixed_quota(UniformTranspositionDesign(2), catalog, kernels, grid=_grid(),
                                    events_per_stratum=20, master_seed=11, mode=mode, realizations=realizations)


def _site_mixture(events: int = 40) -> Any:
    """An importance-sampled (site-mixture) fixed-quota recipe: its weights carry the importance ratios."""
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.sampling.site_mixture import SiteMixture
    from stochastics.transposition.depth_table import TranspositionDepthTable
    from stochastics.transposition.importance import SiteMixtureDesign

    catalog, kernels = _binding()
    table = TranspositionDepthTable.create(kernels, None)
    mixture = SiteMixture.build(table.nominal_probabilities, {"basin": table.depths}, defensive=0.2, tops=(0.05, 0.2),
                                band_shares=(0.2, 0.3, 0.5))
    return generate_sst_fixed_quota(SiteMixtureDesign(mixture, table), catalog, kernels, grid=_grid(),
                                    events_per_stratum=events, master_seed=23)


def _iid(events: int = 120, proposal: list[float] | None = None) -> Any:
    from stochastics.recipe.sst import generate_sst_iid

    return generate_sst_iid(_sampler(proposal), grid=_grid(), master_seed=13, events=events)


def _annual(years: int = 60) -> Any:
    from stochastics.recipe.sst import generate_sst_annual_maxima

    return generate_sst_annual_maxima(_sampler(), below_threshold="zero-event", grid=_grid(), master_seed=17,
                                      years=years)


def _parent(scope: str, events: int = 90) -> Any:
    from stochastics.recipe.sst import generate_sst_parent_events
    from stochastics.sampling.parent_strata import create_parent_sampler, make_stratification

    sampler = create_parent_sampler(_sampler(), make_stratification(number_of_bins=3), pattern_depth_exponent=1.0)
    proposal = None if scope.startswith("fixed-quota") else [0.2, 0.3, 0.5]
    return generate_sst_parent_events(sampler, weight_scope=scope, grid=_grid(), master_seed=19, events=events,
                                      proposal_probabilities=proposal)


def _values(recipe: Any) -> np.ndarray:
    """A deterministic routed outcome per recipe row: a rating of the basin depth (NaN when not routed)."""
    events = recipe.events()
    routed = np.asarray(events["status"]) == 0
    depth = np.asarray(events["basin_average_depth"], dtype=np.float64)
    return np.where(routed, 3.0 * depth + 1.0, np.nan)


def _responses(recipe: Any, values: np.ndarray | None = None) -> Any:
    from stochastics.responses.model import ResponseMetadata, ResponseTable, RoutedResponses

    events = recipe.events()
    values = _values(recipe) if values is None else values
    status = np.where(np.asarray(events["status"]) == 0, np.where(np.isfinite(values), 0, 2), 1).astype(np.int8)
    table = ResponseTable({"event_index": np.asarray(events["event_index"], dtype=np.int64),
                           "realization_id": np.asarray(events["realization_id"]),
                           "target_id": np.array([TARGET] * events.rows, dtype=object),
                           "value": np.where(status == 0, values, np.nan), "status": status})
    metadata = ResponseMetadata(recipe_fingerprint=recipe.fingerprint, model="test", model_identity="test-model",
                                targets={TARGET: {"units": "cms", "harvest": "peak"}}, generator="tests",
                                generator_version="1")
    return RoutedResponses(metadata, table)


def _put_recipe(store: Path, key: str, recipe: Any) -> Path:
    """Write a recipe directory into the store with the index a plugin output carries."""
    from stochastics.recipe.parquet import write_recipe

    target = store / key
    write_recipe(target, recipe)
    (target / DIRECTORY_INDEX).write_bytes(canonical_json(directory_index(target)))
    return target


def _put_responses(store: Path, key: str, responses: Any) -> Path:
    from stochastics.responses.parquet import write_responses

    path = store / key
    path.parent.mkdir(parents=True, exist_ok=True)
    write_responses(path, responses)
    return path


def _peak_text(rows: dict[int, float], pathname: str = "//J1/FLOW//1Hour/RUN:SST/") -> str:
    """An hms-runner peak table: the header without a trailing comma, rows with one (Java Double.toString)."""
    lines = [f"eventNumber,{pathname}"]
    lines += [f"{number},{value!r}," for number, value in rows.items()]
    return "\n".join(lines) + "\n"


def _source(name: str, paths: dict[str, str]) -> dict[str, Any]:
    return {"name": name, "paths": paths, "data_paths": {}, "store_name": "FFRD"}


def _payload(inputs: dict[str, dict[str, str]], attributes: dict[str, Any], name: str = "out") -> dict[str, Any]:
    action_attributes = {key: value if isinstance(value, str) else json.dumps(value) for key, value in
                         attributes.items()}
    return {"attributes": {"study": "six-storm-fixture", "scenario": "baseline", "output_root": "simulations"},
            "stores": [STORE], "inputs": [_source(n, p) for n, p in inputs.items()],
            "outputs": [_source("frequency_curves", {"default": f"baseline/simulations/fan-in/{name}"})],
            "actions": [{"name": "assemble-frequency", "type": "assemble-frequency", "description": "Fan in.",
                         "attributes": action_attributes, "stores": [], "inputs": [], "outputs": []}]}


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _relative(key: str) -> str:
    """A store key below the study root (the data sources' paths)."""
    return key.removeprefix("model-library/six-storm-fixture/")


@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_store(store_root)


def _expected(directory: Path, stem: str, curve: Any, table: Any, responses_sha256: str, uncertainty: Any = None):
    """Write the curves the direct calls give, with the action's generator identity."""
    from stochastics.postprocess.results import curves_table, metadata_for, write_frequency_curves

    return write_frequency_curves(directory / stem, curves_table(curve, uncertainty),
                                  metadata_for(curve, table, uncertainty=uncertainty,
                                               responses_sha256=responses_sha256, generator="stochastics-plugin",
                                               generator_version=__version__))


def _same_files(ours: Path, theirs: tuple[Path, Path]) -> None:
    for expected in theirs:
        assert (ours / expected.name).read_bytes() == expected.read_bytes(), expected.name


def _whole_run(store_root: Path, store: Path, tmp_path: Path, recipe: Any, attributes: dict[str, Any],
               counts: list[int] | None = None, name: str = "out"):
    from stochastics.results import file_sha256

    _put_recipe(store, f"{RUNS}/recipe", recipe)
    responses = _put_responses(store, f"{RUNS}/responses.parquet", _responses(recipe))
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
              "responses": {"default": _relative(f"{RUNS}/responses.parquet")}}
    if counts is not None:
        (store / RUNS / "counts.json").write_text(json.dumps(counts), encoding="utf-8")
        inputs["poisson_year_counts"] = {"default": _relative(f"{RUNS}/counts.json")}
    outcome, = _run(_payload(inputs, attributes, name), store_root, tmp_path / f"work-{name}")
    return outcome, store / RUNS / name, file_sha256(responses)


def _table(recipe: Any, counts: list[int] | None = None) -> Any:
    from stochastics.postprocess.table import EventTable

    table = EventTable.from_recipe(recipe, _responses(recipe))
    if counts is not None:
        year = np.repeat(np.arange(len(counts), dtype=np.int32), np.asarray(counts))
        table = dataclasses.replace(table, year_id=year, synthetic_years=len(counts))
    return table


def _counts(events: int, years: int, seed: int = 5) -> list[int]:
    """Synthetic Poisson year counts summing to the event count (test data, drawn here, not by the action)."""
    rng = np.random.default_rng(seed)
    counts = rng.multinomial(events, np.full(years, 1.0 / years))
    return [int(c) for c in counts]


GRID = {"level_nodes": "12", "aep_nodes": "10"}


# -- measures ----------------------------------------------------------------------------------------------------

def test_fixed_quota_run_is_the_stratified_assembly(store, tmp_path: Path) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble

    store_root, seeded = store
    recipe = _fixed_quota()
    outcome, out, sha = _whole_run(store_root, seeded, tmp_path, recipe, dict(GRID))
    table = _table(recipe)
    curve = assemble(table, measures.StratifiedAnnual(), level_nodes=12, aep_nodes=10)
    _same_files(out, _expected(tmp_path, "frequency", curve, table, sha))
    assert outcome.summary["measure"] == "stratified-annual"
    diagnostics = json.loads((out / "frequency.diagnostics.json").read_text())
    assert diagnostics["measure"] == "stratified-annual" and diagnostics["events"]["layout"] == "whole-run"


@pytest.mark.parametrize("normalization", ["ordinary", "self-normalized"])
@pytest.mark.parametrize("kind", ["iid", "iid-proposal", "parent-iid"])
def test_iid_events_are_read_over_supplied_poisson_years(store, tmp_path: Path, kind: str,
                                                         normalization: str) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.errors import kish_effective_sample_size

    store_root, seeded = store
    recipe = {"iid": lambda: _iid(), "iid-proposal": lambda: _iid(proposal=[0.2, 0.8]),
              "parent-iid": lambda: _parent("iid-event")}[kind]()
    counts = _counts(recipe.events().rows, 40)
    _, out, sha = _whole_run(store_root, seeded, tmp_path, recipe, {**GRID, "normalization": normalization},
                             counts=counts)
    table = _table(recipe, counts)
    curve = assemble(table, measures.PoissonEvents(normalization=normalization), level_nodes=12, aep_nodes=10)
    _same_files(out, _expected(tmp_path, "frequency", curve, table, sha))
    diagnostics = json.loads((out / "frequency.diagnostics.json").read_text())
    assert diagnostics["measure"] == "poisson-events"
    assert diagnostics["kish_effective_sample_size"] == [kish_effective_sample_size(log_weights=table.log_weight)]
    if kind != "iid":
        assert diagnostics["kish_effective_sample_size"][0] < recipe.events().rows  # importance weights


@pytest.mark.parametrize(("options", "measure_options"), [
    ({}, {}),
    ({"plotting_positions": "hazen"}, {"positions": "hazen"}),
    ({"plotting_positions": "gringorten", "normalization": "self-normalized"},
     {"positions": "gringorten", "normalization": "self-normalized"}),
    ({"inversion": "order-statistic"}, {"inversion": "order-statistic"}),
])
@pytest.mark.parametrize("kind", ["annual", "parent-annual"])
def test_annual_draws_are_the_annual_maximum_assembly(store, tmp_path: Path, kind: str, options: dict,
                                                      measure_options: dict) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble

    store_root, seeded = store
    recipe = _annual() if kind == "annual" else _parent("annual-maximum")
    _, out, sha = _whole_run(store_root, seeded, tmp_path, recipe, {**GRID, **options})
    table = _table(recipe)
    curve = assemble(table, measures.AnnualMaximum(**measure_options), level_nodes=12, aep_nodes=10)
    _same_files(out, _expected(tmp_path, "frequency", curve, table, sha))


def test_weighted_plotting_positions_read_the_importance_weighted_years(store, tmp_path: Path) -> None:
    # The level read of importance-weighted annual draws inverts the weighted positions RMC.Numerics computes.
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.results import read_frequency_curves

    store_root, seeded = store
    recipe = _parent("annual-maximum")
    _, out, _ = _whole_run(store_root, seeded, tmp_path, recipe, {**GRID, "plotting_positions": "hazen"})
    arrays, metadata = read_frequency_curves(out / "frequency.curves.parquet")
    curve = assemble(_table(recipe), measures.AnnualMaximum(positions="hazen"), level_nodes=12, aep_nodes=10)
    level_rows = np.asarray(arrays["axis"]) == "level-at-aep"
    assert np.asarray(arrays["value"])[level_rows].tobytes() == curve.level_at_aep[0][::-1].tobytes() or \
        np.asarray(arrays["value"])[level_rows].tobytes() == curve.level_at_aep[0].tobytes()
    assert metadata["positions"] == "hazen"
    assert float(np.ptp(np.asarray(recipe.events()["weight"]))) > 0.0  # the years carry unequal weights


# -- Beta limits at an equivalent record length given as an input --------------------------------------------------

def test_beta_limits_at_a_supplied_erl_are_the_direct_product(store, tmp_path: Path) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.uncertainty.beta import beta_limits_at_erl

    store_root, seeded = store
    recipe = _fixed_quota()
    _, out, sha = _whole_run(store_root, seeded, tmp_path, recipe,
                             {**GRID, "uncertainty_method": "beta-erl", "erl_years": "30",
                              "erl_provenance": "study input", "beta_level": "0.8"})
    table = _table(recipe)
    curve = assemble(table, measures.StratifiedAnnual(), targets=[TARGET], level_nodes=12, aep_nodes=10)
    limits = beta_limits_at_erl(curve.realizations[0][0], measures.StratifiedAnnual(), erl_years=30.0,
                                aeps=curve.aeps, level=0.8, erl_provenance="study input")
    _same_files(out, _expected(tmp_path, "frequency.target-000.beta-erl", curve, table, sha, limits))
    beta = json.loads((out / "frequency.diagnostics.json").read_text())["beta_erl"]
    assert (beta["erl_years"], beta["erl_provenance"], beta["placeholder"]) == (30.0, "study input", False)
    assert beta["beta_method"] == limits.provenance["beta_method"] == "annual-order-statistic-beta"
    assert set(beta["targets"][0]) == {"target", "artifact", "statuses"}


def test_storm_rate_limits_are_the_direct_product(store, tmp_path: Path) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.uncertainty.rate import RATE_QUALIFICATION_STATUS, storm_rate_limits

    store_root, seeded = store
    recipe = _fixed_quota()
    _, out, sha = _whole_run(store_root, seeded, tmp_path, recipe,
                             {**GRID, "uncertainty_method": "storm-rate", "erl_years": "30",
                              "erl_provenance": "study input", "rate_c": "1.5", "rate_c_provenance": "SST catalog",
                              "beta_level": "0.8"})
    table = _table(recipe)
    curve = assemble(table, measures.StratifiedAnnual(), targets=[TARGET], level_nodes=12, aep_nodes=10)
    limits = storm_rate_limits(curve.realizations[0][0], measures.StratifiedAnnual(), erl_years=30.0, rate_c=1.5,
                               aeps=curve.aeps, level=0.8, erl_provenance="study input",
                               rate_c_provenance="SST catalog")
    _same_files(out, _expected(tmp_path, "frequency.target-000.storm-rate", curve, table, sha, limits))
    rate = json.loads((out / "frequency.diagnostics.json").read_text())["storm_rate"]
    assert (rate["erl_years"], rate["rate_c"], rate["rate_c_provenance"]) == (30.0, 1.5, "SST catalog")
    assert rate["qualification"] == RATE_QUALIFICATION_STATUS
    assert set(rate["targets"][0]) == {"target", "artifact", "statuses"}


def test_storm_rate_keeps_every_limit_it_computed(store, tmp_path: Path) -> None:
    # 1 / (1 / aeps) differs from the curve's grid in the last bit at some nodes, and the artifact matches its rows
    # by exact AEP: storm_rate_limits keeps the grid it is given (Stochastics #43), so no node loses its limits.
    import pyarrow.parquet as pq
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.uncertainty.rate import storm_rate_limits

    store_root, seeded = store
    recipe = _fixed_quota()
    _, out, _ = _whole_run(store_root, seeded, tmp_path, recipe,
                           {"level_nodes": "12", "aep_nodes": "100", "uncertainty_method": "storm-rate",
                            "erl_years": "30", "erl_provenance": "study", "rate_c": "1"})
    curve = assemble(_table(recipe), measures.StratifiedAnnual(), targets=[TARGET], level_nodes=12, aep_nodes=100)
    limits = storm_rate_limits(curve.realizations[0][0], measures.StratifiedAnnual(), erl_years=30.0, rate_c=1.0,
                               aeps=curve.aeps)
    aeps = np.asarray(curve.aeps)
    assert bool(np.any(1.0 / (1.0 / aeps) != aeps))  # the round trip this test guards
    np.testing.assert_array_equal(np.asarray(limits.aeps), aeps)
    written = pq.read_table(out / "frequency.target-000.storm-rate.curves.parquet")
    assert int(np.count_nonzero(np.isfinite(np.asarray(written["lower"])))) == int(
        np.count_nonzero(np.isfinite(limits.lower)))


@pytest.mark.parametrize("missing", ["erl_years", "rate_c"])
def test_storm_rate_needs_its_record_length_and_rate_factor(store, tmp_path: Path, missing: str) -> None:
    store_root, seeded = store
    attributes = {**GRID, "uncertainty_method": "storm-rate", "erl_years": "30", "erl_provenance": "study",
                  "rate_c": "1"}
    del attributes[missing]
    if missing == "erl_years":
        del attributes["erl_provenance"]
    with pytest.raises(ConfigurationError, match=missing) as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), attributes)
    assert raised.value.exit_code == 2


def test_rate_settings_belong_to_storm_rate(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="storm-rate") as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, "uncertainty_method": "beta-erl",
                                                                  "rate_c": "1"})
    assert raised.value.exit_code == 2


def _catalog_years(seeded: Path, table: Any) -> dict[str, Any]:
    """A catalog_years document over the table's storms (twelve complete years) and its input."""
    storms = int(np.max(table.storm_id)) + 1
    document = {"complete_years": list(range(2000, 2012)), "storm_years": [2000 + i % 12 for i in range(storms)]}
    (seeded / RUNS).mkdir(parents=True, exist_ok=True)
    (seeded / RUNS / "catalog-years.json").write_text(json.dumps(document), encoding="utf-8")
    return document


def _with_catalog_years(store_root: Path, seeded: Path, tmp_path: Path, recipe: Any, attributes: dict[str, Any],
                        name: str):
    _put_recipe(seeded, f"{RUNS}/recipe-{name}", recipe)
    _put_responses(seeded, f"{RUNS}/responses-{name}.parquet", _responses(recipe))
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe-{name}")},
              "responses": {"default": _relative(f"{RUNS}/responses-{name}.parquet")},
              "catalog_years": {"default": _relative(f"{RUNS}/catalog-years.json")}}
    return _run(_payload(inputs, attributes, name), store_root, tmp_path / f"work-{name}")


@pytest.mark.parametrize("method", ["bootstrap", "jackknife"])
def test_experimental_resampling_limits_are_the_direct_product(store, tmp_path: Path, method: str) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.table import CatalogYears
    from stochastics.postprocess.uncertainty.bootstrap import year_block_bootstrap
    from stochastics.postprocess.uncertainty.jackknife import circular_jackknife
    from stochastics.results import file_sha256

    store_root, seeded = store
    recipe = _fixed_quota()
    table = _table(recipe)
    document = _catalog_years(seeded, table)
    settings = {"bootstrap_seed": "7", "bootstrap_replicates": "50"} if method == "bootstrap" else {"jackknife_d": "3"}
    _with_catalog_years(store_root, seeded, tmp_path, recipe,
                        {**GRID, "uncertainty_method": method, "experimental": "true", **settings}, method)
    out = seeded / RUNS / method
    years = CatalogYears.from_storm_years(document["complete_years"], document["storm_years"])
    curve = assemble(table, measures.StratifiedAnnual(), targets=[TARGET], level_nodes=12, aep_nodes=10)
    if method == "bootstrap":
        product = year_block_bootstrap(table, measures.StratifiedAnnual(), years, levels=curve.levels[0],
                                       aeps=curve.aeps, seed=7, n_replicates=50, target=TARGET, level=0.9)
    else:
        common_to_rare = np.asarray(curve.aeps)[::-1].copy()
        product = circular_jackknife(table, measures.StratifiedAnnual(), years, aeps=common_to_rare, d=3, level=0.9,
                                     target=TARGET, experimental=True)
    sha = file_sha256(seeded / RUNS / f"responses-{method}.parquet")
    _same_files(out, _expected(tmp_path, f"frequency.target-000.{method}", curve, table, sha, product))
    block = json.loads((out / "frequency.diagnostics.json").read_text())[method]
    assert block["experimental"] is True and set(block["targets"][0]) == {"target", "artifact", "statuses"}


@pytest.mark.parametrize("measure", ["stratified-annual", "annual-maximum"])
def test_the_jackknife_reads_any_aep_grid_order(store, tmp_path: Path, measure: str) -> None:
    # A descending grid (given, or the annual-maximum measure's default) as well as the ascending SST default
    # one: the jackknife takes its AEPs common to rare whatever the curves' order.
    store_root, seeded = store
    recipe = _fixed_quota() if measure == "stratified-annual" else _annual()
    _catalog_years(seeded, _table(recipe))
    attributes = {"level_nodes": "12", "aeps": [0.5, 0.2, 0.1, 0.05, 0.01], "uncertainty_method": "jackknife",
                  "experimental": "true", "jackknife_d": "3"}
    if measure == "annual-maximum":
        attributes.pop("aeps")
        attributes["aep_nodes"] = "10"
    _with_catalog_years(store_root, seeded, tmp_path, recipe, attributes, f"order-{measure}")
    assert (seeded / RUNS / f"order-{measure}" / "frequency.target-000.jackknife.curves.parquet").exists()


@pytest.mark.parametrize(("attributes", "match"), [
    ({"uncertainty_method": "bootstrap", "bootstrap_seed": "7"}, "experimental"),
    ({"uncertainty_method": "jackknife"}, "experimental"),
    ({"uncertainty_method": "bootstrap", "experimental": "true"}, "bootstrap_seed"),
    ({"uncertainty_method": "beta-erl", "jackknife_d": "3"}, "jackknife"),
])
def test_resampling_limits_are_experimental_and_seeded(store, tmp_path: Path, attributes, match) -> None:
    store_root, seeded = store
    recipe = _fixed_quota()
    _catalog_years(seeded, _table(recipe))
    with pytest.raises(ConfigurationError, match=match) as raised:
        _with_catalog_years(store_root, seeded, tmp_path, recipe, {**GRID, **attributes}, "refused")
    assert raised.value.exit_code == 2


@pytest.mark.parametrize(("attributes", "match"), [
    ({"uncertainty_method": "jackknife", "experimental": "true", "erl_years": "30", "erl_provenance": "study"},
     "erl_years"),
    ({"uncertainty_method": "beta-erl", "experimental": "true"}, "experimental"),
])
def test_settings_a_method_does_not_read_are_refused(store, tmp_path: Path, attributes, match) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match=match) as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, **attributes})
    assert raised.value.exit_code == 2


def test_catalog_years_belong_to_the_resampling_methods(store, tmp_path: Path) -> None:
    store_root, seeded = store
    recipe = _fixed_quota()
    _catalog_years(seeded, _table(recipe))
    with pytest.raises(ConfigurationError, match="catalog_years") as raised:
        _with_catalog_years(store_root, seeded, tmp_path, recipe, dict(GRID), "stray-years")
    assert raised.value.exit_code == 2


def test_resampling_limits_need_the_catalog_years(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="catalog_years") as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, "uncertainty_method": "jackknife",
                                                                  "experimental": "true"})
    assert raised.value.exit_code == 2


def test_beta_without_erl_years_records_the_placeholder(store, tmp_path: Path) -> None:
    from stochastics.postprocess.results import read_frequency_curves

    store_root, seeded = store
    _, out, _ = _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, "uncertainty_method": "beta-erl"})
    beta = json.loads((out / "frequency.diagnostics.json").read_text())["beta_erl"]
    assert (beta["erl_years"], beta["erl_provenance"], beta["placeholder"]) == (45.0, "placeholder-2026-12", True)
    _, metadata = read_frequency_curves(out / "frequency.target-000.beta-erl.curves.parquet")
    assert metadata["erl_provenance"] == "placeholder-2026-12" and float(metadata["erl_years_input"]) == 45.0


def test_beta_on_poisson_events_reads_the_annual_scale(store, tmp_path: Path) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.uncertainty.beta import beta_limits_at_erl

    store_root, seeded = store
    recipe = _iid()
    counts = _counts(recipe.events().rows, 40)
    _, out, sha = _whole_run(store_root, seeded, tmp_path, recipe,
                             {**GRID, "uncertainty_method": "beta-erl", "erl_years": "25",
                              "erl_provenance": "study input"}, counts=counts)
    table = _table(recipe, counts)
    curve = assemble(table, measures.PoissonEvents(), targets=[TARGET], level_nodes=12, aep_nodes=10)
    limits = beta_limits_at_erl(curve.realizations[0][0], measures.PoissonEvents(), erl_years=25.0, aeps=curve.aeps,
                                erl_provenance="study input")
    _same_files(out, _expected(tmp_path, "frequency.target-000.beta-erl", curve, table, sha, limits))


# -- hms-runner peak tables --------------------------------------------------------------------------------------

def test_peak_tables_route_like_their_parquet_twin(store, tmp_path: Path) -> None:
    from stochastics.postprocess.results import read_frequency_curves

    store_root, seeded = store
    recipe = _fixed_quota()
    _, parquet_out, _ = _whole_run(store_root, seeded, tmp_path, recipe, dict(GRID), name="parquet")
    values = _values(recipe)
    numbers = np.asarray(recipe.events()["event_index"]) + 1
    rows = {int(n): float(v) for n, v in zip(numbers, values, strict=True) if np.isfinite(v)}
    (seeded / RUNS / "72h_peaks.csv").write_text(_peak_text(rows), encoding="utf-8")
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
              "peaks": {"default": _relative(f"{RUNS}/72h_peaks.csv")}}
    _run(_payload(inputs, {**GRID, "targets": ["J1/FLOW@72"], "peak_duration_steps": "72",
                           "peak_units": {"J1/FLOW": "cfs"}}, "peaks"), store_root,
         tmp_path / "work-peaks")
    ours, _ = read_frequency_curves(seeded / RUNS / "peaks" / "frequency.curves.parquet")
    theirs, _ = read_frequency_curves(parquet_out / "frequency.curves.parquet")
    for column in ("x", "value", "standard_error", "ess_event"):
        assert np.asarray(ours[column]).tobytes() == np.asarray(theirs[column]).tobytes(), column
    assert set(ours["element"]) == {"J1"} and set(ours["output_type"]) == {"FLOW@72"}


def _peaks_run(store_root: Path, seeded: Path, tmp_path: Path, pathname: str, attributes: dict[str, Any], name: str):
    recipe = _fixed_quota()
    numbers = np.asarray(recipe.events()["event_index"]) + 1
    rows = {int(n): float(v) for n, v in zip(numbers, _values(recipe), strict=True) if np.isfinite(v)}
    _put_recipe(seeded, f"{RUNS}/recipe-{name}", recipe)
    (seeded / RUNS / f"{name}_peaks.csv").write_text(_peak_text(rows, pathname), encoding="utf-8")
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe-{name}")},
              "peaks": {"default": _relative(f"{RUNS}/{name}_peaks.csv")}}
    return _run(_payload(inputs, {**GRID, "peak_duration_steps": "72", **attributes}, name), store_root,
                tmp_path / f"work-{name}")


def _two_duration_tables(seeded: Path, recipe: Any, folder: str) -> dict[str, dict[int, float]]:
    """Write a 24-step and a 72-step peak table of the recipe (the 72-step peaks twice the 24-step); return them."""
    numbers = np.asarray(recipe.events()["event_index"]) + 1
    base = {int(n): float(v) for n, v in zip(numbers, _values(recipe), strict=True) if np.isfinite(v)}
    tables = {"24": base, "72": {n: 2.0 * v for n, v in base.items()}}
    (seeded / RUNS / folder).mkdir(parents=True, exist_ok=True)
    for duration, rows in tables.items():
        (seeded / RUNS / folder / f"{duration}h_peaks.csv").write_text(_peak_text(rows), encoding="utf-8")
    return tables


def test_peak_tables_of_several_durations_give_a_target_per_duration(store, tmp_path: Path) -> None:
    from stochastics.postprocess.results import read_frequency_curves

    store_root, seeded = store
    recipe = _fixed_quota()
    _put_recipe(seeded, f"{RUNS}/recipe", recipe)
    _two_duration_tables(seeded, recipe, "durations")
    units = {"peak_units": {"J1/FLOW": "cfs"}}
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
              "peaks": {duration: _relative(f"{RUNS}/durations/{duration}h_peaks.csv") for duration in ("24", "72")}}
    _run(_payload(inputs, {**GRID, **units}, "two"), store_root, tmp_path / "work-two")
    single = {"recipe": inputs["recipe"], "peaks": {"default": inputs["peaks"]["72"]}}
    _run(_payload(single, {**GRID, **units, "peak_duration_steps": "72"}, "one"), store_root, tmp_path / "work-one")
    both, _ = read_frequency_curves(seeded / RUNS / "two" / "frequency.curves.parquet")
    alone, _ = read_frequency_curves(seeded / RUNS / "one" / "frequency.curves.parquet")
    assert set(both["output_type"]) == {"FLOW@24", "FLOW@72"}
    rows = [i for i, kind in enumerate(both["output_type"]) if kind == "FLOW@72"]
    for column in ("x", "value", "standard_error"):
        assert np.asarray(both[column])[rows].tobytes() == np.asarray(alone[column]).tobytes(), column


def test_job_peak_tables_of_several_durations_are_gathered_per_duration(store, tmp_path: Path) -> None:
    from stochastics.postprocess.results import read_frequency_curves

    store_root, seeded = store
    recipe = _fixed_quota()
    _put_recipe(seeded, f"{RUNS}/recipe", recipe)
    _two_duration_tables(seeded, recipe, "jobs/1")  # one job holding every event
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
              "event_peaks": {d: _relative(f"{RUNS}/jobs/{{event_number}}/{d}h_peaks.csv") for d in ("24", "72")}}
    attributes = {**GRID, "peak_units": {"J1/FLOW": "cfs"}, "first_event_number": "1", "realization_count": "1",
                  "events_per_realization": "1"}
    _run(_payload(inputs, attributes, "jobs-two"), store_root, tmp_path / "work-jobs")
    both, _ = read_frequency_curves(seeded / RUNS / "jobs-two" / "frequency.curves.parquet")
    assert set(both["output_type"]) == {"FLOW@24", "FLOW@72"}


@pytest.mark.parametrize(("keys", "attributes", "match"), [
    (("default", "24"), {"peak_duration_steps": "24"}, "path keys"),
    (("24", "72"), {"peak_duration_steps": "24"}, "peak_duration_steps"),
    (("default",), {}, "peak_duration_steps"),
    (("1h",), {}, "1h"),
])
def test_peak_durations_are_path_keys_or_one_attribute(store, tmp_path: Path, keys, attributes, match) -> None:
    store_root, seeded = store
    recipe = _fixed_quota()
    _put_recipe(seeded, f"{RUNS}/recipe", recipe)
    _two_duration_tables(seeded, recipe, "keys")
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
              "peaks": {key: _relative(f"{RUNS}/keys/24h_peaks.csv") for key in keys}}
    with pytest.raises(PluginError, match=match) as raised:
        _run(_payload(inputs, {**GRID, "peak_units": {"J1/FLOW": "cfs"}, **attributes}, "keys"), store_root,
             tmp_path / "work-keys")
    assert raised.value.exit_code == 2


def test_a_peak_header_that_is_no_dss_pathname_is_an_input_error(store, tmp_path: Path) -> None:
    # The header is checked before its unit is looked up: a column that is no pathname is a bad table (exit 3), not
    # a missing unit.
    store_root, seeded = store
    with pytest.raises(InputError, match="not a DSS pathname") as raised:
        _peaks_run(store_root, seeded, tmp_path, "FLOW", {"peak_units": {}}, "header")
    assert raised.value.exit_code == 3


def test_a_peaks_run_without_peak_units_is_refused(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="peak_units") as raised:
        _peaks_run(store_root, seeded, tmp_path, "//J1/FLOW//1Hour/RUN:SST/", {}, "nounits")
    assert raised.value.exit_code == 2


def test_a_peak_row_that_is_absent_is_a_failed_event() -> None:
    recipe = _fixed_quota()
    numbers = np.asarray(recipe.events()["event_index"]) + 1
    routed = np.flatnonzero(np.asarray(recipe.events()["status"]) == 0)
    rows = {int(numbers[i]): 2.0 for i in routed[1:]}
    table = _peaks.PeakTable(("//J1/FLOW//1Hour/RUN:SST/",), {n: np.array([v]) for n, v in rows.items()})
    responses = _peaks.responses_from_peak_tables(recipe, {"24": table}, numbers,
                                                  units={"//J1/FLOW//1Hour/RUN:SST/": "cfs"}, model_identity="hms",
                                                  generator_version=__version__)
    status = np.asarray(responses.table.columns["status"])
    assert status[routed[0]] == 2 and bool(np.all(status[routed[1:]] == 0))
    assert responses.metadata.targets["J1/FLOW@24"] == {"units": "cfs", "harvest": "max-24-step-mean"}


@pytest.mark.parametrize(("text", "match"), [
    ("event,//A/B/C//E/F/\n1,2.0,\n", "header"),
    ("eventNumber,//A/B/C//E/F/\n1,2.0,3.0,\n", "fields"),
    ("eventNumber,//A/B/C//E/F/\n1,2.0,\n1,3.0,\n", "twice"),
    ("eventNumber,//A/B/C//E/F/\nx,2.0,\n", "event number"),
])
def test_malformed_peak_tables_are_input_errors(tmp_path: Path, text: str, match: str) -> None:
    path = tmp_path / "peaks.csv"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(InputError, match=match):
        _peaks.read_peak_table(path)


def test_a_peak_column_that_is_no_dss_pathname_is_refused() -> None:
    with pytest.raises(ValueError, match="DSS pathname"):
        _peaks.peak_target_id("Outflow", "24")
    assert _peaks.peak_target_id("//WEBSTER/FLOW//1Hour/RUN:X/", "72") == "WEBSTER/FLOW@72"


# -- refusals ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("attributes", "match"), [
    ({"measure": "stratified-annual", "normalization": "self-normalized"}, "normalization"),
    ({"measure": "poisson-events", "plotting_positions": "hazen"}, "plotting_positions"),
    ({"erl_years": "30", "erl_provenance": "x"}, "beta-erl"),
    ({"uncertainty_method": "beta-erl", "erl_years": "30"}, "erl_provenance"),
    ({"uncertainty_method": "beta-erl", "erl_provenance": "x"}, "give erl_years"),
    ({"uncertainty_method": "beta-erl", "beta_rate": "7.25"}, "'beta_rate' was unexpected"),
    ({"uncertainty_method": "beta-erl", "beta_hit_fraction": "0.5"}, "'beta_hit_fraction' was unexpected"),
    ({"uncertainty_method": "beta-erl", "beta_saturation": "50"}, "'beta_saturation' was unexpected"),
])
def test_precheck_refusals_exit_2(store, tmp_path: Path, attributes: dict, match: str) -> None:
    store_root, seeded = store
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
              "responses": {"default": _relative(f"{RUNS}/responses.parquet")}}
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(_payload(inputs, attributes), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_input_layout_refusals(store, tmp_path: Path) -> None:
    store_root, seeded = store
    recipe = _fixed_quota()
    _put_recipe(seeded, f"{RUNS}/recipe", recipe)
    _put_responses(seeded, f"{RUNS}/responses.parquet", _responses(recipe))
    no_responses = {"recipe": {"default": _relative(f"{RUNS}/recipe")}}
    with pytest.raises(ConfigurationError, match="exactly one responses input"):
        _run(_payload(no_responses, {}), store_root, tmp_path / "work-1")
    per_event_without_counts = {"recipe": {"default": _relative(f"{RUNS}/recipe")},
                                "event_responses": {"default": _relative(f"{RUNS}/r/{{event_number}}")}}
    with pytest.raises(ConfigurationError, match="events_per_realization"):
        _run(_payload(per_event_without_counts, {}), store_root, tmp_path / "work-2")


def test_iid_recipes_need_the_poisson_year_counts(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(InputError, match="poisson_year_counts") as raised:
        _whole_run(store_root, seeded, tmp_path, _iid(), dict(GRID))
    assert raised.value.exit_code == 3
    other_root = tmp_path / "other"
    with pytest.raises(InputError, match="sums to"):
        _whole_run(other_root, seed_store(other_root), tmp_path, _iid(), dict(GRID), counts=[1, 2], name="short")


def test_beta_refuses_a_full_uncertainty_run(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="single pass"):
        _whole_run(store_root, seeded, tmp_path, _fixed_quota("FullUncertainty", 2),
                   {**GRID, "uncertainty_method": "beta-erl", "erl_years": "30", "erl_provenance": "x"})


def test_sample_payload_runs_on_the_fixture(store, tmp_path: Path) -> None:
    store_root, seeded = store
    recipe = _fixed_quota()
    _put_recipe(seeded, f"{OUTPUT}/recipes/point-estimate", recipe)
    _put_responses(seeded, f"{OUTPUT}/responses/point-estimate.responses.parquet", _responses(recipe))
    outcome, = _run(payload_document("assemble-frequency"), store_root, tmp_path / "work")
    assert outcome.status == "computed"
    written = sorted(p.name for p in (seeded / OUTPUT / "frequency-curves").iterdir())
    assert "frequency.curves.parquet" in written and "frequency.diagnostics.json" in written
    shutil.rmtree(seeded / OUTPUT / "frequency-curves")


def test_documented_results_contract_is_the_engine_version() -> None:
    """The schema, guide and contract docs name the results contract version the engine writes."""
    from stochastics.postprocess.results import RESULTS_VERSION

    root = Path(__file__).resolve().parent.parent
    texts = {
        "schema": (root / "src/stochastics_plugin/schemas/assemble-frequency.schema.json").read_text(encoding="utf-8"),
        "guide": (root / "docs/guide/assemble-frequency.md").read_text(encoding="utf-8"),
        "contract": (root / "docs/design/assemble-frequency-input-contract.md").read_text(encoding="utf-8"),
        "runtime": (root / "docs/runtime-reference.md").read_text(encoding="utf-8"),
    }
    for name, text in texts.items():
        versions = set(re.findall(r"results contract (\d+\.\d+)", text))
        assert versions == {RESULTS_VERSION}, (name, versions)



# -- per-target peak units ------------------------------------------------------------------------------------------

DUWAMISH = ("//S_LOC09/PRECIP-INC//1Hour/RUN:SST/", "//S_LOC10/PRECIP-INC//1Hour/RUN:SST/",
            "//S_LOC11/PRECIP-INC//1Hour/RUN:SST/")
"""Three Duwamish sub-basin columns: HEC-HMS returns S_LOC10 in MM and the others in IN."""


def test_each_peak_column_takes_its_own_unit() -> None:
    units = _peaks.target_units(DUWAMISH, {"S_LOC10/PRECIP-INC": "MM", "//S_LOC09/PRECIP-INC//1Hour/RUN:SST/": "IN",
                                           "S_LOC11/PRECIP-INC": "IN"})
    assert units == {DUWAMISH[0]: "IN", DUWAMISH[1]: "MM", DUWAMISH[2]: "IN"}
    recipe = _fixed_quota()
    numbers = np.asarray(recipe.events()["event_index"]) + 1
    table = _peaks.PeakTable(DUWAMISH, {int(n): np.array([1.0, 25.4, 1.0]) for n in numbers})
    responses = _peaks.responses_from_peak_tables(recipe, {"72": table}, numbers, units=units, model_identity="hms",
                                                  generator_version=__version__)
    assert responses.metadata.targets["S_LOC10/PRECIP-INC@72"]["units"] == "MM"
    assert responses.metadata.targets["S_LOC09/PRECIP-INC@72"]["units"] == "IN"


def test_one_location_at_two_durations_takes_one_unit() -> None:
    pathname = "//J1/FLOW//1Hour/RUN:SST/"
    units = _peaks.target_units([pathname, pathname], {" J1/FLOW ": "cfs"})  # a key's stray spaces are ignored
    assert units == {pathname: "cfs"}
    recipe = _fixed_quota()
    numbers = np.asarray(recipe.events()["event_index"]) + 1
    table = _peaks.PeakTable((pathname,), {int(n): np.array([1.0]) for n in numbers})
    responses = _peaks.responses_from_peak_tables(recipe, {"24": table, "72": table}, numbers, units=units,
                                                  model_identity="hms", generator_version=__version__)
    assert {name: row["units"] for name, row in responses.metadata.targets.items()} == {
        "J1/FLOW@24": "cfs", "J1/FLOW@72": "cfs"}


def test_a_peak_column_without_a_unit_is_refused() -> None:
    with pytest.raises(ConfigurationError, match="S_LOC10"):
        _peaks.target_units(DUWAMISH, {"S_LOC09/PRECIP-INC": "IN", "S_LOC11/PRECIP-INC": "IN"})


@pytest.mark.parametrize("units", ["IN", "", {"S_LOC09/PRECIP-INC": ""}, {"S_LOC09/PRECIP-INC": 3}])
def test_a_table_wide_or_empty_unit_is_refused(units) -> None:
    # hms-runner's peak table carries no units and one table can mix them, so no unit is assumed for a whole table.
    with pytest.raises(ConfigurationError, match="peak_units"):
        _peaks.target_units(DUWAMISH, units)


def test_two_names_for_one_column_must_agree() -> None:
    with pytest.raises(ConfigurationError, match="S_LOC10"):
        _peaks.target_units(DUWAMISH, {"S_LOC10/PRECIP-INC": "MM", DUWAMISH[1]: "IN", "S_LOC09/PRECIP-INC": "IN",
                                       "S_LOC11/PRECIP-INC": "IN"})
    with pytest.raises(ConfigurationError, match="names no peak column"):
        _peaks.target_units(DUWAMISH, {"S_LOC09/PRECIP-INC": "IN", "S_LOC10/PRECIP-INC": "MM",
                                       "S_LOC11/PRECIP-INC": "IN", "S_LOC99/PRECIP-INC": "IN"})


# -- realization curves -------------------------------------------------------------------------------------------

def test_a_full_uncertainty_run_writes_its_realization_curves(store, tmp_path: Path) -> None:
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.traces import write_realization_curves

    store_root, seeded = store
    recipe = _fixed_quota("FullUncertainty", 3)
    attributes = {**GRID, "realization_curves": "true", "band_percentiles": [0.05, 0.95]}
    _, out, _ = _whole_run(store_root, seeded, tmp_path, recipe, attributes, name="traces")
    from stochastics.postprocess import measures

    curve = assemble(_table(recipe), measures.StratifiedAnnual(), level_nodes=12, aep_nodes=10,
                     band_percentiles=[0.05, 0.95])
    expected = write_realization_curves(tmp_path / "expected", curve)
    for path in expected:
        assert (out / path.name.replace("expected", "frequency")).read_bytes() == path.read_bytes(), path.name
    diagnostics = json.loads((out / "frequency.diagnostics.json").read_text(encoding="utf-8"))
    assert diagnostics["realization_curves"] == {"artifact": "frequency.realizations.parquet",
                                                 "band_percentiles": [0.05, 0.95]}


def test_bands_without_realization_curves_are_refused(store, tmp_path: Path) -> None:
    # The bands are written only into the realization curves: without them they would be computed and dropped.
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="band_percentiles") as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota("FullUncertainty", 3),
                   {**GRID, "band_percentiles": [0.05, 0.95]}, name="bands")
    assert raised.value.exit_code == 2


@pytest.mark.parametrize("attributes", [{"realization_curves": "true"}, {"band_percentiles": [0.05, 0.95]}])
def test_realization_curves_and_bands_need_a_full_uncertainty_run(store, tmp_path: Path, attributes) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="FullUncertainty") as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, **attributes}, name="single")
    assert raised.value.exit_code == 2


# -- single-quantile recipes: the response distribution ---------------------------------------------------------

def _single_quantile() -> Any:
    """A PointEstimate single-quantile recipe at AEP 1e-2: 100 events of one realization (one sub-basin)."""
    from pynumerics.distributions import GeneralizedExtremeValue
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.patterns import PreparedStormPatterns
    from stochastics.recipe import ForcingUnitTable, GridDeclaration
    from stochastics.recipe.single_quantile import generate_rainfall_single_quantile

    grid = GridDeclaration(1.0, 4, 2.0)
    units = ForcingUnitTable({"unit_id": ["upper"], "name": ["Upper"], "kind": ["subbasin"], "area": [10.0],
                              "area_fraction": [1.0], "geometry": [None], "crs": [None], "declared_order": [0]})
    data = PreparedStormPatterns(grid, units, [[[1.0, 1.0, 0.0, 0.0]], [[0.5, 1.5, 0.5, 0.0]]],
                                 pattern_keys=["a", "b"], weights=[1.0, 2.0], eligible_months=[[True] * 12] * 2)
    curve = FrequencyCurve.from_distribution(GeneralizedExtremeValue(2.2, 0.5, -0.1), "PrecipitationDepth",
                                             "USCustomary", 2.0, "BasinAverage")
    return generate_rainfall_single_quantile(curve=curve, aep=1e-2, realizations=100, patterns=data.summary,
                                             grid=data.grid, master_seed=4242, mode="PointEstimate")


def test_a_single_quantile_run_writes_its_response_distribution(store, tmp_path: Path) -> None:
    from stochastics.postprocess.distribution import summarize_single_quantile

    store_root, seeded = store
    recipe = _single_quantile()
    values = np.linspace(10.0, 50.0, recipe.events().rows)
    responses = _responses(recipe, values)
    _put_recipe(seeded, f"{RUNS}/recipe-sq", recipe)
    _put_responses(seeded, f"{RUNS}/responses-sq.parquet", responses)
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe-sq")},
              "responses": {"default": _relative(f"{RUNS}/responses-sq.parquet")}}
    _run(_payload(inputs, {"distribution_percentiles": [10, 50, 90]}, "sq"), store_root, tmp_path / "work-sq")
    out = seeded / RUNS / "sq"
    written = json.loads((out / "frequency.distribution.json").read_text(encoding="utf-8"))
    expected = summarize_single_quantile(recipe, responses, percentiles=[10.0, 50.0, 90.0])
    assert written == {name: record.to_dict() for name, record in expected.items()}
    assert list(written) == ["magnitude", TARGET]
    assert not (out / "frequency.curves.parquet").exists()  # a single quantile has no frequency curve
    diagnostics = json.loads((out / "frequency.diagnostics.json").read_text(encoding="utf-8"))
    assert diagnostics["design"] == "rainfall-single-quantile"
    assert diagnostics["distribution"] == "frequency.distribution.json" and diagnostics["events"]["events"] == 100


@pytest.mark.parametrize("attributes", [{"uncertainty_method": "beta-erl"}, {"events_table": "true"},
                                        {"realization_curves": "true"}])
def test_a_single_quantile_run_refuses_the_curve_products(store, tmp_path: Path, attributes) -> None:
    store_root, seeded = store
    recipe = _single_quantile()
    _put_recipe(seeded, f"{RUNS}/recipe-sq", recipe)
    _put_responses(seeded, f"{RUNS}/responses-sq.parquet", _responses(recipe, np.ones(recipe.events().rows)))
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe-sq")},
              "responses": {"default": _relative(f"{RUNS}/responses-sq.parquet")}}
    with pytest.raises(ConfigurationError, match="single-quantile") as raised:
        _run(_payload(inputs, attributes, "sq-refused"), store_root, tmp_path / "work-sq-refused")
    assert raised.value.exit_code == 2


def test_distribution_percentiles_belong_to_a_single_quantile_run(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="distribution_percentiles") as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, "distribution_percentiles": [50]})
    assert raised.value.exit_code == 2


# -- the events table -----------------------------------------------------------------------------------------------

def test_the_events_table_is_the_joined_event_table_one_row_per_event_and_target(store, tmp_path: Path) -> None:
    import pyarrow.parquet as pq

    store_root, seeded = store
    recipe = _fixed_quota()
    _, out, _ = _whole_run(store_root, seeded, tmp_path, recipe, {**GRID, "events_table": "true"}, name="events")
    table = _table(recipe)
    written = pq.read_table(out / "frequency.events.parquet")
    assert written.schema.metadata[b"contract"] == b"stochastics-plugin.assemble-frequency.events"
    assert written.schema.names == ["event_index", "realization_id", "stratum_id", "year_id", "weight", "channel",
                                    "target", "value"]
    assert written.num_rows == table.rows * len(table.targets)
    first = written.slice(0, table.rows)
    assert np.asarray(first["event_index"]).tobytes() == np.asarray(table.event_index, dtype=np.int64).tobytes()
    assert np.asarray(first["weight"]).tobytes() == np.asarray(table.weight, dtype=np.float64).tobytes()
    assert set(first["target"].to_pylist()) == {table.targets[0]}
    assert np.asarray(first["channel"]).tobytes() == np.asarray(table.channel[:, 0], dtype=np.int64).tobytes()
    assert np.array_equal(np.asarray(first["value"]), np.asarray(table.values[:, 0], dtype=np.float64), equal_nan=True)
    assert (out / "frequency.events.csv").exists()
    diagnostics = json.loads((out / "frequency.diagnostics.json").read_text(encoding="utf-8"))
    assert diagnostics["events_table"] == "frequency.events.parquet"


def test_the_events_table_is_written_only_when_asked(store, tmp_path: Path) -> None:
    store_root, seeded = store
    _, out, _ = _whole_run(store_root, seeded, tmp_path, _fixed_quota(), dict(GRID), name="noevents")
    assert not (out / "frequency.events.parquet").exists()


# -- routing views ------------------------------------------------------------------------------------------------

def test_the_routing_view_of_an_importance_recipe_is_refused_naming_the_recipe(store, tmp_path: Path) -> None:
    # The routing view holds the recipe's events under uniform weights (design sst-uniform), the view the model
    # routes; its curves read as uniform would be the importance run's events unweighted (session 2's stage-2 smoke:
    # 70 to 80 % high, |z| up to 28). The curves read the recipe's weights, so the recipe is the input to give.
    from stochastics.recipe.importance import routing_recipe

    store_root, seeded = store
    recipe = _site_mixture()
    routed = routing_recipe(recipe)
    assert routed.manifest.design == "sst-uniform"
    with pytest.raises(ConfigurationError, match=recipe.manifest.fingerprint) as raised:
        _whole_run(store_root, seeded, tmp_path, routed, dict(GRID), name="routed")
    assert raised.value.exit_code == 2
    assert "routing view" in str(raised.value) and "sst-site-mixture" in str(raised.value)


def test_a_parametric_routing_view_is_refused_for_its_own_reason() -> None:
    # The cell-laid parametric recipe's view keeps the weights and re-lays the years: the message says so.
    from types import SimpleNamespace

    from stochastics_plugin.actions.assemble_frequency import _refuse_routing_view

    view = SimpleNamespace(manifest=SimpleNamespace(design="sst-parametric", configuration={"importance": {
        "design": {"type": "ParametricTranspositionDesign"}, "recipe_fingerprint": "f" * 64}}))
    with pytest.raises(ConfigurationError, match="sst-parametric recipe f{64}: it keeps the events' weights"):
        _refuse_routing_view(view)


def test_the_importance_recipe_itself_is_assembled(store, tmp_path: Path) -> None:
    store_root, seeded = store
    outcome, out, _ = _whole_run(store_root, seeded, tmp_path, _site_mixture(), dict(GRID), name="importance")
    assert (out / "frequency.curves.parquet").exists() and outcome.summary["events"] == 40


def test_self_normalized_stratum_weights_take_the_linearized_ratio_error(store, tmp_path: Path) -> None:
    # A site-mixture recipe's rows in one stratum carry unequal importance ratios: the binomial form of equal weights
    # reads its error as a naive run's (session 2's stage-2 smoke: SE / AEP 0.29, 0.70, 0.99 at 0.1, 0.02, 0.01, the
    # 100-year binomial value, on the importance run). The rows are self-normalized to the stratum mass, so each
    # stratum is a ratio estimate read by its linearized variance.
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble

    store_root, seeded = store
    recipe = _site_mixture()
    weights = np.asarray(recipe.events()["weight"], dtype=np.float64)
    assert weights.max() > 1.5 * weights.min()
    _, out, sha = _whole_run(store_root, seeded, tmp_path, recipe, dict(GRID), name="importance")
    table = _table(recipe)
    assert table.normalization == "self-normalized-within-stratum"
    weighted = assemble(table, measures.StratifiedAnnual(weighted_errors="self-normalized"), level_nodes=12,
                        aep_nodes=10)
    unnormalized = assemble(table, measures.StratifiedAnnual(weighted_errors=True), level_nodes=12, aep_nodes=10)
    assert not np.allclose(weighted.realizations[0][0].standard_error,
                           unnormalized.realizations[0][0].standard_error)
    binomial = assemble(table, measures.StratifiedAnnual(), level_nodes=12, aep_nodes=10)
    assert not np.allclose(weighted.realizations[0][0].standard_error, binomial.realizations[0][0].standard_error)
    _same_files(out, _expected(tmp_path, "frequency", weighted, table, sha))


def test_equal_weights_in_every_stratum_keep_the_binomial_error() -> None:
    from stochastics_plugin.actions.assemble_frequency import _measure

    attributes = {"measure": "auto", "normalization": "ordinary", "missing_event_policy": "renormalize_within_bin",
                  "log_levels": False}
    assert _measure(attributes, _table(_fixed_quota())).weighted_errors is False
    assert _measure(attributes, _table(_site_mixture())).weighted_errors == "self-normalized"
    parent = _table(_parent("fixed-quota-event"))
    assert parent.normalization == "unnormalized"
    assert _measure(attributes, parent).weighted_errors != "self-normalized"


# -- the comparison against a reference run -------------------------------------------------------------------------

def _with_reference(store_root: Path, seeded: Path, tmp_path: Path, recipe: Any, attributes: dict[str, Any],
                    reference_key: str, name: str):
    _put_recipe(seeded, f"{RUNS}/recipe-{name}", recipe)
    _put_responses(seeded, f"{RUNS}/responses-{name}.parquet", _responses(recipe))
    inputs = {"recipe": {"default": _relative(f"{RUNS}/recipe-{name}")},
              "responses": {"default": _relative(f"{RUNS}/responses-{name}.parquet")},
              "reference_curves": {"default": _relative(reference_key)}}
    return _run(_payload(inputs, attributes, name), store_root, tmp_path / f"work-{name}")


def test_the_comparison_against_a_reference_run_is_written_with_its_summary(store, tmp_path: Path) -> None:
    from stochastics.postprocess.compare import compare_curves, read_curve_comparison

    store_root, seeded = store
    recipe = _fixed_quota()
    _whole_run(store_root, seeded, tmp_path, recipe, dict(GRID), name="naive")
    reference = f"{RUNS}/naive/frequency.curves.parquet"
    _with_reference(store_root, seeded, tmp_path, recipe,
                    {**GRID, "comparison_reference_relative_error_limit": "0.4", "comparison_z_limit": "2.5"},
                    reference,
                    "importance")
    out = seeded / RUNS / "importance"
    written = read_curve_comparison(out / "frequency.comparison.parquet")
    expected = compare_curves(out / "frequency.curves.parquet", seeded / reference, max_reference_relative_se=0.4,
                              z_limit=2.5)
    for column in written.table.schema.names:
        assert np.asarray(written.table[column].to_pylist()).tobytes() == np.asarray(
            expected.table[column].to_pylist()).tobytes(), column
    assert (out / "frequency.comparison.csv").exists()
    diagnostics = json.loads((out / "frequency.diagnostics.json").read_text(encoding="utf-8"))
    comparison = diagnostics["comparison"]
    assert comparison["artifact"] == "frequency.comparison.parquet"
    assert comparison["max_reference_relative_se"] == 0.4 and comparison["z_limit"] == 2.5
    assert set(comparison["summary"]) == set(expected.summary())


def test_a_comparison_with_no_supported_node_writes_nulls(store, tmp_path: Path) -> None:
    # No reference node meets a relative standard error of 1e-12: the summary's statistics are NaN, written as null.
    store_root, seeded = store
    recipe = _fixed_quota()
    _whole_run(store_root, seeded, tmp_path, recipe, dict(GRID), name="naive")
    unsupported = {**GRID, "comparison_reference_relative_error_limit": "1e-12"}
    _with_reference(store_root, seeded, tmp_path, recipe, unsupported,
                    f"{RUNS}/naive/frequency.curves.parquet", "unsupported")
    text = (seeded / RUNS / "unsupported" / "frequency.diagnostics.json").read_text(encoding="utf-8")
    assert "NaN" not in text
    for row in json.loads(text)["comparison"]["summary"].values():
        assert row["supported_nodes"] == 0 and row["max_abs_z"] is None


def test_comparison_settings_without_a_reference_are_refused(store, tmp_path: Path) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match="reference_curves") as raised:
        _whole_run(store_root, seeded, tmp_path, _fixed_quota(), {**GRID, "comparison_z_limit": "2"})
    assert raised.value.exit_code == 2


def test_a_full_uncertainty_run_cannot_be_compared(store, tmp_path: Path) -> None:
    store_root, seeded = store
    _whole_run(store_root, seeded, tmp_path, _fixed_quota(), dict(GRID), name="naive")
    with pytest.raises(ConfigurationError, match="FullUncertainty") as raised:
        _with_reference(store_root, seeded, tmp_path, _fixed_quota("FullUncertainty", 3), dict(GRID),
                        f"{RUNS}/naive/frequency.curves.parquet", "full")
    assert raised.value.exit_code == 2


def test_an_unreadable_reference_is_an_input_error(store, tmp_path: Path) -> None:
    store_root, seeded = store
    (seeded / RUNS).mkdir(parents=True, exist_ok=True)
    (seeded / RUNS / "garbage.curves.parquet").write_bytes(b"not parquet")
    with pytest.raises(InputError, match="reference_curves") as raised:
        _with_reference(store_root, seeded, tmp_path, _fixed_quota(), dict(GRID), f"{RUNS}/garbage.curves.parquet",
                        "bad")
    assert raised.value.exit_code == 3
