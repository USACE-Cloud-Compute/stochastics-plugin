"""The event samplers over synthetic years: Poisson years Stochastics draws, and the cloud-compute fan-in.

``sample-events`` with ``synthetic_years`` lays an IID run's events over Poisson years (``generate_sst_iid`` and
``generate_sst_parent_events`` with ``years``) and gives every CC event its position (``cc_event``), so
``assemble-frequency`` reads the recipe's own years and fans a cloud-compute run of the event samplers in
(``stochastics.postprocess.cc_events``). Each recipe and artifact is compared with the same Stochastics calls made
directly on the committed six-storm fixture; the refusals exit 2.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import OUTPUT, seed_store
from tests.test_assemble_frequency import (
    GRID,
    RUNS,
    _expected,
    _put_recipe,
    _put_responses,
    _relative,
    _responses,
    _same_files,
    _whole_run,
)
from tests.test_assemble_frequency import _payload as _fan_in_payload
from tests.test_assemble_frequency import _run as _fan_in_run
from tests.test_sst_generators import (
    MAGNITUDE,
    PARAMETRIC_SAMPLER,
    SAMPLER,
    _event_sampler,
    _grid,
    _parent_sampler,
    _same,
)
from tests.test_sst_generators import _payload as _sample_payload
from tests.test_sst_generators import _recipe as _sampled
from tests.test_sst_generators import _run as _sample_run

pytestmark = pytest.mark.engine

RUN_SEED = 2**35 + 11
"""The run seed of the cloud-compute runs (a high part, so the folded stream name is exercised)."""


@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_store(store_root)


def _seeds_json(store: Path, count: int) -> list[dict[str, int]]:
    """Write a seeds.json of ``count`` CC events (numbered from 0) and return the plugin's entries."""
    entries = [{"event_seed": 7_000_003 * (n + 1), "block_seed": 5, "realization_seed": 4242} for n in range(count)]
    document = [{"seeds": {"stochastics-plugin": entry}} for entry in entries]
    (store / OUTPUT / "seeds.json").write_text(json.dumps(document), encoding="utf-8")
    return entries


# -- sample-events -----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["iid", "parent-iid", "annual", "parent-annual"])
def test_synthetic_years_write_the_engines_recipe(store, tmp_path: Path, kind: str) -> None:
    from stochastics.recipe import sst

    store_root, seeded = store
    attributes, engine = {"synthetic_years": "9"}, None
    if kind == "iid":
        attributes.update(transposition_generator="iid-events", event_sampler=SAMPLER)
        engine = sst.generate_sst_iid(_event_sampler(SAMPLER), grid=_grid(), master_seed=4242, years=9)
    elif kind == "annual":
        attributes.update(transposition_generator="annual-maxima", event_sampler=PARAMETRIC_SAMPLER,
                          below_threshold="zero-event")
        engine = sst.generate_sst_annual_maxima(_event_sampler(PARAMETRIC_SAMPLER), below_threshold="zero-event",
                                                grid=_grid(), master_seed=4242, years=9)
    else:
        scope = "iid-event" if kind == "parent-iid" else "annual-maximum"
        attributes.update(transposition_generator="parent-events", event_sampler=PARAMETRIC_SAMPLER,
                          parent_strata={"magnitude": MAGNITUDE, "weight_scope": scope})
        size = {"years": 9} if scope == "iid-event" else {"events": 9}
        engine = sst.generate_sst_parent_events(_parent_sampler(), weight_scope=scope, grid=_grid(),
                                                master_seed=4242, **size)
    _sample_run(_sample_payload(attributes), store_root, tmp_path / "work")
    ours = _sampled(seeded)
    _same(ours, engine)
    assert ours.fingerprint == engine.fingerprint
    if kind in ("iid", "parent-iid"):
        assert ours.manifest.counts.synthetic_years == 9
        assert int(ours.events()["year_id"].max()) <= 8 and int(ours.events()["year_id"].min()) >= 0


@pytest.mark.parametrize("kind", ["iid", "annual"])
def test_a_cc_event_of_synthetic_years_carries_its_position(store, tmp_path: Path, kind: str) -> None:
    from stochastics.random import CloudComputeEvent, CloudComputeSeeds
    from stochastics.recipe import sst

    store_root, seeded = store
    entries = _seeds_json(seeded, 40)
    number = 3
    if kind == "iid":
        sampler = _event_sampler(SAMPLER)
        total = int(sst.poisson_year_counts(sampler, 2, run_seed=RUN_SEED).sum())
        attributes = {"transposition_generator": "iid-events", "event_sampler": SAMPLER, "synthetic_years": "2",
                      "run_seed": str(RUN_SEED), "event_number": str(number)}
        engine = sst.generate_sst_iid(sampler, grid=_grid(), cc_seeds=CloudComputeSeeds.from_seed_set(entries[number]),
                                      years=2, cc_event=CloudComputeEvent(number, total, run_seed=RUN_SEED))
    else:
        attributes = {"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER,
                      "below_threshold": "zero-event", "synthetic_years": "6", "event_number": str(number)}
        engine = sst.generate_sst_annual_maxima(_event_sampler(PARAMETRIC_SAMPLER), below_threshold="zero-event",
                                                grid=_grid(),
                                                cc_seeds=CloudComputeSeeds.from_seed_set(entries[number]),
                                                cc_event=CloudComputeEvent(number, 6))
    outcome, = _sample_run(_sample_payload(attributes, per_event=True), store_root, tmp_path / "work")
    ours = _sampled(seeded)
    assert ours.fingerprint == engine.fingerprint
    cc = ours.manifest.configuration["cc_event"]
    assert cc["event_index"] == number and outcome.summary["cc_event"]["event_index"] == number


