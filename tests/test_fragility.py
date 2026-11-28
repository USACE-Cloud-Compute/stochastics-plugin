"""Fragility capacities on ``sample-events`` recipes (``fragility``), against ``add_fragility`` called directly.

The sample payload ``payloads/sample-events-fragility.payload.json`` lays IID storm occurrences over Poisson
synthetic years of the committed six-storm fixture and decides one capacity uniform per structure and year for a
dam (inline curve) and a levee location (two failure modes read from the fixture's fragility-curve plugin model).
Its recipe is the recipe of ``generate_sst_iid`` followed by ``add_fragility`` on the same structures; its slices
carry the same per-year uniform on every event of a year, whichever job and slice holds the event. Each curve-file
format reads through its Stochastics reader, and every refusal of the block, a reader or ``add_fragility`` exits 2.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin._earlier_identifiers import FRAGILITY_FORMATS, current_document
from stochastics_plugin.errors import ConfigurationError
from tests.conftest import DATA, FIXTURE, OUTPUT, ROOT, payload_document, seed_store, write_payload
from tests.test_manifests import _as_payload
from tests.test_sst_generators import PARAMETRIC_SAMPLER, _event_sampler, _grid, _run
from tests.test_sst_generators import _payload as _sample_payload

pytestmark = pytest.mark.engine

DAM = "133277878bd6be85ba410b8b7ff7a3ce6bf9c71ff2d0fa0a3e41d8949a1ba945#0"
LEVEE = "81f37a6b9784c5ef5993c8673f5eb510419b46bd720d2347dd036e2064d2dd54#0"
"""The structure tokens of the sample payload."""

DAM_CURVE = {"contract": "stochastics.fragility.response-curve", "version": "1.0", "kind": "system-response",
             "load_units": "m", "structure": "Dam", "mode": None, "toe": None, "top": None,
             "loads": [300.0, 304.0, 308.0], "probabilities": [0.0, 0.3, 1.0]}
"""The sample payload's inline dam curve."""

SYSTEM_RESPONSE = {"success": True, "unitSystem": "uscustomary", "systemResponseCurve": [
    {"load": 0.5, "probabilityOfFailure": 0.001, "lowerBound": 0.0002, "upperBound": 0.003},
    {"load": 2.0, "probabilityOfFailure": 0.4, "lowerBound": 0.39, "upperBound": 0.41},
    {"load": 3.0, "probabilityOfFailure": 0.9, "lowerBound": 0.895, "upperBound": 0.905}]}
"""A System-Response analysis response with one curve."""

SRF_XML = ("<ReservoirModel><SystemResponseFunction><Curve><OrderedPairedData><Ordinates>"
           '<Ordinate X="50" Y="0.1" /><Ordinate X="60" Y="0.3" /><Ordinate X="70" Y="0.85" />'
           "</Ordinates></OrderedPairedData></Curve></SystemResponseFunction></ReservoirModel>")
"""A reservoir model element holding its system-response function."""


@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_store(store_root)


def _recipe(seeded: Path, name: str = "fragility/recipe") -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(seeded / OUTPUT / "recipes" / name)


def _structures() -> list[Any]:
    """The sample payload's structures, built directly."""
    from stochastics.fragility.curves import ResponseCurve
    from stochastics.fragility.readers import read_plugin_curves
    from stochastics.recipe.fragility import FragilityStructure

    levee = list(read_plugin_curves(FIXTURE / "fragility-curves.json", load_units="ft"))
    return [FragilityStructure(DAM, ResponseCurve.from_dict(DAM_CURVE)), FragilityStructure(LEVEE, levee)]


def _fragility_payload(block: dict[str, Any], *, files: dict[str, str] | None = None,
                       years: str | None = "10") -> dict[str, Any]:
    """An IID payload over ``years`` synthetic years with the ``fragility`` block and the curve files given."""
    attributes: dict[str, Any] = {"transposition_generator": "iid-events", "event_sampler": PARAMETRIC_SAMPLER,
                                  "fragility": block}
    if years is None:
        attributes["event_count"] = "12"
    else:
        attributes["synthetic_years"] = years
    document = _sample_payload(attributes)
    if files:
        document["actions"][0]["inputs"] = [{"name": "fragility_curves", "paths": {
            key: f"{{ATTR::scenario}}/data/fragility/{name}" for key, name in files.items()}, "data_paths": {},
            "store_name": "FFRD"}]
    return document


# -- the sample payload ------------------------------------------------------------------------------------------

