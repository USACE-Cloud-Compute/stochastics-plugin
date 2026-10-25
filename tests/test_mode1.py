"""The volume-frequency (Mode 1) family and the secondary sources of sample-events, per their input contracts.

The fixture (``tests/fixtures/flows``) holds an average-flow curve, inflow hydrographs, a copula-linked
tributary's hydrographs and a tributary record. Every recipe the action writes is compared with
``generate_volume_frequency`` (and ``add_secondaries``, and for Mode 2 ``generate_rainfall_frequency``) called
directly on the same inputs; the refusals exit 2 (``docs/design/mode1-input-contract.md``,
``docs/design/secondaries-input-contract.md``).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import (
    FLOWS_FIXTURE,
    FLOWS_OUTPUT,
    MODE2_DATA,
    MODE2_OUTPUT,
    _seed_directory,
    payload_document,
    seed_flows_store,
    seed_mode2_store,
    write_payload,
)

pytestmark = pytest.mark.engine

COPULA_TOKEN = "a" * 64 + "#0"
TRIBUTARY_TOKEN = "b" * 64 + "#0"
MAGNITUDE = {"type": "MagnitudeStratification", "min_aep": 0.0001, "max_aep": 0.99, "number_of_bins": 4,
             "scale": "normal", "rule": "uniform_in_variate", "skip_event_aep": 0.5}
MONTHS = [0.5, 0.8, 2.5, 3.0, 2.0, 1.2, 0.6, 0.3, 0.5, 0.9, 0.7, 0.5]
TRIBUTARY_RECORD = {"step_hours": 24, "units": {"flow": "cfs"}, "time_basis": "utc", "record_id": "tributary"}


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


@pytest.fixture
def flows(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_flows_store(store_root)


def _document(name: str = "volume", **attributes: Any) -> dict[str, Any]:
    """The volume-frequency sample payload with attributes replaced (None removes one) and the recipe at ``name``."""
    document = payload_document("volume-frequency")
    action = document["actions"][0]
    values = action["attributes"]
    for key, value in attributes.items():
        if value is None:
            values.pop(key, None)
        else:
            values[key] = value if isinstance(value, str) else json.dumps(value)
    action["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{name}"
    return document


def _without_inputs(document: dict[str, Any], *names: str) -> dict[str, Any]:
    action = document["actions"][0]
    action["inputs"] = [source for source in action["inputs"] if source["name"] not in names]
    return document


def _with_input(document: dict[str, Any], name: str, key: str) -> dict[str, Any]:
    document["actions"][0]["inputs"].append({"name": name, "paths": {"default": key}, "data_paths": {},
                                             "store_name": "FFRD"})
    return document


def _recipe(store: Path, name: str = "volume", output: str = FLOWS_OUTPUT) -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(store / output / "recipes" / name)


def _grid() -> Any:
    from stochastics.recipe import GridDeclaration

    return GridDeclaration(24.0, 10, 48.0)


def _prepared(document: str = "hydrograph-patterns.json", source: str = "Inflow") -> Any:
    from stochastics.hydrograph_preparation import prepare_hydrograph_patterns, primary_source_units

    from stochastics_plugin.actions._records import hydrograph_entries

    loaded = json.loads((FLOWS_FIXTURE / document).read_text(encoding="utf-8"))
    if document == "secondary-patterns.json":
        loaded = loaded[COPULA_TOKEN]
    read = hydrograph_entries(loaded)
    grid = _grid()
    preparation = prepare_hydrograph_patterns(read["entries"], time_step_hours=grid.time_step_hours,
                                              window_steps=grid.window_steps,
                                              critical_duration_hours=grid.critical_duration_hours,
                                              default_base=read["base"])
    return preparation.to_prepared(grid, primary_source_units(source))


def _engine(mode: str = "PointEstimate", **changes: Any) -> Any:
    """The direct volume-frequency generator call on the fixture."""
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.recipe.volume import generate_volume_frequency
    from stochastics.sampling.stratify import MagnitudeStratification

    prepared = _prepared()
    arguments = {"curve": FrequencyCurve.from_json((FLOWS_FIXTURE / "flow-curve.json").read_text(encoding="utf-8")),
                 "magnitude": MagnitudeStratification.from_dict(MAGNITUDE), "grid": prepared.grid,
                 "patterns": prepared.summary, "units": prepared.units, "events_per_bin": 5,
                 "master_seed": 20261024, "seasonality": MONTHS, "mode": mode}
    arguments.update(changes)
    return generate_volume_frequency(**arguments)


def _declarations(mode: str = "default") -> list[Any]:
    """The payload's two secondaries, built directly."""
    from rmc_numerics.copulas import GumbelCopula
    from rmc_numerics.distributions import create_distribution
    from stochastics.recipe.secondaries import CopulaLinkedSecondary, SeasonalSecondary
    from stochastics.records import read_csv_record

    copula = CopulaLinkedSecondary(token=COPULA_TOKEN, copula=GumbelCopula(1.5),
                                   marginal=create_distribution("Gumbel", [400.0, 80.0]),
                                   patterns=_prepared("secondary-patterns.json", COPULA_TOKEN).summary,
                                   critical_duration_hours=48.0, basis="average_flow")
    record = read_csv_record(FLOWS_FIXTURE / "tributary.csv", step_hours=24.0, units={"flow": "cfs"},
                             time_basis="utc", record_id="tributary")
    seasonal = SeasonalSecondary(token=TRIBUTARY_TOKEN, method="knn", record=record.chain_record())
    return [copula, seasonal]


