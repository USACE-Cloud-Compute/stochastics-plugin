"""export-event from a study bundle: each event's storm scaled for its own move, and the v2 event's own temperature.

The bundle is ``tests.study_bundle.write_bundle(..., shg=True)``: a catalog truly normalized by the bundle's normal
grid (``applied_by: stochastics``), with its unadjusted source catalog beside it. The recipe is composed from the
bundle by the package (``compose_study_recipe``), as ``sample-events`` composes it. ``export-event`` reads the bundle
as its ``study_bundle`` input. Each event's DSS holds its source storm scaled by the isopercentile ratio of its own
move (``normalized_shg_grids``), so HEC-HMS gets no bias grid. Under ``temperature_source: event-lapse`` (SOP v2),
each event's DSS also holds that event's own transposed, lapse-adjusted temperature (``stochastics.exports.dss.
export_event``), and its grid file names those records. Every expectation is the package called directly.
"""

from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.bundle import write_bundle_index
from stochastics_plugin.checkpoint import DIRECTORY_INDEX, canonical_json, directory_index
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import DATA, OUTPUT, payload_document, write_payload
from tests.study_bundle import GRID_DECLARATION, write_bundle

SEED = 20261125
AREA = "fixture"
EVENT_ROW = 0
"""The exported recipe row (CC event 1); its placement moves the storm off its own cells."""

RUNNER = {"storm_naming": "hms-runner", "grid_scope": "event", "grid_schema": "hms-4.13",
          "storm_center_unit": "metre", "dss_grid_source": "catalog", "dss_layout": "flat",
          "normalization_outside_grid": "unit_ratio",
          "hms_applies_bias_grid": "false"}


@pytest.fixture(scope="module")
def study(tmp_path_factory) -> dict[str, Any]:
    """Both arms' SHG bundles in one local store, each with a recipe composed from it."""
    from stochastics.recipe.parquet import write_recipe
    from stochastics.recipe.study import compose_study_recipe, read_study_bundle

    root = tmp_path_factory.mktemp("study-export")
    store = root / "stores"
    out: dict[str, Any] = {"store": store, "arms": {}}
    for arm, name, warm in (("sop-v1", "sop-v1", True), ("sop-v2", "sop-v2", True), ("sop-v1", "sop-v1-dry", False),
                            ("sop-v2plus", "sop-v2plus", True)):
        folder = write_bundle(root / "bundles", arm=arm, shg=True, name=name, temperature=warm)
        write_bundle_index(folder)
        target = store / "FFRD" / DATA / "bundles" / name
        for entry in json.loads((folder / ".files.json").read_text("utf-8"))["files"]:
            (target / entry["path"]).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder / entry["path"], target / entry["path"])
        shutil.copyfile(folder / ".files.json", target / ".files.json")
        bundle = read_study_bundle(folder)
        # The SOP v2+ arm's parametric events lie in Poisson years: it takes years, not an event count.
        size = {"years": 20} if arm == "sop-v2plus" else {"events": 6}
        recipe = compose_study_recipe(bundle, layout="naive", grid=GRID_DECLARATION, master_seed=SEED, **size).recipe
        written = store / "FFRD" / OUTPUT / "recipes" / name
        write_recipe(written, recipe)
        (written / DIRECTORY_INDEX).write_bytes(canonical_json(directory_index(written)))
        out["arms"][name] = {"folder": folder, "bundle": bundle, "recipe": recipe}
    return out