def test_sample_payload_writes_the_recipe_of_add_fragility(store, tmp_path: Path) -> None:
    from stochastics.recipe.fragility import add_fragility, capacity_column
    from stochastics.recipe.sst import generate_sst_iid

    # Arrange
    store_root, seeded = store
    expected = add_fragility(generate_sst_iid(_event_sampler(PARAMETRIC_SAMPLER), grid=_grid(), master_seed=12345,
                                              years=10), _structures(), design="independent")

    # Act
    outcome, = _run(payload_document("sample-events-fragility"), store_root, tmp_path / "work")

    # Assert
    ours = _recipe(seeded)
    assert ours.fingerprint == expected.fingerprint
    for token in (DAM, LEVEE):
        column = capacity_column(token)
        assert column == f"u__Fragility:{token}"
        assert list(ours.events()[column]) == list(expected.events()[column])
    assert outcome.summary["fragility"] == {"design": "independent", "structures": 2, "columns": sorted(
        [capacity_column(DAM), capacity_column(LEVEE)])}
    assert set(ours.manifest.configuration["fragility"]["structures"][1]["curves"][0]) >= {"loads", "mode"}


def test_per_year_capacities_round_trip_through_the_slices(store, tmp_path: Path) -> None:
    import numpy as np
    from stochastics.recipe.fragility import capacity_column, capacity_stream, year_uniforms
    from stochastics.recipe.slices import read_job, read_slice_index

    # Arrange
    store_root, seeded = store
    _run(payload_document("sample-events-fragility"), store_root, tmp_path / "work")
    recipe = _recipe(seeded)
    slices = seeded / OUTPUT / "recipes" / "fragility" / "slices"
    index = read_slice_index(slices)

    # Act: every job reads its own rows, as the planned run's event jobs do.
    seen: dict[str, dict[int, set[float]]] = {DAM: {}, LEVEE: {}}
    years_by_place: dict[int, set[tuple[int, int]]] = {}
    rows = 0
    for job in range(index.jobs):
        part = read_job(slices, job, recipe=recipe, index=index).events()
        rows += part.rows
        for position, year in enumerate(np.asarray(part["year_id"], dtype=np.int64)):
            years_by_place.setdefault(int(year), set()).add((job, index.slice_of_job(job)))
            for token in seen:
                seen[token].setdefault(int(year), set()).add(float(part[capacity_column(token)][position]))

    # Assert: each year carries one uniform on every event, the year's draw of the structure's own stream.
    assert rows == recipe.events().rows
    assert any(len({place[1] for place in places}) > 1 for places in years_by_place.values())
    for token, by_year in seen.items():
        draws = year_uniforms(12345, capacity_stream(token), 10)
        for year, values in by_year.items():
            assert values == {float(draws[year])}, (token, year)


def test_guide_snippet_is_the_sample_payload() -> None:
    # Arrange
    text = (ROOT / "docs" / "guide" / "sample-events.md").read_text(encoding="utf-8")
    section = text.split("## Fragility capacities", 1)[1]
    snippet = json.loads(section.split("```json", 1)[1].split("```", 1)[0])
    payload = payload_document("sample-events-fragility")

    # Act
    ours = snippet["actions"][0]["attributes"]
    theirs = payload["actions"][0]["attributes"]
    inputs = {source["name"]: source["paths"] for source in payload["inputs"]}

    # Assert: every attribute and input the abridged snippet shows is the payload's own.
    assert {key: theirs[key] for key in ours} == ours
    assert inputs["fragility_curves"] == snippet["inputs"][0]["paths"]


def test_annual_maxima_take_fragility(store, tmp_path: Path) -> None:
    from stochastics.fragility.curves import ResponseCurve
    from stochastics.recipe.fragility import FragilityStructure, add_fragility
    from stochastics.recipe.sst import generate_sst_annual_maxima

    # Arrange
    store_root, seeded = store
    document = _sample_payload({"transposition_generator": "annual-maxima", "event_sampler": PARAMETRIC_SAMPLER,
                                "event_count": "9", "below_threshold": "zero-event",
                                "fragility": {"structures": [_INLINE]}})
    expected = add_fragility(generate_sst_annual_maxima(_event_sampler(PARAMETRIC_SAMPLER),
                                                        below_threshold="zero-event", grid=_grid(),
                                                        master_seed=4242, years=9),
                             [FragilityStructure(DAM, ResponseCurve.from_dict(DAM_CURVE))])

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert
    assert _recipe(seeded, "run").fingerprint == expected.fingerprint