# -- the volume-frequency family ---------------------------------------------------------------------------------

def test_the_sample_payload_is_the_engines_recipe_with_its_secondaries(flows, tmp_path: Path) -> None:
    from stochastics.recipe.secondaries import add_secondaries

    store_root, store = flows
    outcome, = _run(payload_document("volume-frequency"), store_root, tmp_path / "work")
    ours = _recipe(store, "volume-point-estimate")
    engine = add_secondaries(_engine(), _declarations())
    assert ours.fingerprint == engine.fingerprint
    assert ours.manifest.design == "volume-frequency" and ours.manifest.counts.events_per_realization == 20
    assert sorted(ours.secondary_patterns) == [COPULA_TOKEN]
    assert outcome.summary["secondaries"]["tokens"] == [COPULA_TOKEN, TRIBUTARY_TOKEN]
    assert outcome.summary["frequency_curve_variable"] == "AverageFlow"


@pytest.mark.parametrize("mode", ["PointEstimate", "FullUncertainty", "Predictive"])
def test_every_mode_is_the_engines_recipe(flows, tmp_path: Path, mode: str) -> None:
    from stochastics.knowledge.sources import SeasonalitySource

    store_root, store = flows
    attributes: dict[str, Any] = {"secondaries": None, "secondary_mode": None, "uncertainty_mode": mode}
    changes: dict[str, Any] = {}
    if mode != "PointEstimate":
        attributes["seasonality_uncertainty"] = {"type": "Dirichlet", "alpha": [2.0 * m for m in MONTHS]}
        changes["seasonality_uncertainty"] = SeasonalitySource("Dirichlet", alpha=[2.0 * m for m in MONTHS])
    if mode == "FullUncertainty":
        attributes["realization_count"] = "3"
        changes["realizations"] = 3
    document = _without_inputs(_document(mode, **attributes), "secondary_patterns", "secondary_record")
    _run(document, store_root, tmp_path / "work")
    assert _recipe(store, mode).fingerprint == _engine(mode, **changes).fingerprint


def test_pattern_documents_give_the_same_recipe(flows, tmp_path: Path) -> None:
    from stochastics.contracts import ForcingUnitsDocument, PatternSummaryDocument

    store_root, store = flows
    prepared = _prepared()
    producer = {"name": "tests"}
    units = ForcingUnitsDocument(prepared.grid, prepared.units, producer)
    summary = PatternSummaryDocument(prepared.grid, prepared.units.content_sha256, prepared.summary, producer)
    staging = tmp_path / "documents"
    units.write(staging / "forcing-units")
    summary.write(staging / "pattern-summary")
    data = store / FLOWS_OUTPUT.replace("simulations", "data/flows")
    for name in ("forcing-units", "pattern-summary"):
        _seed_directory(staging / name, data / name)
    document = _without_inputs(_document("documents", secondaries=None, secondary_mode=None, time_step_hours=None,
                                         window_steps=None, critical_duration_hours=None, primary_source=None),
                               "hydrograph_patterns", "secondary_patterns", "secondary_record")
    _with_input(document, "pattern_summary", "{ATTR::scenario}/data/flows/pattern-summary")
    _with_input(document, "forcing_units", "{ATTR::scenario}/data/flows/forcing-units")
    _run(document, store_root, tmp_path / "work")
    assert _recipe(store, "documents").fingerprint == _engine().fingerprint


