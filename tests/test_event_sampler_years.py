"""The event samplers over synthetic years: Poisson years Stochastics draws.

``sample-events`` with ``synthetic_years`` lays an IID run's events over Poisson years (``generate_sst_iid`` and
``generate_sst_parent_events`` with ``years``), so ``assemble-frequency`` reads the recipe's own years. Each recipe
and artifact is compared with the same Stochastics calls made directly on the committed six-storm fixture; the
refusals exit 2.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from stochastics_plugin.errors import ConfigurationError
from tests.conftest import seed_store
from tests.test_assemble_frequency import (
    GRID,
    _expected,
    _responses,
    _same_files,
    _whole_run,
)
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

@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_store(store_root)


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


@pytest.mark.parametrize(("attributes", "per_event", "match"), [
    ({"transposition_generator": "iid-events", "event_sampler": SAMPLER}, False, "neither"),
    ({"transposition_generator": "iid-events", "event_sampler": SAMPLER, "event_count": "4",
      "synthetic_years": "4"}, False, "exactly one"),
    ({"transposition_generator": "parent-events", "event_sampler": PARAMETRIC_SAMPLER, "synthetic_years": "6",
      "parent_strata": {"magnitude": MAGNITUDE, "weight_scope": "fixed-quota-event"}}, False, "equal counts"),
])
def test_synthetic_years_refusals_exit_2(store, tmp_path: Path, attributes: dict, per_event: bool,
                                         match: str) -> None:
    store_root, _ = store
    with pytest.raises(ConfigurationError, match=match) as raised:
        _sample_run(_sample_payload(attributes), store_root, tmp_path / "work")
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
