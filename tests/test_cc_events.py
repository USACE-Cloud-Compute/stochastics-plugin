"""Per-event seeding (``seed_source: seeds-json``) through sample-events and resample-catalog, and the fan-in helper.

Every per-event recipe is compared with the engine's own generator called with the same ``CloudComputeSeeds`` and
``CloudComputeEvent``: the plugin adds only the position (the offset formula of the Mode 2 input contract) and the
reading of ``seeds.json``. The fan-in helper (``stochastics_plugin.cc_runs.gather_cc_events``) enumerates the run's
event keys and hands the recipes to ``stochastics.postprocess.cc_events.event_table_from_cc_events``.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.cc_runs import (
    cc_event_numbers,
    cc_position,
    check_seed_generator_alignment,
    event_key,
    gather_cc_events,
)
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import FIXTURE, OUTPUT, payload_document, seed_store, write_payload

pytestmark = pytest.mark.engine

EVENTS = 10  # the six-storm payload: 2 strata x 5 events per stratum


def _seeds(count: int, events_per_realization: int, seed: int = 20261024) -> list[dict[str, Any]]:
    """A seeds.json array in seed-generator's layout (synthetic 63-bit seeds, one realization seed per block)."""
    rng = np.random.default_rng(seed)
    events = rng.integers(0, 2**63 - 1, size=count, dtype=np.int64)
    realizations = rng.integers(0, 2**63 - 1, size=count // events_per_realization + 1, dtype=np.int64)
    return [{"seeds": {"stochastics-plugin": {"event_seed": int(events[n]), "block_seed": 11,
                                              "realization_seed": int(realizations[n // events_per_realization])}}}
            for n in range(count)]


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _sst_event(number: int, **attributes: Any) -> dict[str, Any]:
    document = payload_document("sample-events-seeds")
    action = document["actions"][0]
    action["attributes"].update({"event_number": str(number), "first_event_number": "0", **attributes})
    action["outputs"] = [{"name": "recipe", "paths": {
        "default": f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/run/events/{number}"}, "data_paths": {},
        "store_name": "FFRD"}]
    document["outputs"] = []
    return document


@pytest.fixture
def sst_store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    store = seed_store(store_root)
    (store / OUTPUT / "seeds.json").write_text(json.dumps(_seeds(3 * EVENTS, EVENTS)), encoding="utf-8")
    return store_root, store


def _engine_sst(store: Path, number: int, realization_count: int = 1, mode: str = "PointEstimate",
                **options: Any) -> Any:
    """The engine's generator on the same binding, seeds and position."""
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.geometry.spatial import rasterize, valid_placements
    from stochastics.random import CloudComputeEvent, CloudComputeSeeds
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import TranspositionSamplingDesign
    from stochastics.transposition.kernels import ResponseKernels

    catalog, _, data_valid = load_blob(FIXTURE / "synthetic-six-storm.pyhcatlg")
    polygons = [read_geojson_polygon(FIXTURE / name, source_crs="TEST", target_crs=catalog.grid.crs)
                for name in ("watershed.geojson", "transposition-domain.geojson")]
    watershed, domain = (rasterize(polygon, catalog.grid) for polygon in polygons)
    region = valid_placements(watershed, domain.restrict(data_valid), coverage_tolerance=1e-12)
    kernels = ResponseKernels(catalog, watershed, region).prepare()
    entry = json.loads((store / OUTPUT / "seeds.json").read_text())[number]["seeds"]["stochastics-plugin"]
    return generate_sst_fixed_quota(
        TranspositionSamplingDesign.from_dict({"type": "UniformTranspositionDesign", "strata_count": 2}), catalog,
        kernels, grid=GridDeclaration(1.0, 5, 1.0, unit_system="Metric"), events_per_stratum=5, mode=mode,
        realizations=1, cc_seeds=CloudComputeSeeds.from_seed_set(entry),
        cc_event=CloudComputeEvent(number % EVENTS, EVENTS, number // EVENTS, realization_count), **options)


def test_each_cc_event_writes_the_engines_one_row_recipe(sst_store, tmp_path: Path) -> None:
    from stochastics.recipe.parquet import read_recipe

    store_root, store = sst_store
    for number in (0, 7):
        outcome, = _run(_sst_event(number), store_root, tmp_path / f"work-{number}")
        recipe = read_recipe(store / OUTPUT / "recipes" / "run" / "events" / str(number))
        engine = _engine_sst(store, number)
        assert recipe.manifest.fingerprint == engine.manifest.fingerprint
        assert recipe.manifest.seeds.stream_layout == "cc-per-event"
        assert recipe.manifest.counts.events_per_realization == 1
        cc = outcome.summary["cc_event"]
        assert (cc["event_index"], cc["event_count"], cc["stratum"]) == (number, EVENTS, number // 5)
        assert outcome.summary["cc_position"]["offset"] == number


def test_full_uncertainty_events_read_their_realization(sst_store, tmp_path: Path) -> None:
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.recipe.parquet import read_recipe

    store_root, store = sst_store
    number = 13  # realization 1, row 3
    _run(_sst_event(number, uncertainty_mode="FullUncertainty", realization_count="3",
                    catalog_uncertainty="year-block-bootstrap"), store_root, tmp_path / "work")
    recipe = read_recipe(store / OUTPUT / "recipes" / "run" / "events" / str(number))
    engine = _engine_sst(store, number, realization_count=3, mode="FullUncertainty",
                         catalog_uncertainty=StormCatalogSource())
    assert recipe.manifest.fingerprint == engine.manifest.fingerprint
    assert dict(recipe.manifest.configuration["cc_event"])["realization_index"] == 1


@pytest.mark.parametrize(("attributes", "match"), [
    ({"uncertainty_mode": "Predictive", "knowledge_group_count": "1"}, "Predictive"),
    ({"realization_count": "2"}, "one realization"),
    ({"event_number": "10"}, "outside the run"),
])
def test_per_event_refusals_exit_2(sst_store, tmp_path: Path, attributes: dict, match: str) -> None:
    with pytest.raises(ConfigurationError, match=match) as caught:
        _run(_sst_event(int(attributes.pop("event_number", "0")), **attributes), sst_store[0], tmp_path / "work")
    assert caught.value.exit_code == 2


def test_run_seed_belongs_to_seeds_json(tmp_path: Path) -> None:
    store_root = tmp_path / "stores"
    seed_store(store_root)
    document = payload_document("sample-events")
    document["actions"][0]["attributes"]["run_seed"] = "5"
    with pytest.raises(ConfigurationError, match="run_seed"):
        _run(document, store_root, tmp_path / "work")


def test_a_seeds_entry_without_block_seed_is_an_input_error(sst_store, tmp_path: Path) -> None:
    store_root, store = sst_store
    seeds = json.loads((store / OUTPUT / "seeds.json").read_text())
    del seeds[0]["seeds"]["stochastics-plugin"]["block_seed"]
    (store / OUTPUT / "seeds.json").write_text(json.dumps(seeds))
    with pytest.raises(InputError, match="block_seed") as caught:
        _run(_sst_event(0), store_root, tmp_path / "work")
    assert caught.value.exit_code == 3


def test_the_position_follows_the_offset_formula() -> None:
    position = cc_position(17, 1, 8, 3)
    assert (position.offset, position.realization_index, position.event_index) == (16, 2, 0)
    for number in (0, 25):
        with pytest.raises(ConfigurationError, match="outside the run"):
            cc_position(number, 1, 8, 3)


def test_seed_generator_alignment() -> None:
    # Numbered from 0: seed-generator's floor(n / E) is the plugin's realization for every event.
    assert all(check_seed_generator_alignment(cc_position(n, 0, 4, 3), 4, required=True)["aligned"]
               for n in range(12))
    # Numbered from 1: the last event of realization 0 (number 4) gets realization 1's seed.
    misaligned = cc_position(4, 1, 4, 3)
    assert check_seed_generator_alignment(misaligned, 4, required=False) == {"seed_generator_realization": 1,
                                                                             "aligned": False}
    with pytest.raises(ConfigurationError, match="realization seed of realization 1"):
        check_seed_generator_alignment(misaligned, 4, required=True)


def test_a_misaligned_full_uncertainty_event_is_refused(sst_store, tmp_path: Path) -> None:
    document = _sst_event(EVENTS, uncertainty_mode="FullUncertainty", realization_count="3", first_event_number="1",
                          catalog_uncertainty="year-block-bootstrap")
    with pytest.raises(ConfigurationError, match="seed-generator gave CC event 10"):
        _run(document, sst_store[0], tmp_path / "work")


def test_a_misaligned_run_refuses_every_event_together() -> None:
    # Numbered from 1 with E = 4: every event of the run is refused, not only those seed-generator misplaces.
    for number in range(1, 13):
        with pytest.raises(ConfigurationError, match="every event of this run is refused"):
            check_seed_generator_alignment(cc_position(number, 1, 4, 3), 4, required=True)
    # Numbered from 0 with seed-generator counting a different E: refused for every event too.
    for number in range(12):
        with pytest.raises(ConfigurationError, match="realization seed"):
            check_seed_generator_alignment(cc_position(number, 0, 4, 3), 6, required=True)


def test_a_misaligned_full_uncertainty_run_is_refused_before_any_input(tmp_path: Path) -> None:
    # Event 1 of a run numbered from 1 lies in seed-generator's realization 0, as in the plugin's; the run still
    # misplaces its event 10, so the payload is refused at validation, without a store.
    document = _sst_event(1, uncertainty_mode="FullUncertainty", realization_count="3", first_event_number="1",
                          catalog_uncertainty="year-block-bootstrap")
    path = write_payload(document, tmp_path)
    with pytest.raises(ConfigurationError, match="every event of this run is refused") as caught:
        cli.validate_payload(cli.load_payload_file(path))
    assert caught.value.exit_code == 2


def test_a_misaligned_resample_catalog_run_is_refused_before_any_input(tmp_path: Path) -> None:
    for number in (1, 2, EVENTS):
        document = _resample(number)
        document["actions"][0]["attributes"]["first_event_number"] = "1"
        path = write_payload(document, tmp_path, f"payload-{number}.json")
        with pytest.raises(ConfigurationError, match="every event of this run is refused"):
            cli.validate_payload(cli.load_payload_file(path))


def test_full_uncertainty_without_a_knowledge_source_reads_no_realization_seed(sst_store, tmp_path: Path) -> None:
    # Without catalog_uncertainty the realization seed is never read, so a run numbered from 1 is not refused.
    from stochastics.recipe.parquet import read_recipe

    store_root, store = sst_store
    document = _sst_event(EVENTS, uncertainty_mode="FullUncertainty", realization_count="3", first_event_number="1")
    outcome = _run(document, store_root, tmp_path / "work")[0]
    assert outcome.summary["seed_generator_alignment"] == {"seed_generator_realization": 1, "aligned": False}
    recipe = read_recipe(store / OUTPUT / "recipes" / "run" / "events" / str(EVENTS))
    assert recipe.manifest.configuration["cc_event"]["realization_index"] == 0


# -- resample-catalog --------------------------------------------------------------------------------------------


def _resample(number: int) -> dict[str, Any]:
    document = payload_document("resample-catalog")
    action = document["actions"][0]
    attributes = action["attributes"]
    attributes.pop("master_seed", None)
    attributes.update({"seed_source": "seeds-json", "event_number": str(number), "first_event_number": "0",
                       "events_per_realization": str(EVENTS), "realization_count": "3"})
    action["inputs"] = list(action.get("inputs", [])) + [{"name": "seeds", "paths": {
        "default": "{ATTR::scenario}/{ATTR::output_root}/seeds.json"}, "data_paths": {}, "store_name": "FFRD"}]
    for source in document["outputs"] + action.get("outputs", []):
        if source["name"] == "catalog_realizations":
            source["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/catalog-realizations/{number}"
    return document


def test_resample_catalog_draws_the_events_realization(sst_store, tmp_path: Path) -> None:
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.knowledge.outer_loop import KnowledgeConfig, realization_table
    from stochastics.random import CloudComputeEvent, CloudComputeSeeds
    from stochastics.recipe.sst import cc_knowledge_draws

    store_root, store = sst_store
    for number in (12, 17):  # two events of realization 1
        _run(_resample(number), store_root, tmp_path / f"work-{number}")
    first = store / OUTPUT / "catalog-realizations" / "12"
    second = store / OUTPUT / "catalog-realizations" / "17"
    assert (first / "realizations.parquet").read_bytes() == (second / "realizations.parquet").read_bytes()
    document = json.loads((first / "resample.json").read_text())
    assert document["stream_layout"] == "cc-per-event" and document["cc_event"]["realization_index"] == 1
    catalog, _, _ = load_blob(FIXTURE / "synthetic-six-storm.pyhcatlg")
    entry = json.loads((store / OUTPUT / "seeds.json").read_text())[12]["seeds"]["stochastics-plugin"]
    config = KnowledgeConfig(catalog_uncertainty=StormCatalogSource(), catalog=catalog,
                             lambda_basin=float(catalog.operative_arrival_rate), basin_hit_probability=1.0)
    draws = cc_knowledge_draws(config, CloudComputeSeeds.from_seed_set(entry), CloudComputeEvent(2, EVENTS, 1, 3))
    import pyarrow.parquet as pq
    from stochastics.recipe.parquet import arrow_table

    table = pq.read_table(first / "realizations.parquet")
    expected = arrow_table(realization_table(draws), {})
    assert table.column_names == expected.column_names
    for name in expected.column_names:
        assert table.column(name).to_pylist() == expected.column(name).to_pylist(), name
    assert document["lambda_basin"] == [float(v) for v in draws.lambda_basin]


def test_resample_catalog_needs_events_per_realization(sst_store, tmp_path: Path) -> None:
    document = _resample(3)
    del document["actions"][0]["attributes"]["events_per_realization"]
    with pytest.raises(ConfigurationError, match="events_per_realization"):
        _run(document, sst_store[0], tmp_path / "work")


# -- the fan-in helper -------------------------------------------------------------------------------------------


def _gather(store: Path, numbers: list[int], **options: Any):
    template = str(store / OUTPUT / "recipes" / "run" / "events" / "{event_number}")

    def recipe_of(number: int) -> Path | None:
        path = Path(event_key(template, number))
        return path if (path / "recipe.json").is_file() else None

    return gather_cc_events(numbers, 0, EVENTS, 1, recipe_of, lambda number: None, **options)


def test_the_fan_in_enumerates_the_run_and_rebuilds_an_absent_final_weight_event(sst_store, tmp_path: Path) -> None:
    store_root, store = sst_store
    numbers = cc_event_numbers(0, 1, EVENTS)
    assert numbers == list(range(EVENTS))
    for number in numbers:
        if number != 4:
            _run(_sst_event(number), store_root, tmp_path / f"work-{number}")
    gathered = _gather(store, numbers, job_statuses={2: "failed", 3: "SUCCEEDED"})
    assert gathered.absent_event_numbers == [4] and gathered.failed_events == [(0, 2)]
    assert len(gathered.missing_response_event_numbers) == EVENTS - 1
    run = gathered.table(targets=["peak_flow"])
    assert run.absent_event_indices == (4,) or list(run.absent_event_indices) == [4]
    weights = np.asarray(run.table.weight)
    engine = [_engine_sst(store, n).events()["weight"][0] for n in numbers if n != 4]
    assert np.array_equal(np.delete(weights, 4), np.asarray(engine))
    assert weights[4] == weights[3]  # the absent row's weight is its stratum's pi_s / E_s


def test_the_fan_in_lists_absent_events_it_cannot_rebuild(tmp_path: Path) -> None:
    from tests.test_mode2 import mode2_event_document, mode2_store

    store_root, store = mode2_store(tmp_path)
    for number in (0, 1, 3):
        _run(mode2_event_document(number, rule="importance_weighted"), store_root, tmp_path / f"work-{number}")
    template = str(store / "model-library/mode2-fixture/baseline/simulations/recipes/mode2-run/events/{event_number}")

    def recipe_of(number: int) -> Path | None:
        path = Path(event_key(template, number))
        return path if (path / "recipe.json").is_file() else None

    with pytest.raises(InputError, match="re-run sample-events for event numbers 2") as caught:
        gather_cc_events(range(4), 0, 4, 1, recipe_of, lambda number: None)
    assert caught.value.exit_code == 3


def test_event_key_templates_name_the_event() -> None:
    assert event_key("simulations/recipes/run/events/{event_number}", 7) == "simulations/recipes/run/events/7"
    with pytest.raises(ConfigurationError):
        event_key("simulations/recipes/run", 7)


def test_the_events_per_realization_come_from_the_engine(sst_store, tmp_path: Path, spy) -> None:
    calls = spy("stochastics.recipe.sst", "fixed_quota_events_per_realization")
    store_root, _ = sst_store
    outcome, = _run(_sst_event(3), store_root, tmp_path / "work")
    assert len(calls) == 1 and calls[0][0][3] == 5 and outcome.summary["cc_event"]["event_count"] == EVENTS