def test_engine_parity_secondaries(flows, tmp_path: Path) -> None:
    from stochastics.recipe.secondaries import add_secondaries

    store_root, store = flows
    _run(_document("parity", secondary_mode="engine-parity"), store_root, tmp_path / "work")
    engine = add_secondaries(_engine(), _declarations(), mode="engine-parity")
    assert _recipe(store, "parity").fingerprint == engine.fingerprint


# -- secondaries on Mode 2 ---------------------------------------------------------------------------------------

def _hourly_tributary(path: Path) -> None:
    """An hourly tributary record of one year (2000), the Mode 2 fixture's step."""
    hours = np.arange(366 * 24)
    flow = 40.0 + 20.0 * np.sin(2.0 * np.pi * hours / (24.0 * 365.25)) + (hours % 24)
    lines = ["date,flow"] + [f"{np.datetime64('2000-01-01T00:00') + np.timedelta64(int(h), 'h')},{float(f)!r}"
                             for h, f in zip(hours, flow, strict=True)]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _mode2_secondary(per_event: bool, number: int = 0) -> tuple[dict[str, Any], dict[str, Any]]:
    """A Mode 2 payload with one seasonal block secondary, and its declaration."""
    from tests.test_mode2 import _whole, mode2_event_document

    declaration = {"option": "seasonal-block", "token": TRIBUTARY_TOKEN, "block_steps": 3,
                   "record": {"step_hours": 1, "units": {"flow": "cfs"}, "time_basis": "utc",
                              "record_id": "tributary-hourly"}}
    document = mode2_event_document(number) if per_event else _whole()
    document["actions"][0]["attributes"]["secondaries"] = json.dumps([declaration])
    _with_input(document, "secondary_record", "{ATTR::scenario}/data/mode2/tributary-hourly.csv")
    return document, declaration


@pytest.mark.parametrize("per_event", [False, True])
def test_a_rainfall_frequency_recipe_takes_seasonal_secondaries(tmp_path: Path, per_event: bool) -> None:
    from stochastics.random import CloudComputeEvent, CloudComputeSeeds
    from stochastics.recipe.secondaries import SeasonalSecondary, add_secondaries
    from stochastics.records import read_csv_record

    from tests.test_mode2 import MAGNITUDE as MODE2_MAGNITUDE
    from tests.test_mode2 import _engine as mode2_engine

    store_root = tmp_path / "stores"
    store = seed_mode2_store(store_root)
    _hourly_tributary(store / MODE2_DATA / "tributary-hourly.csv")
    document, _ = _mode2_secondary(per_event, 1)
    _run(document, store_root, tmp_path / "work")
    record = read_csv_record(store / MODE2_DATA / "tributary-hourly.csv", step_hours=1.0, units={"flow": "cfs"},
                             time_basis="utc", record_id="tributary-hourly")
    declaration = SeasonalSecondary(token=TRIBUTARY_TOKEN, method="block", record=record.chain_record(),
                                    block_steps=3)
    if per_event:
        from stochastics.contracts import PatternsArchive
        from stochastics.sampling.stratify import MagnitudeStratification

        from tests.conftest import MODE2_FIXTURE

        prepared = PatternsArchive.read(MODE2_FIXTURE / "patterns.stochastics-patterns").prepared
        entry = json.loads((store / MODE2_OUTPUT / "seeds.json").read_text())[1]["seeds"]["stochastics-plugin"]
        primary = mode2_engine(grid=prepared.grid, patterns=prepared.summary, units=prepared.units, events_per_bin=2,
                               cc_seeds=CloudComputeSeeds.from_seed_set(entry), cc_event=CloudComputeEvent(1, 4),
                               realizations=1, master_seed=None,
                               magnitude=MagnitudeStratification.from_dict(MODE2_MAGNITUDE))
        ours = _recipe(store, "mode2-run/events/1", MODE2_OUTPUT)
    else:
        primary = mode2_engine()
        ours = _recipe(store, "mode2-point-estimate", MODE2_OUTPUT)
    assert ours.fingerprint == add_secondaries(primary, [declaration]).fingerprint
    assert any(name.startswith("chain__secondary:") for name in ours.events().names)