def _document(arm: str, formats: list[str], name: str, *, bundle: str | None = None, extra_inputs: tuple = (),
              **attributes: str) -> dict[str, Any]:
    document = copy.deepcopy(payload_document("sample-events-plan"))

    def source(input_name: str, key: str | dict[str, str]) -> dict[str, Any]:
        paths = key if isinstance(key, dict) else {"default": key}
        return {"name": input_name, "paths": paths, "data_paths": {}, "store_name": "FFRD"}

    inputs = [source("recipe", f"{{ATTR::scenario}}/{{ATTR::output_root}}/recipes/{arm}")]
    if bundle != "none":
        inputs.append(source("study_bundle", f"{{ATTR::scenario}}/data/bundles/{bundle or arm}"))
    else:  # the bundle's own catalog, given as a plain catalog input
        inputs.append(source("catalog", f"{{ATTR::scenario}}/data/bundles/{arm}/catalog/"
                                        f"fixture-{arm.removesuffix('-dry')}.normalized.catalog"))
    inputs += [source(n, k) for n, k in extra_inputs]
    values = {"export_formats": json.dumps(formats), "event_index": str(EVENT_ROW + 1), "output_stem": "event",
              "dss_area_name": AREA, "grid_manager_name": "fixture", "grid_modified_time": "2026-11-25T09:00:00",
              "basin_path_template": "basins/{storm_date:%Y-%m-%d}_base", **RUNNER, **attributes}
    document["actions"] = [{"name": "export-event", "type": "export-event", "description": "study export",
                            "stores": [], "attributes": values, "inputs": inputs,
                            "outputs": [source("event_products", f"{{ATTR::scenario}}/{{ATTR::output_root}}/events/"
                                                                 f"{name}")]}]
    document["inputs"], document["outputs"] = [], []
    return document


def _run(document: dict[str, Any], study: dict[str, Any], work: Path) -> Any:
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(study["store"]), work_root=work)


def _folder(study: dict[str, Any], name: str) -> Path:
    return study["store"] / "FFRD" / OUTPUT / "events" / name


def _scaled_grids(arm: dict[str, Any], scaled: bool = True) -> tuple[Any, int]:
    """The exported event's precipitation as the package scales it: the source storm, scaled for the event's move."""
    from stochastics.archive.mirror.extract import ExtractedStorm, footprint_lower_left
    from stochastics.catalog.blob import load_blob
    from stochastics.exports.dss import grids_from_extracted_storm
    from stochastics.normalization import normalized_shg_grids, storm_displacement

    bundle, recipe = arm["bundle"], arm["recipe"]
    events = recipe.events()
    storm_index = int(events["storm_index"][EVENT_ROW])
    source, _, data_valid = load_blob(next((arm["folder"] / "catalog").glob("*.source.catalog")))
    assert source.content_fingerprint == bundle.normalization.source_catalog_fingerprint
    storm = source.storms[storm_index]
    steps, rows, columns = storm.shape
    x, y = footprint_lower_left(source.grid, storm.footprint_row, storm.footprint_column)
    observed = np.asarray(data_valid[storm.footprint_row:storm.footprint_row + rows,
                                     storm.footprint_column:storm.footprint_column + columns], dtype=bool)
    extracted = ExtractedStorm(start=np.datetime64(storm.storm_date, "s"), depths=storm.block, lower_left_x=x,
                               lower_left_y=y, observed=observed, fill_cells=steps * int(np.count_nonzero(~observed)),
                               depth_unit="mm")
    if not scaled:
        return grids_from_extracted_storm(extracted), storm_index
    displacement = storm_displacement(bundle.geometry.region, int(events["placement_index"][EVENT_ROW]))
    assert displacement != (0, 0)
    grids = normalized_shg_grids(grids_from_extracted_storm(extracted), bundle.catalog, storm_index, displacement,
                                 bundle.normal_grid, bundle.normalization, outside_grid="unit_ratio")
    return grids, storm_index


def _raw_cells(arm: dict[str, Any], tmp_path: Path) -> list[np.ndarray]:
    """The unscaled source storm's DSS cells, in record order: the scaling must change them."""
    from stochastics.exports.dss import write_grids

    grids, _ = _scaled_grids(arm, scaled=False)
    path = tmp_path / "raw.dss"
    write_grids(path, AREA, [grids])
    return list(_cells(path).values())


def _cells(path: Path) -> dict[str, np.ndarray]:
    from tests.test_export_formats import _dss_cells

    return _dss_cells(path)


def _runner_name(arm: dict[str, Any], storm_index: int) -> str:
    from stochastics.exports.dss import event_storm_name

    return event_storm_name(EVENT_ROW + 1, arm["bundle"].catalog.storms[storm_index].storm_date)