def test_compute_manifest_plans_the_sample_payloads_recipe(store, tmp_path: Path, monkeypatch) -> None:
    # Arrange
    store_root, seeded = store
    monkeypatch.setenv("CC_EVENT_NUMBER", "1")
    manifest = json.loads((ROOT / "manifests/compute/sample-events-fragility.json").read_text(encoding="utf-8"))
    _run(payload_document("sample-events-fragility"), store_root, tmp_path / "work-payload")
    expected = _recipe(seeded).fingerprint
    (seeded / OUTPUT / "recipes" / "fragility").rename(seeded / OUTPUT / "recipes" / "fragility-payload")

    # Act
    path = write_payload(_as_payload(manifest), tmp_path, "manifest-payload.json")
    outcome, = cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root),
                               work_root=tmp_path / "work-manifest")

    # Assert
    assert outcome.status == "computed"
    assert _recipe(seeded).fingerprint == expected


# -- the curve-file formats and designs --------------------------------------------------------------------------

def test_every_curve_format_reads_through_its_reader(store, tmp_path: Path) -> None:
    import xml.etree.ElementTree as ET

    from stochastics.fragility.readers import read_plugin_curves, read_response_function_xml, read_system_response
    from stochastics.recipe.fragility import FragilityStructure, add_fragility
    from stochastics.recipe.sst import generate_sst_iid

    # Arrange
    store_root, seeded = store
    folder = seeded / DATA / "fragility"
    (folder / "response.json").write_text(json.dumps(SYSTEM_RESPONSE), encoding="utf-8")
    (folder / "reservoir.xml").write_text(SRF_XML, encoding="utf-8")
    tokens = [f"{digit * 64}#0" for digit in "abc"]
    block = {"structures": [
        {"token": tokens[0], "source": {"format": "system-response", "path_key": "response", "location": "Dam B",
                                        "modes": ["systemResponseCurve"]}},
        {"token": tokens[1], "source": {"format": "response-function-xml", "path_key": "reservoir", "location": "Dam C",
                                        "load_units": "ft"}},
        {"token": tokens[2], "source": {"format": "plugin", "location": "Levee A", "load_units": "ft",
                                        "modes": ["seepage"]}}]}
    document = _fragility_payload(block, files={"response": "response.json", "reservoir": "reservoir.xml",
                                                "default": "fragility-curves.json"})

    structures = [
        FragilityStructure(tokens[0], read_system_response(folder / "response.json", structure="Dam B")[
            "systemResponseCurve"].mean),
        FragilityStructure(tokens[1], read_response_function_xml(ET.parse(folder / "reservoir.xml").getroot(),
                                                           structure="Dam C", load_units="ft")),
        FragilityStructure(tokens[2], [curve for curve in read_plugin_curves(folder / "fragility-curves.json",
                                                                             load_units="ft")
                                       if curve.mode == "seepage"][0])]
    expected = add_fragility(generate_sst_iid(_event_sampler(PARAMETRIC_SAMPLER), grid=_grid(), master_seed=4242,
                                              years=10), structures)

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert
    assert _recipe(seeded, "run").fingerprint == expected.fingerprint


@pytest.mark.parametrize("earlier", sorted(FRAGILITY_FORMATS))
def test_an_earlier_format_name_reads_as_its_current_one(store, tmp_path: Path, earlier: str) -> None:
    # Arrange: the same structure under the earlier format name and under the current one.
    store_root, seeded = store
    (seeded / DATA / "fragility" / "reservoir.xml").write_text(SRF_XML, encoding="utf-8")
    files = {"reservoir": "reservoir.xml"}

    def block(name: str) -> dict[str, Any]:
        return {"structures": [{"token": f"{'c' * 64}#0", "source": {
            "format": name, "path_key": "reservoir", "location": "Dam C", "load_units": "ft"}}]}

    # Act
    _run(_fragility_payload(block(FRAGILITY_FORMATS[earlier]), files=files), store_root, tmp_path / "current")
    current = _recipe(seeded, "run").fingerprint
    _run(_fragility_payload(block(earlier), files=files), store_root, tmp_path / "earlier")

    # Assert
    assert _recipe(seeded, "run").fingerprint == current
    assert current_document({"attributes": {"fragility": block(earlier)}})["attributes"]["fragility"] == block(
        FRAGILITY_FORMATS[earlier])


@pytest.mark.parametrize(("design", "columns"), [
    ("competing-risks", [f"u__Fragility:{LEVEE}.overtopping", f"u__Fragility:{LEVEE}.seepage"]),
    ("segment-pick-one", [f"u__Fragility:{LEVEE}", "fragility_location__North"]),
    ("segment-downscale", [f"u__Fragility:{LEVEE}"]),
])
def test_designs_write_their_columns(store, tmp_path: Path, design: str, columns: list[str]) -> None:
    # Arrange
    store_root, seeded = store
    entry: dict[str, Any] = {"token": LEVEE, "source": {"format": "plugin", "location": "Levee A",
                                                        "load_units": "ft"}}
    if design.startswith("segment"):
        entry.update(segment="North", sites=1)
    document = _fragility_payload({"design": design, "structures": [entry]},
                                  files={"default": "fragility-curves.json"})

    # Act
    outcome, = _run(document, store_root, tmp_path / "work")

    # Assert
    assert outcome.summary["fragility"]["columns"] == sorted(columns)
    assert set(columns) <= set(_recipe(seeded, "run").events().columns)