@pytest.mark.parametrize(("attributes", "per_event", "match"), [
    ({"transposition_generator": "iid-events", "event_sampler": SAMPLER}, False, "neither"),
    ({"transposition_generator": "iid-events", "event_sampler": SAMPLER, "event_count": "4",
      "synthetic_years": "4"}, False, "exactly one"),
    ({"transposition_generator": "parent-events", "event_sampler": PARAMETRIC_SAMPLER, "synthetic_years": "6",
      "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "fixed-quota-event"}}, False, "equal counts"),
    ({"transposition_generator": "iid-events", "event_sampler": SAMPLER, "synthetic_years": "2",
      "event_number": "0"}, True, "give run_seed"),
    ({"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER, "below_threshold": "scale",
      "synthetic_years": "3", "event_number": "0", "run_seed": "5"}, True, "run_seed"),
    ({"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER, "below_threshold": "scale",
      "synthetic_years": "3", "event_number": "3"}, True, "outside the run"),
    ({"transposition_generator": "iid-events", "event_sampler": SAMPLER, "synthetic_years": "2",
      "run_seed": str(RUN_SEED), "event_number": "500"}, True, "outside the run"),
])
def test_synthetic_years_refusals_exit_2(store, tmp_path: Path, attributes: dict, per_event: bool,
                                         match: str) -> None:
    store_root, seeded = store
    _seeds_json(seeded, 40)
    with pytest.raises(ConfigurationError, match=match) as raised:
        _sample_run(_sample_payload(attributes, per_event=per_event), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


# -- assemble-frequency ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("normalization", ["ordinary", "self-normalized"])
def test_a_recipe_of_poisson_years_assembles_without_counts(store, tmp_path: Path, normalization: str) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.table import EventTable
    from stochastics.recipe.sst import generate_sst_iid

    store_root, seeded = store
    recipe = generate_sst_iid(_event_sampler(PARAMETRIC_SAMPLER), grid=_grid(), master_seed=13, years=40)
    outcome, ours, digest = _whole_run(store_root, seeded, tmp_path, recipe, {**GRID, "normalization": normalization})
    table = EventTable.from_recipe(recipe, _responses(recipe))
    curve = assemble(table, measures.PoissonEvents(normalization=normalization), level_nodes=12, aep_nodes=10)
    _same_files(ours, _expected(tmp_path / "expected", "frequency", curve, table, digest))
    assert outcome.summary["measure"] == "poisson-events"


def test_counts_beside_a_recipe_of_poisson_years_are_refused(store, tmp_path: Path) -> None:
    from stochastics.recipe.sst import generate_sst_iid

    store_root, seeded = store
    recipe = generate_sst_iid(_event_sampler(SAMPLER), grid=_grid(), master_seed=13, years=10)
    with pytest.raises(ConfigurationError, match="carries its 10 Poisson synthetic years") as raised:
        _whole_run(store_root, seeded, tmp_path, recipe, dict(GRID), counts=[1] * recipe.events().rows)
    assert raised.value.exit_code == 2


def _sampled_run(store_root: Path, seeded: Path, tmp_path: Path, attributes: dict[str, Any], count: int) -> list:
    """Every CC event's recipe through sample-events (``seeds-json``), placed as the fan-in reads them."""
    from stochastics.recipe.parquet import read_recipe

    recipes = []
    for number in range(count):
        document = _sample_payload({**attributes, "event_number": str(number)}, per_event=True,
                                   name=f"fan-in-src/{number}")
        _sample_run(document, store_root, tmp_path / f"work-{number}")
        recipe = read_recipe(seeded / OUTPUT / "recipes" / "fan-in-src" / str(number))
        _put_recipe(seeded, f"{RUNS}/events/{number}", recipe)
        recipes.append(recipe)
    return recipes


@pytest.mark.parametrize("kind", ["iid", "annual"])
def test_a_cloud_compute_run_of_the_event_samplers_fans_in(store, tmp_path: Path, kind: str) -> None:
    from stochastics.postprocess import measures
    from stochastics.postprocess.cc_events import assemble_cc_events, event_table_from_cc_events
    from stochastics.recipe.sst import poisson_year_counts

    store_root, seeded = store
    if kind == "iid":
        count = int(poisson_year_counts(_event_sampler(SAMPLER), 4, run_seed=RUN_SEED).sum())
        attributes = {"transposition_generator": "iid-events", "event_sampler": SAMPLER, "synthetic_years": "4",
                      "run_seed": str(RUN_SEED)}
        measure = measures.PoissonEvents()
    else:
        count = 5
        attributes = {"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER,
                      "below_threshold": "zero-event", "synthetic_years": str(count)}
        measure = measures.AnnualMaximum()
    _seeds_json(seeded, count)
    recipes = _sampled_run(store_root, seeded, tmp_path, attributes, count)
    missing = 1
    for number, recipe in enumerate(recipes):
        if number != missing:
            _put_responses(seeded, f"{RUNS}/responses/{number}.parquet", _responses(recipe))
    inputs = {"event_recipes": {"default": _relative(f"{RUNS}/events/{{event_number}}")},
              "event_responses": {"default": _relative(f"{RUNS}/responses/{{event_number}}.parquet")}}
    fan_in = {**GRID, "realization_count": "1", "events_per_realization": str(count), "first_event_number": "0"}
    outcome, = _fan_in_run(_fan_in_payload(inputs, fan_in, "cc"), store_root, tmp_path / "work-fan-in")

    pairs = [(r, None if n == missing else _responses(r)) for n, r in enumerate(recipes)]
    run = event_table_from_cc_events(pairs)
    curve = assemble_cc_events(run, measure, level_nodes=12, aep_nodes=10)
    from stochastics.postprocess.results import read_frequency_curves

    ours, _ = read_frequency_curves(seeded / RUNS / "cc" / "frequency.curves.parquet")
    rows = np.asarray(ours["axis"]) == "aep-at-level"
    assert np.asarray(ours["value"])[rows].tobytes() == curve.aep_at_level[0].tobytes()
    assert run.table.synthetic_years == (4 if kind == "iid" else count)
    diagnostics = json.loads((seeded / RUNS / "cc" / "frequency.diagnostics.json").read_text())
    assert diagnostics["events"]["missing_event_indices"] == [missing]
    assert diagnostics["measure"] == measure.name and outcome.summary["events"] == count


def test_cc_events_without_a_position_are_refused(store, tmp_path: Path) -> None:
    from stochastics.random import CloudComputeSeeds
    from stochastics.recipe.sst import generate_sst_iid

    store_root, seeded = store
    seeds = CloudComputeSeeds.from_seed_set({"event_seed": 5, "realization_seed": 7, "block_seed": 3})
    recipe = generate_sst_iid(_event_sampler(SAMPLER), grid=_grid(), cc_seeds=seeds)
    _put_recipe(seeded, f"{RUNS}/events/0", recipe)
    _put_responses(seeded, f"{RUNS}/responses/0.parquet", _responses(recipe))
    inputs = {"event_recipes": {"default": _relative(f"{RUNS}/events/{{event_number}}")},
              "event_responses": {"default": _relative(f"{RUNS}/responses/{{event_number}}.parquet")}}
    with pytest.raises(ConfigurationError, match="synthetic_years") as raised:
        _fan_in_run(_fan_in_payload(inputs, {"realization_count": "1", "events_per_realization": "1",
                                             "first_event_number": "0"}), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2
    (seeded / RUNS / "counts.json").write_text("[1]", encoding="utf-8")
    inputs["poisson_year_counts"] = {"default": _relative(f"{RUNS}/counts.json")}
    with pytest.raises(ConfigurationError, match="carry their own synthetic years"):
        _fan_in_run(_fan_in_payload(inputs, {"realization_count": "1", "events_per_realization": "1",
                                             "first_event_number": "0"}), store_root, tmp_path / "work-2")


def test_an_absent_event_of_an_event_sampler_run_is_an_input_error(store, tmp_path: Path) -> None:
    store_root, seeded = store
    attributes = {"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER,
                  "below_threshold": "zero-event", "synthetic_years": "3"}
    _seeds_json(seeded, 3)
    recipes = _sampled_run(store_root, seeded, tmp_path, attributes, 3)
    for number, recipe in enumerate(recipes):
        _put_responses(seeded, f"{RUNS}/responses/{number}.parquet", _responses(recipe))
    import shutil

    shutil.rmtree(seeded / RUNS / "events" / "2")
    inputs = {"event_recipes": {"default": _relative(f"{RUNS}/events/{{event_number}}")},
              "event_responses": {"default": _relative(f"{RUNS}/responses/{{event_number}}.parquet")}}
    with pytest.raises(InputError, match="re-run sample-events") as raised:
        _fan_in_run(_fan_in_payload(inputs, {**GRID, "realization_count": "1", "events_per_realization": "3",
                                             "first_event_number": "0"}), store_root, tmp_path / "work-fan-in")
    assert raised.value.exit_code == 3