def test_an_events_storm_is_its_source_storm_scaled_for_its_move(study, tmp_path: Path) -> None:
    from stochastics.exports.dss import write_grids

    # Arrange
    arm = study["arms"]["sop-v1"]
    document = _document("sop-v1", ["dss-precipitation"], "v1")

    # Act
    (outcome,) = _run(document, study, tmp_path / "work")

    # Assert: the DSS is the package's scaled grids, written alone; no bias grid on this route.
    grids, storm_index = _scaled_grids(arm)
    name = _runner_name(arm, storm_index)
    expected = tmp_path / "expected.dss"
    write_grids(expected, AREA, [grids])
    ours, theirs = _cells(_folder(study, "v1") / "dss-precipitation" / f"{name}.dss"), _cells(expected)
    assert set(ours) == set(theirs) and all("/PRECIPITATION/" in pathname for pathname in ours)
    for pathname, values in theirs.items():
        np.testing.assert_array_equal(ours[pathname], values, err_msg=pathname)
    raw = _raw_cells(arm, tmp_path)
    assert any(not np.array_equal(a, b) for a, b in zip(theirs.values(), raw, strict=True))
    assert outcome.summary["dss"]["normalized_by"] == "stochastics"
    assert outcome.summary["study_bundle"]["arm"] == "sop-v1"


def test_a_v2_events_dss_holds_its_own_temperature_and_the_grid_names_it(study, tmp_path: Path) -> None:
    from stochastics.exports.dss import export_event
    from stochastics.recipe.study import study_catalog
    from stochastics.transposition.kernels import ResponseKernels

    # Arrange
    arm = study["arms"]["sop-v2"]
    bundle, recipe = arm["bundle"], arm["recipe"]
    document = _document("sop-v2", ["dss-precipitation", "hms-grid"], "v2", temperature_source="event-lapse")

    # Act
    (outcome,) = _run(document, study, tmp_path / "work")

    # Assert: the file equals export_event's, record for record.
    grids, storm_index = _scaled_grids(arm)
    name = _runner_name(arm, storm_index)
    geometry = bundle.geometry
    kernels = ResponseKernels(study_catalog(bundle, GRID_DECLARATION.unit_system), geometry.watershed,
                              geometry.region, list(geometry.sub_basins)).prepare()
    expected = export_event(tmp_path / "expected.dss", recipe, kernels, bundle.temperature,
                            event_id=int(recipe.events()["event_index"][EVENT_ROW]), precipitation=grids,
                            area_name=AREA, elevation=bundle.elevation, lapse_rate=bundle.lapse_rate)
    ours = _cells(_folder(study, "v2") / "dss-precipitation" / f"{name}.dss")
    assert set(ours) == set(_cells(expected.path))
    for pathname, values in _cells(expected.path).items():
        np.testing.assert_array_equal(ours[pathname], values, err_msg=pathname)
    assert expected.temperature and all(p.split("/")[6].startswith("EVENT") for p in expected.temperature)

    # The grid file's temperature block names the first of those records, in the same DSS file.
    grid = (_folder(study, "v2") / "hms-grid" / "event.grid").read_bytes().decode("utf-8").split("\r\n")
    blocks = [i for i, line in enumerate(grid) if line.startswith("Grid: ")]
    temperature = grid[blocks[1]:]
    assert f"     Pathname: {expected.temperature[0]}" in temperature
    assert f"     Filename: data/{name}.dss" in temperature
    assert outcome.summary["dss"]["temperature_source"] == "event-lapse" and outcome.summary["dss"]["temperature"]
    # The route the live run confirmed: hms-runner names, metre centres, a DSS with the event's temperature.
    assert outcome.summary["qualification"] == "hms-runner-confirmed"