# -- refusals ----------------------------------------------------------------------------------------------------

_INLINE = {"token": DAM, "curves": [DAM_CURVE]}
_PLUGIN = {"token": LEVEE, "source": {"format": "plugin", "location": "Levee A", "load_units": "ft"}}
_FILES = {"default": "fragility-curves.json"}


@pytest.mark.parametrize(("block", "files", "years", "match"), [
    ({"structures": [_INLINE]}, None, None, "synthetic years"),
    ({"structures": [{**_INLINE, "source": _PLUGIN["source"]}]}, _FILES, "10", "exactly one of curves"),
    ({"structures": [{"token": DAM}]}, None, "10", "exactly one of curves"),
    ({"structures": [{"token": "dam", "curves": [DAM_CURVE]}]}, None, "10", "content token"),
    ({"structures": [{"token": DAM, "curves": [{**DAM_CURVE, "probabilities": [0.5, 0.3, 1.0]}]}]}, None, "10",
     "nondecreasing"),
    ({"structures": [_PLUGIN]}, None, "10", "declare it"),
    ({"structures": [{"token": LEVEE, "source": {**_PLUGIN["source"], "location": "Levee B"}}]}, _FILES, "10",
     "no location 'Levee B'"),
    ({"structures": [{"token": LEVEE, "source": {**_PLUGIN["source"], "modes": ["piping"]}}]}, _FILES, "10",
     "no failure mode 'piping'"),
    ({"structures": [{"token": LEVEE, "source": {"format": "system-response", "location": "Dam"}}]}, _FILES, "10",
     "needs modes"),
    ({"structures": [{"token": LEVEE, "source": {**_PLUGIN["source"], "curve": "x"}}]}, _FILES, "10",
     "does not take curve"),
    ({"structures": [{"token": LEVEE, "source": {"format": "response-function-xml", "location": "Dam",
                                                 "load_units": "ft", "modes": ["x"]}}]}, _FILES, "10",
     "does not take modes"),
    ({"structures": [{"token": LEVEE, "source": {"format": "response-function-xml", "location": "Dam",
                                                 "load_units": "ft"}}]}, _FILES, "10", "not XML"),
    ({"design": "segment-pick-one", "structures": [_INLINE]}, None, "10", "needs a segment"),
    ({"design": "competing-risks", "structures": [_INLINE]}, None, "10", "mode label"),
    ({"design": "segment-downscale", "structures": [{**_PLUGIN, "segment": "North", "sites": 2}]}, _FILES, "10",
     "lists 1 sites"),
    ({"structures": [_INLINE, _INLINE]}, None, "10", "distinct tokens"),
])
def test_fragility_refusals_exit_2(store, tmp_path: Path, block: dict, files: dict | None, years: str | None,
                                   match: str) -> None:
    # Arrange
    store_root, seeded = store
    document = _fragility_payload(block, files=files, years=years)

    # Act / Assert
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(document, store_root, tmp_path / "work")
    assert raised.value.exit_code == 2
    assert not (seeded / OUTPUT / "recipes" / "run").exists()


def test_fragility_in_full_uncertainty_is_refused_before_inputs(store, tmp_path: Path) -> None:
    # Arrange
    store_root, _ = store
    document = _sample_payload({"transposition_design": {"type": "UniformTranspositionDesign", "strata_count": 1},
                                "events_per_stratum": "2", "uncertainty_mode": "FullUncertainty",
                                "realization_count": "2", "fragility": {"structures": [_INLINE]}})

    # Act / Assert
    with pytest.raises(ConfigurationError, match="FullUncertainty") as raised:
        _run(document, store_root, tmp_path / "work")
    assert raised.value.exit_code == 2


def test_curve_files_without_the_attribute_are_refused(store, tmp_path: Path) -> None:
    # Arrange
    store_root, _ = store
    document = _fragility_payload({"structures": [_INLINE]}, files=_FILES)
    del document["actions"][0]["attributes"]["fragility"]

    # Act / Assert
    with pytest.raises(ConfigurationError, match="fragility attribute") as raised:
        _run(document, store_root, tmp_path / "work")
    assert raised.value.exit_code == 2