# -- refusals ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("attributes", "match"), [
    ({"seed_source": "seeds-json", "event_number": "0", "master_seed": None}, "master-seed"),
    ({"events_per_stratum": "3"}, "another family"),
    ({"areal_reduction_source": "none"}, "another family"),
    ({"chain_years": "3"}, "chain-continuous"),
    ({"secondary_mode": "engine-parity", "secondaries": None}, "give secondaries"),
    ({"secondaries": [{"option": "seasonal-knn", "token": TRIBUTARY_TOKEN}]}, "needs record"),
    ({"secondaries": [{"option": "seasonal-knn", "token": TRIBUTARY_TOKEN, "record": TRIBUTARY_RECORD,
                       "block_steps": 3}]}, "does not take block_steps"),
    ({"secondaries": [{"option": "seasonal-knn", "token": TRIBUTARY_TOKEN, "record": TRIBUTARY_RECORD},
                      {"option": "seasonal-knn", "token": TRIBUTARY_TOKEN, "record": TRIBUTARY_RECORD}]},
     "each token once"),
    ({"secondaries": [{"option": "copula-linked", "token": COPULA_TOKEN, "copula": {"family": "Plackett"},
                       "marginal": {}, "critical_duration_hours": 48}]}, "copula.family"),
    ({"secondaries": [{"option": "copula-linked", "token": COPULA_TOKEN, "copula": {"family": "Gumbel"}}]},
     "needs marginal"),
])
def test_precheck_refusals_exit_2(flows, tmp_path: Path, attributes: dict, match: str) -> None:
    store_root, _ = flows
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(_document(**attributes), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_input_refusals(flows, tmp_path: Path) -> None:
    store_root, store = flows
    dummy = tmp_path / "dummy"
    dummy.mkdir()
    (dummy / "x.txt").write_text("x", encoding="utf-8")
    _seed_directory(dummy, store / FLOWS_OUTPUT.replace("simulations", "data/flows") / "x")
    cases = [
        (_without_inputs(_document("a", time_step_hours=None), ), ConfigurationError, "time_step_hours"),
        (_with_input(_document("b"), "storm_patterns", "{ATTR::scenario}/data/flows/hydrograph-patterns.json"),
         ConfigurationError, "storm patterns"),
        (_with_input(_document("c"), "pattern_summary", "{ATTR::scenario}/data/flows/x"), ConfigurationError,
         "Give the hydrographs once"),
        (_with_input(_document("d"), "record", "{ATTR::scenario}/data/flows/met.csv"), ConfigurationError,
         "chain-continuous"),
        (_without_inputs(_document("e"), "secondary_record"), ConfigurationError, "give secondary_record"),
        (_without_inputs(_document("f"), "secondary_patterns"), ConfigurationError, "give secondary_patterns"),
        (_without_inputs(_document("g", secondaries=None), "frequency_curve"), ConfigurationError, None),
    ]
    for number, (document, error, match) in enumerate(cases):
        with pytest.raises(error, match=match) as raised:
            _run(document, store_root, tmp_path / f"work-{number}")
        assert raised.value.exit_code == 2, number
    unused = _without_inputs(_document("h", secondaries=None, secondary_mode=None), "hydrograph_patterns")
    _with_input(unused, "hydrograph_patterns", "{ATTR::scenario}/data/flows/hydrograph-patterns.json")
    with pytest.raises(ConfigurationError, match="give secondaries"):
        _run(unused, store_root, tmp_path / "work-unused")


def test_a_tabular_or_stored_curve_is_refused(flows, tmp_path: Path) -> None:
    store_root, store = flows
    from tests.conftest import MODE2_FIXTURE

    (store / FLOWS_OUTPUT.replace("simulations", "data/flows") / "stored.json").write_bytes(
        (MODE2_FIXTURE / "stored-point-mean.json").read_bytes())
    document = _document("stored", secondaries=None, secondary_mode=None)
    document["actions"][0]["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/data/flows/stored.json"
    document = _without_inputs(document, "secondary_patterns", "secondary_record")
    with pytest.raises(ConfigurationError, match="stochastics.frequency.curve record"):
        _run(document, store_root, tmp_path / "work")


def test_a_malformed_hydrograph_document_is_an_input_error(flows, tmp_path: Path) -> None:
    store_root, store = flows
    path = store / FLOWS_OUTPUT.replace("simulations", "data/flows") / "hydrograph-patterns.json"
    path.write_text(json.dumps({"contract": "other", "version": "1.0", "patterns": []}), encoding="utf-8")
    with pytest.raises(InputError, match="stochastics-plugin.hydrograph-patterns") as raised:
        _run(_without_inputs(_document(secondaries=None, secondary_mode=None), "secondary_patterns",
                             "secondary_record"), store_root, tmp_path / "work")
    assert raised.value.exit_code == 3


def test_copula_secondaries_and_rainfall_frequency_refusals(tmp_path: Path) -> None:
    from tests.test_mode2 import _whole

    store_root = tmp_path / "stores"
    seed_mode2_store(store_root)
    copula = {"option": "copula-linked", "token": COPULA_TOKEN, "copula": {"family": "Gumbel", "theta": 1.5},
              "marginal": {"type": "Gumbel", "parameters": [1, 1]}, "critical_duration_hours": 6}
    with pytest.raises(ConfigurationError, match="volume-frequency recipe"):
        _run(_whole(secondaries=[copula]), store_root, tmp_path / "work-1")
    with pytest.raises(ConfigurationError, match="primary_source"):
        _run(_whole(primary_source="Elsewhere"), store_root, tmp_path / "work-2")
    document = _whole()
    _with_input(document, "hydrograph_patterns", "{ATTR::scenario}/data/mode2/frequency-curve.json")
    with pytest.raises(ConfigurationError, match="volume-frequency"):
        _run(document, store_root, tmp_path / "work-3")
    document, _ = _mode2_secondary(True)
    document["actions"][0]["attributes"]["secondary_mode"] = "engine-parity"
    with pytest.raises(ConfigurationError, match="engine-parity"):
        _run(document, store_root, tmp_path / "work-4")


@pytest.mark.parametrize("duration", [24, 72])
def test_copula_secondary_patterns_are_prepared_on_the_secondarys_own_duration(flows, tmp_path: Path,
                                                                               duration: int) -> None:
    from dataclasses import replace

    from rmc_numerics.copulas import GumbelCopula
    from rmc_numerics.distributions import create_distribution
    from stochastics.hydrograph_preparation import prepare_hydrograph_patterns, primary_source_units
    from stochastics.recipe.secondaries import CopulaLinkedSecondary, add_secondaries

    from stochastics_plugin.actions._records import hydrograph_entries

    # Arrange: one copula-linked secondary whose critical duration differs from the primary's 48 hours.
    store_root, store = flows
    declaration = {"option": "copula-linked", "token": COPULA_TOKEN, "copula": {"family": "Gumbel", "theta": 1.5},
                   "marginal": {"type": "Gumbel", "parameters": [400.0, 80.0]},
                   "critical_duration_hours": duration, "basis": "average_flow"}
    document = _without_inputs(_document("own-duration", secondaries=[declaration]), "secondary_record")

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert: the engine's preparation over the secondary's own duration, and a peak window that differs from the
    # primary duration's (so the duration matters).
    read = hydrograph_entries(json.loads((FLOWS_FIXTURE / "secondary-patterns.json").read_text(encoding="utf-8"))
                              [COPULA_TOKEN])
    grid = replace(_grid(), critical_duration_hours=float(duration))
    own = prepare_hydrograph_patterns(read["entries"], time_step_hours=grid.time_step_hours,
                                      window_steps=grid.window_steps, critical_duration_hours=float(duration),
                                      default_base=read["base"]).to_prepared(grid, primary_source_units(COPULA_TOKEN))
    secondary = CopulaLinkedSecondary(token=COPULA_TOKEN, copula=GumbelCopula(1.5),
                                      marginal=create_distribution("Gumbel", [400.0, 80.0]), patterns=own.summary,
                                      critical_duration_hours=float(duration), basis="average_flow")
    ours = _recipe(store, "own-duration")
    assert ours.fingerprint == add_secondaries(_engine(), [secondary]).fingerprint
    assert ours.secondary_patterns[COPULA_TOKEN].content_sha256 == own.summary.content_sha256
    primary = _prepared("secondary-patterns.json", COPULA_TOKEN).summary
    assert not np.array_equal(own.summary["peak_value"], primary["peak_value"])