def test_storms_csv_measures_centres_from_the_bundles_region(study, tmp_path: Path) -> None:
    from stochastics.exports.storms_csv import storms_rows_from_recipe

    arm = study["arms"]["sop-v1"]
    region = arm["bundle"].geometry.region
    _run(_document("sop-v1", ["storms-csv"], "rows"), study, tmp_path / "work")
    rows = (_folder(study, "rows") / "storms-csv" / "storms.csv").read_text(encoding="utf-8").split("\n")[1:]
    catalog = arm["bundle"].catalog
    expected = storms_rows_from_recipe(
        arm["recipe"], grid=catalog.grid, storm_paths=["storm.dss"] * len(catalog.storms),
        basin_path="basins/{storm_date:%Y-%m-%d}_base", storm_center_unit="metre", numbering="event-index",
        watershed_anchor=(region.anchor_row, region.anchor_column), storm_types=["1"] * len(catalog.storms),
        source_placements=[catalog.grid.flat_index(s.source_row, s.source_column) for s in catalog.storms])
    assert [tuple(float(v) for v in row.split(",")[2:4]) for row in rows if row] == [(r.x, r.y) for r in expected]


@pytest.mark.parametrize(("arm", "formats", "options", "error", "match"), [
    # A study recipe is exported from its own bundle.
    ("sop-v1", ["dss-precipitation"], {"bundle": "none"}, ConfigurationError, "study_bundle"),
    ("sop-v2", ["dss-precipitation"], {"bundle": "sop-v1"}, InputError, "not the bundle"),
    # The package applied the ratio: no bias grid, and HEC-HMS must apply none.
    ("sop-v1", ["dss-precipitation"], {"hms_applies_bias_grid": "true"}, ConfigurationError, "twice|applied"),
    ("sop-v1", ["hms-bias-grid"], {}, ConfigurationError, "bias grid"),
    # The bundle replaces the catalog-binding inputs.
    ("sop-v1", ["dss-precipitation"], {"extra_inputs": (
        ("normalization_record", "{ATTR::scenario}/data/bundles/sop-v1/out/rainfall/normalized_catalog.json"),)},
     ConfigurationError, "study_bundle"),
    # The event's own temperature.
    ("sop-v2", ["dss-precipitation"], {"temperature_source": "event-lapse", "storm_naming": "storm-cloud",
                                       "grid_scope": "catalog"}, ConfigurationError, "hms-runner"),
    ("sop-v2", ["dss-precipitation"], {"temperature_source": "event-lapse", "dss_include_temperature": "true",
                                       "extra_inputs": (("domain", {"geometry": "{ATTR::scenario}/data/d.geometry",
                                                                    "sampling_map": "{ATTR::scenario}/data/d.shg4k"}),
                                                        ("aorc_cache", "{ATTR::scenario}/data/aorc-cache"))},
     ConfigurationError, "dss_include_temperature"),
    ("sop-v2", ["dss-precipitation"], {"temperature_source": "event-lapse", "bundle": "none"}, ConfigurationError,
     "event-lapse' transposes"),
    ("sop-v1", ["hms-grid"], {"temperature_source": "event-lapse"}, ConfigurationError, "this bundle is sop-v1"),
    ("sop-v1-dry", ["hms-grid"], {"temperature_source": "event-lapse"}, ConfigurationError, "this bundle is sop-v1"),
])
def test_refusals(study, tmp_path: Path, arm: str, formats: list[str], options: dict[str, Any], error: type,
                  match: str) -> None:
    options = dict(options)
    document = _document(arm, formats, "refused", bundle=options.pop("bundle", None),
                         extra_inputs=options.pop("extra_inputs", ()), **options)
    with pytest.raises(error, match=match):
        _run(document, study, tmp_path / "work")


def _v2plus_catalog(arm: dict[str, Any]) -> Any:
    """The SOP v2+ recipe's catalog: the bundle's law catalog re-rated to the parametric parent's rate."""
    from stochastics.recipe.study import _law_catalog

    record = arm["recipe"].manifest.configuration["study_recipe"]
    rate = float(record["parametric"]["parent"]["arrival_rate"])
    catalog = _law_catalog(arm["bundle"]).with_arrival_rate(rate, "user_specified")
    assert catalog.content_fingerprint == arm["recipe"].manifest.inputs["catalog_fingerprint"]
    return catalog


def test_a_v2plus_events_dss_is_its_scaled_storm_times_its_multiplier_with_its_own_temperature(study, tmp_path):
    import dataclasses

    from stochastics.exports.dss import export_event
    from stochastics.transposition.kernels import ResponseKernels

    # Arrange
    arm = study["arms"]["sop-v2plus"]
    bundle, recipe = arm["bundle"], arm["recipe"]
    events = recipe.events()
    multiplier = float(events["multiplier"][EVENT_ROW])
    assert int(events["status"][EVENT_ROW]) == 0 and multiplier != 1.0
    document = _document("sop-v2plus", ["dss-precipitation", "hms-grid"], "v2plus", temperature_source="event-lapse")

    # Act
    (outcome,) = _run(document, study, tmp_path / "work")

    # Assert: the storm scaled for its move, then by the event's multiplier (float64, one binary32 cast on write),
    # followed by the event's own lapse-adjusted temperature on the parametric fit's catalog.
    grids, storm_index = _scaled_grids(arm)
    grids = dataclasses.replace(grids, values=grids.values * multiplier)
    geometry = bundle.geometry
    kernels = ResponseKernels(_v2plus_catalog(arm), geometry.watershed, geometry.region,
                              list(geometry.sub_basins)).prepare()
    expected = export_event(tmp_path / "expected.dss", recipe, kernels, bundle.temperature,
                            event_id=int(events["event_index"][EVENT_ROW]), precipitation=grids, area_name=AREA,
                            elevation=bundle.elevation, lapse_rate=bundle.lapse_rate)
    name = _runner_name(arm, storm_index)
    ours = _cells(_folder(study, "v2plus") / "dss-precipitation" / f"{name}.dss")
    assert set(ours) == set(_cells(expected.path))
    for pathname, values in _cells(expected.path).items():
        np.testing.assert_array_equal(ours[pathname], values, err_msg=pathname)
    assert outcome.summary["dss"]["multiplier"] == multiplier
    assert outcome.summary["qualification"] == "hms-runner-confirmed"


def test_a_process_builds_a_studys_catalog_once_and_never_for_another_bundle(study, tmp_path, monkeypatch):
    from types import SimpleNamespace

    import stochastics_plugin.actions.export_event as export_event

    # The recipe's catalog (hashed in minutes for a real study) is built once per event: the fingerprint check, the
    # kernels and the temperature export share it.
    calls = []
    original = export_event._study_recipe_catalog
    monkeypatch.setattr(export_event, "_study_recipe_catalog", lambda *a: calls.append(1) or original(*a))
    export_event._STUDY_CACHE.clear()
    _run(_document("sop-v2", ["dss-precipitation"], "once", temperature_source="event-lapse"), study,
         tmp_path / "work")
    assert len(calls) == 1

    # A batch driver's process reads the bundle in place event after event: the entry is reused for that folder, and
    # never for another bundle.
    def context(arm: str) -> SimpleNamespace:
        folder = study["store"] / "FFRD" / DATA / "bundles" / arm
        return SimpleNamespace(inputs={"study_bundle": folder}, input=lambda name: folder, summary={})

    v2 = study["arms"]["sop-v2"]["recipe"]
    first = export_event._read_bundle(context("sop-v2"), v2)
    assert export_event._read_bundle(context("sop-v2"), v2) is first and len(calls) == 2
    other = export_event._read_bundle(context("sop-v1"), study["arms"]["sop-v1"]["recipe"])
    assert other is not first and len(calls) == 3 and len(export_event._STUDY_CACHE) == 1


@pytest.mark.parametrize("arm, formats, attributes", [
    ("sop-v2", ["dss-precipitation", "hms-grid"], {"temperature_source": "event-lapse"}),
    ("sop-v1", ["dss-precipitation", "storms-csv"], {}),
])
def test_a_bundle_export_never_loads_a_catalog_resident(study, tmp_path, monkeypatch, arm, formats, attributes):
    import stochastics.catalog.blob as blob

    import stochastics_plugin.actions.export_event as export_event

    # A study's catalog is gigabytes decoded. Every blob an export reads (the bundle's, the source catalog) is loaded
    # with its storms decoded on demand, so a worker holds only the storms its events place.
    loads = []
    original = blob.load_blob
    monkeypatch.setattr(blob, "load_blob", lambda *a, **k: loads.append(k) or original(*a, **k))
    export_event._STUDY_CACHE.clear()
    _run(_document(arm, formats, f"lazy-{arm}", **attributes), study, tmp_path / "work")
    assert loads and all(k.get("mapped") is True and k.get("verified_fingerprint") for k in loads), loads
    entry = next(iter(export_event._STUDY_CACHE.values()))
    assert entry["catalog"] is entry["bundle"].catalog  # the reader's on-demand catalog, not a second resident copy



@pytest.mark.parametrize("arm", ["sop-v1", "sop-v2", "sop-v2plus"])
def test_the_recipe_catalog_the_plugin_derives_is_the_one_the_recipe_was_decided_on(study, arm):
    import stochastics_plugin.actions.export_event as export_event

    # The plugin binds the recipe's recorded catalog fingerprint instead of hashing its own derivation, so this test
    # holds the derivation to the composer's: a pin that changed the composer's derivation fails here.
    bundle, recipe = study["arms"][arm]["bundle"], study["arms"][arm]["recipe"]
    derived = export_event._study_recipe_catalog(bundle, recipe)
    assert derived.content_fingerprint == recipe.manifest.inputs["catalog_fingerprint"]


def test_a_compressed_bundle_is_read_on_demand_and_its_storms_never_hashed(tmp_path, monkeypatch):
    from stochastics.catalog.catalog import StormCatalog
    from stochastics.recipe.parquet import write_recipe
    from stochastics.recipe.study import compose_study_recipe, read_study_bundle

    import stochastics_plugin.actions.export_event as export_event

    # The study's own codec (zstd frames): every storm is a frame decoded when read. An SOP v1 export (no seasonal
    # weights, so no re-rating hashes an intermediate) hashes no storm at all and decodes only the storms it places.
    folder = write_bundle(tmp_path / "bundles", arm="sop-v1", shg=True, codec="zstd-f32", name="zstd")
    write_bundle_index(folder)
    store = tmp_path / "stores"
    target = store / "FFRD" / DATA / "bundles" / "zstd"
    for entry in json.loads((folder / ".files.json").read_text("utf-8"))["files"]:
        (target / entry["path"]).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(folder / entry["path"], target / entry["path"])
    shutil.copyfile(folder / ".files.json", target / ".files.json")
    recipe = compose_study_recipe(read_study_bundle(folder), layout="naive", grid=GRID_DECLARATION,
                                  master_seed=SEED, events=6).recipe
    written = store / "FFRD" / OUTPUT / "recipes" / "zstd"
    write_recipe(written, recipe)
    (written / DIRECTORY_INDEX).write_bytes(canonical_json(directory_index(written)))
    hashed = []
    original = StormCatalog._fingerprint
    monkeypatch.setattr(StormCatalog, "_fingerprint", lambda self, *a, **k: hashed.append(1) or original(self, *a, **k))
    export_event._STUDY_CACHE.clear()
    _run(_document("zstd", ["dss-precipitation", "storms-csv"], "zstd", bundle="zstd"), {"store": store},
         tmp_path / "work")
    entry = next(iter(export_event._STUDY_CACHE.values()))
    assert all(storm.is_on_demand for storm in entry["catalog"].storms)
    assert hashed == []


def test_a_bundle_file_rewritten_in_place_is_never_served_from_the_cache(study, tmp_path):
    from types import SimpleNamespace

    import stochastics_plugin.actions.export_event as export_event

    # Same folder, one file changed: its SHA-256 no longer matches the recipe's record, so the read refuses it rather
    # than reusing the entry the unchanged folder left.
    folder = tmp_path / "copy"
    shutil.copytree(study["arms"]["sop-v1"]["folder"], folder)
    context = SimpleNamespace(inputs={"study_bundle": folder}, input=lambda name: folder, summary={})
    recipe = study["arms"]["sop-v1"]["recipe"]
    export_event._STUDY_CACHE.clear()
    assert export_event._read_bundle(context, recipe) is not None
    weights = folder / "geometry.npz"
    data = dict(np.load(weights))
    data["sub0_weights"] = data["sub0_weights"] * 0.5
    np.savez(weights, **data)
    with pytest.raises(InputError, match="not the bundle"):
        export_event._read_bundle(context, recipe)
