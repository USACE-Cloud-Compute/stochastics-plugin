"""Isopercentile normalization through the actions: ``prepare`` normalizes, ``export-event`` applies it exactly once.

``payloads/isopercentile.payload.json`` normalizes the shg-storms catalog by ``normal-grid.tif`` in ``prepare``,
samples the normalized blob and exports one event's DSS storm. The tests compare every product with the direct
Stochastics calls (``read_normal_grid``, ``normalize_catalog``, ``storm_displacement``, ``normalized_storm_block``,
``require_bias_grid_file``) and check each refusal that keeps the ratio from being applied twice or never.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import SHG_DATA, SHG_FIXTURE, SHG_OUTPUT, payload_document, seed_shg_store, write_payload

pytestmark = pytest.mark.engine

PREPARE = f"{SHG_OUTPUT}/prepare"
MM_CATALOG = "{ATTR::scenario}/data/catalog/shg-storms-mm.stormcat"


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _document(catalog: str | None = None, applied_by: str | None = None) -> dict[str, Any]:
    """The isopercentile payload, on another source catalog or applier (the sampling attributes follow the unit).

    These tests compare with the engine's normalization by the normal grid on the catalog grid itself, so they read
    it without a margin (``normal_grid_margin_cells: 0``); every moved storm then leaves the normal grid and their
    exports leave the moved-off cells unscaled (``unit_ratio``). The payload's own route (a margin of the storms'
    reach under ``refuse``) is tested separately.
    """
    document = payload_document("isopercentile")
    prepare, sample, export = document["actions"]
    if catalog is not None:
        prepare["inputs"][0]["paths"]["default"] = catalog
        sample["attributes"]["unit_system"] = "Metric"
        export["attributes"]["normalization_outside_grid"] = "unit_ratio"
        for action in (prepare, export):
            action["attributes"]["normal_grid_margin_cells"] = "0"
    if applied_by is not None:
        prepare["attributes"]["normalization_applied_by"] = applied_by
    return document


def _engine(catalog_name: str, applied_by: str = "stochastics") -> dict[str, Any]:
    """The direct engine normalization of a fixture catalog by the fixture normal grid."""
    from stochastics.catalog.blob import load_blob
    from stochastics.normalization import normalize_catalog, read_normal_grid

    catalog, header, data_valid = load_blob(SHG_FIXTURE / catalog_name)
    normal = read_normal_grid(SHG_FIXTURE / "normal-grid.tif", catalog.grid, duration_hours=72.0,
                              annual_exceedance_probability=0.01, units="in")
    result = normalize_catalog(catalog, normal, applied_by=applied_by)
    return {"source": catalog, "header": header, "data_valid": data_valid, "normal": normal, "result": result}


def _region(catalog: Any, data_valid: Any) -> Any:
    """The valid-placement region of the fixture watershed and domain, by the engine's own calls."""
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.geometry.spatial import rasterize, valid_placements

    polygons = [read_geojson_polygon(SHG_FIXTURE / name, source_crs="EPSG:5070", target_crs=catalog.grid.crs)
                for name in ("watershed.geojson", "transposition-domain.geojson")]
    watershed, domain = (rasterize(polygon, catalog.grid) for polygon in polygons)
    return valid_placements(watershed, domain.restrict(data_valid))


@pytest.fixture(scope="module")
def chain(tmp_path_factory) -> dict[str, Any]:
    """prepare, sample-events and export-event of the payload on the millimetre catalog."""
    root = tmp_path_factory.mktemp("isopercentile")
    store_root = root / "stores"
    store = seed_shg_store(store_root)
    outcomes = _run(_document(MM_CATALOG), store_root, root / "work")
    return {"root": root, "store_root": store_root, "store": store, "outcomes": outcomes,
            "engine": _engine("shg-storms-mm.stormcat")}


def _moved_event(chain) -> tuple[int, int, tuple[int, int], int]:
    """A routed event whose placement moves its storm: (event index, storm, displacement, placement)."""
    from stochastics.normalization import storm_displacement
    from stochastics.recipe.parquet import read_recipe

    engine = chain["engine"]
    region = _region(engine["result"].catalog, engine["data_valid"])
    columns = read_recipe(chain["store"] / SHG_OUTPUT / "recipes" / "shg-normalized").events().columns
    for row in range(len(columns["event_index"])):
        placement = int(columns["placement_index"][row])
        displacement = storm_displacement(region, placement)
        if int(columns["status"][row]) == 0 and displacement != (0, 0):
            return int(columns["event_index"][row]), int(columns["storm_index"][row]), displacement, placement
    raise AssertionError("no routed event moves its storm")


def _export(chain, tmp_path: Path, name: str, **attributes: Any) -> tuple[Any, Path]:
    """Run the payload's export-event alone with changed attributes; return its outcome and output folder."""
    document = _document(MM_CATALOG)
    document["actions"] = [document["actions"][2]]
    action = document["actions"][0]
    action["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/events/{name}"
    action["attributes"]["first_event_number"] = "0"  # event_index names the recipe's row
    for key, value in attributes.items():
        if key == "inputs":
            value(action["inputs"])
        elif value is None:
            action["attributes"].pop(key, None)
        else:
            action["attributes"][key] = value
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    return outcome, chain["store"] / SHG_OUTPUT / "events" / name


def _source_catalog_input(inputs: list[dict[str, Any]]) -> None:
    inputs.append({"name": "source_catalog", "paths": {"default": MM_CATALOG}, "data_paths": {}, "store_name": "FFRD"})


def _raw_grids(chain, storm_index: int) -> Any:
    """The engine's unadjusted SHG grids of a storm (the source catalog block in millimetres)."""
    from stochastics.exports.dss import grids_from_extracted_storm
    from stochastics.gridded.mirror.extract import SHG_CELL_SIZE, ExtractedStorm

    engine = chain["engine"]
    source = engine["source"]
    storm = source.storms[storm_index]
    rows, columns = storm.shape[1:]
    observed = np.asarray(engine["data_valid"][storm.footprint_row:storm.footprint_row + rows,
                                               storm.footprint_column:storm.footprint_column + columns], dtype=bool)
    extracted = ExtractedStorm(start=np.datetime64(storm.storm_date, "s"), depths=storm.block,
                               lower_left_x=round(source.grid.origin_x / SHG_CELL_SIZE) + storm.footprint_column,
                               lower_left_y=round(source.grid.origin_y / SHG_CELL_SIZE) + storm.footprint_row,
                               observed=observed, fill_cells=storm.steps * int(np.count_nonzero(~observed)),
                               depth_unit="mm")
    return grids_from_extracted_storm(extracted)


def _cells_of_grids(grids: Any) -> dict[str, np.ndarray]:
    """The DSS cells of SHG grids, in step order (the undefined value where a cell is NaN)."""
    from stochastics.exports.dss import DSS_UNDEFINED, grid_pathname

    return {grid_pathname("precipitation", stamp, "shg storms"):
            np.where(np.isnan(grids.values[step]), DSS_UNDEFINED, grids.values[step]).astype(np.float32)
            for step, stamp in enumerate(grids.stamps)}


def _expected_cells(chain, storm_index: int) -> dict[str, np.ndarray]:
    """The DSS cells of a storm as the engine writes them unadjusted."""
    return _cells_of_grids(_raw_grids(chain, storm_index))


def _normalized_reference(chain, storm_index: int, displacement: tuple[int, int]) -> dict[str, np.ndarray]:
    """The engine's ``normalized_shg_grids`` of the storm as DSS cells, checked against ``normalized_storm_block``.

    The grid-level scaling equals the block-level one bit for bit on every cell with data.
    """
    from stochastics.normalization import normalized_shg_grids, normalized_storm_block

    engine = chain["engine"]
    record = engine["result"].record
    grids = normalized_shg_grids(_raw_grids(chain, storm_index), engine["source"], storm_index, displacement,
                                 engine["normal"], record, outside_grid="unit_ratio")
    block = normalized_storm_block(engine["source"], storm_index, displacement, engine["normal"], record,
                                   outside_grid="unit_ratio")
    data = ~np.isnan(grids.values)
    assert np.array_equal(grids.values[data].view(np.uint64), block[data].view(np.uint64))
    return _cells_of_grids(grids)


def _cells_of(path: Path) -> dict[str, np.ndarray]:
    from tests.test_export_formats import _dss_cells

    return _dss_cells(path)


def _assert_cells(path: Path, expected: dict[str, np.ndarray]) -> None:
    cells = _cells_of(path)
    assert sorted(cells) == sorted(expected)
    for pathname, values in expected.items():
        assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname


def test_prepare_writes_the_engine_normalized_catalog_and_its_record(chain) -> None:
    from stochastics.catalog.blob import load_blob, read_blob_header

    from stochastics_plugin.actions.prepare import normalization_record_text

    result = chain["engine"]["result"]
    assert [o.status for o in chain["outcomes"]] == ["computed", "computed", "computed"]
    blob = chain["store"] / PREPARE / "shg-normalized.stormcat"
    catalog, header, data_valid = load_blob(blob)
    assert catalog.content_fingerprint == result.catalog.content_fingerprint == \
        result.record.normalized_catalog_fingerprint
    assert np.array_equal(catalog.climatology_adjustment, chain["engine"]["normal"].values)
    assert [e.source_rank for e in header] == [e.source_rank for e in chain["engine"]["header"]]
    assert np.array_equal(data_valid, chain["engine"]["data_valid"])
    assert "isopercentile-normalized (record shg-normalized.isopercentile.json)" in \
        read_blob_header(blob).provenance["selection"]
    record = chain["store"] / PREPARE / "shg-normalized.isopercentile.json"
    assert record.read_text(encoding="utf-8") == normalization_record_text(result.record)
    document = json.loads(record.read_text(encoding="utf-8"))
    assert document["contract"] == "stochastics.normalization.isopercentile" and document["applied_by"] == "stochastics"
    assert document["normal_grid_source"] == "normal-grid.tif"
    summary = chain["outcomes"][0].summary
    assert summary["catalog_content_fingerprint"] == result.catalog.content_fingerprint
    assert summary["normalization"]["normalized_catalog_fingerprint"] == result.catalog.content_fingerprint


def test_sample_events_samples_the_normalized_catalog(chain) -> None:
    from stochastics.recipe.parquet import read_recipe

    recipe = read_recipe(chain["store"] / SHG_OUTPUT / "recipes" / "shg-normalized")
    assert recipe.manifest.inputs["catalog_fingerprint"] == chain["engine"]["result"].catalog.content_fingerprint


def test_dss_is_scaled_by_the_ratio_of_the_event_placement(chain, tmp_path: Path) -> None:
    """applied_by stochastics, re-extracted from the cache: the cells of normalized_storm_block, bit for bit."""
    event, storm, displacement, _ = _moved_event(chain)
    outcome, folder = _export(chain, tmp_path, "scaled-cache", event_index=str(event))
    assert outcome.summary["dss"]["normalized_by"] == "stochastics"
    path = folder / "dss-precipitation" / outcome.summary["dss"]["file"]
    _assert_cells(path, _normalized_reference(chain, storm, displacement))
    raw = _expected_cells(chain, storm)
    assert any(not np.array_equal(values, raw[name]) for name, values in _cells_of(path).items())


def test_a_storm_moved_off_the_grid_is_refused_by_default(chain, tmp_path: Path) -> None:
    event, _, _, _ = _moved_event(chain)
    with pytest.raises(ConfigurationError, match="move outside the grid"):
        _export(chain, tmp_path, "off-grid", event_index=str(event), normalization_outside_grid=None)
    with pytest.raises(ConfigurationError, match="outside the grid"):
        _export(chain, tmp_path, "off-grid-catalog", event_index=str(event), normalization_outside_grid=None,
                dss_grid_source="catalog", inputs=_source_catalog_input)


def test_dss_from_the_source_catalog_equals_the_cache_route(chain, tmp_path: Path) -> None:
    """dss_grid_source catalog reads the unadjusted source_catalog block and scales it the same way, bit for bit."""
    event, storm, displacement, _ = _moved_event(chain)
    outcome, folder = _export(chain, tmp_path, "scaled-catalog", event_index=str(event), dss_grid_source="catalog",
                              inputs=_source_catalog_input)
    path = folder / "dss-precipitation" / outcome.summary["dss"]["file"]
    _assert_cells(path, _normalized_reference(chain, storm, displacement))
    (tmp_path / "cache").mkdir()
    cached, cache_folder = _export(chain, tmp_path / "cache", "scaled-cache-again", event_index=str(event))
    _assert_cells(path, _cells_of(cache_folder / "dss-precipitation" / cached.summary["dss"]["file"]))


def test_the_payload_event_is_exported(chain) -> None:
    outcome = chain["outcomes"][2]
    assert outcome.summary["normalization"] == {"applied_by": "stochastics", "hms_applies_bias_grid": False}
    assert outcome.summary["files"] == [f"dss-precipitation/{outcome.summary['dss']['file']}"]


@pytest.fixture(scope="module")
def hec_hms_record(chain) -> Path:
    """prepare with applied_by hec_hms: the same normalized catalog, a record naming HEC-HMS as the applier."""
    document = _document(MM_CATALOG, applied_by="hec_hms")
    document["actions"] = [document["actions"][0]]
    for output in document["actions"][0]["outputs"]:
        output["paths"] = {key: path.replace("shg-normalized", "shg-hec-hms") for key, path in output["paths"].items()}
    outcome, = _run(document, chain["store_root"], chain["root"] / "work-hec-hms")
    assert outcome.summary["normalization"]["normalized_catalog_fingerprint"] == \
        chain["engine"]["result"].catalog.content_fingerprint
    return chain["store"] / PREPARE / "shg-hec-hms.isopercentile.json"


def _hec_hms_inputs(inputs: list[dict[str, Any]]) -> None:
    record = next(source for source in inputs if source["name"] == "normalization_record")
    record["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/prepare/shg-hec-hms.isopercentile.json"


def test_hec_hms_gets_the_raw_storm_and_the_unscaled_bias_grid(chain, hec_hms_record, tmp_path: Path) -> None:
    from stochastics.normalization import IsopercentileNormalization, require_bias_grid_file

    record = IsopercentileNormalization.from_dict(json.loads(hec_hms_record.read_text(encoding="utf-8")))
    assert record.applied_by == "hec_hms"
    event, storm, _, _ = _moved_event(chain)
    outcome, folder = _export(chain, tmp_path, "hec-hms", event_index=str(event), hms_applies_bias_grid="true",
                              export_formats='["dss-precipitation", "hms-bias-grid"]', inputs=_hec_hms_inputs)
    _assert_cells(folder / "dss-precipitation" / outcome.summary["dss"]["file"], _expected_cells(chain, storm))
    staged = folder / "hms-bias-grid" / "normal-grid.tif"
    assert staged.read_bytes() == (SHG_FIXTURE / "normal-grid.tif").read_bytes()
    require_bias_grid_file(record, staged)
    assert outcome.summary["hms_bias_grid"]["sha256"] == record.normal_grid_file_sha256


def test_another_bias_grid_file_is_refused(chain, hec_hms_record, tmp_path: Path) -> None:
    other = chain["store"] / SHG_DATA / "normal" / "other-grid.tif"
    shutil.copyfile(SHG_FIXTURE / "normal-grid.tif", other)
    with other.open("ab") as handle:
        handle.write(b"\0")

    def inputs(sources: list[dict[str, Any]]) -> None:
        _hec_hms_inputs(sources)
        grid = next(source for source in sources if source["name"] == "normal_grid")
        grid["paths"]["default"] = "{ATTR::scenario}/data/normal/other-grid.tif"

    with pytest.raises(ConfigurationError, match="not the normal-grid file"):
        _export(chain, tmp_path, "other-grid", hms_applies_bias_grid="true", export_formats='["hms-bias-grid"]',
                event_index=None, inputs=inputs)


@pytest.mark.parametrize(("attributes", "hec_hms", "match"), [
    ({"hms_applies_bias_grid": "true"}, False, "applied twice"),
    ({"hms_applies_bias_grid": "false"}, True, "does not apply one"),
    ({"export_formats": '["hms-bias-grid"]', "event_index": None}, False, "HEC-HMS must receive no bias grid"),
])
def test_the_ratio_is_applied_exactly_once(chain, hec_hms_record, tmp_path: Path, attributes: dict, hec_hms: bool,
                                           match: str) -> None:
    if hec_hms:
        attributes = {**attributes, "inputs": _hec_hms_inputs}
    with pytest.raises(ConfigurationError, match=match):
        _export(chain, tmp_path, "refused", **attributes)


def test_a_normalized_catalog_without_its_record_is_refused(chain, tmp_path: Path) -> None:
    def inputs(sources: list[dict[str, Any]]) -> None:
        sources[:] = [source for source in sources if source["name"] != "normalization_record"]

    with pytest.raises(ConfigurationError, match="normalization_record"):
        _export(chain, tmp_path, "no-record", hms_applies_bias_grid=None, inputs=inputs)


def test_the_bias_grid_attribute_is_required_with_a_record(chain, tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="hms_applies_bias_grid"):
        _export(chain, tmp_path, "no-attribute", hms_applies_bias_grid=None)


def test_normalizing_a_normalized_catalog_is_refused(chain, tmp_path: Path) -> None:
    document = _document()
    document["actions"] = [document["actions"][0]]
    prepare = document["actions"][0]
    prepare["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/prepare/shg-normalized.stormcat"
    for output in prepare["outputs"]:
        output["paths"] = {key: value.replace("shg-normalized", "twice") for key, value in output["paths"].items()}
    with pytest.raises(ConfigurationError, match="twice"):
        _run(document, chain["store_root"], tmp_path / "work")


def test_a_record_of_another_catalog_is_an_input_error(chain, tmp_path: Path) -> None:
    engine = _engine("shg-storms.stormcat")
    from stochastics_plugin.actions.prepare import normalization_record_text

    path = chain["store"] / SHG_DATA / "normal" / "inch.isopercentile.json"
    path.write_text(normalization_record_text(engine["result"].record), encoding="utf-8", newline="\n")

    def inputs(sources: list[dict[str, Any]]) -> None:
        record = next(source for source in sources if source["name"] == "normalization_record")
        record["paths"]["default"] = "{ATTR::scenario}/data/normal/inch.isopercentile.json"

    with pytest.raises(InputError, match="not the normalized catalog the normalization record names"):
        _export(chain, tmp_path, "other-record", inputs=inputs)


def test_a_wrong_source_catalog_is_an_input_error(chain, tmp_path: Path) -> None:
    def inputs(sources: list[dict[str, Any]]) -> None:
        sources.append({"name": "source_catalog", "paths": {"default": "{ATTR::scenario}/data/catalog/"
                                                                       "shg-storms.stormcat"},
                        "data_paths": {}, "store_name": "FFRD"})

    with pytest.raises(InputError, match="not the unadjusted catalog"):
        _export(chain, tmp_path, "wrong-source", dss_grid_source="catalog", inputs=inputs)


def test_prepare_needs_the_normalization_attributes_and_output(chain, tmp_path: Path) -> None:
    document = _document(MM_CATALOG)
    document["actions"] = [document["actions"][0]]
    prepare = document["actions"][0]
    del prepare["attributes"]["normalization_applied_by"]
    prepare["outputs"] = [prepare["outputs"][0]]
    with pytest.raises(ConfigurationError) as caught:
        _run(document, chain["store_root"], tmp_path / "work")
    assert "normalization_applied_by" in str(caught.value) and "normalized_catalog" in str(caught.value)


def test_the_inch_payload_runs_end_to_end(tmp_path: Path) -> None:
    """The sample payload as written (inch catalog, re-extraction in millimetres) computes and then skips."""
    store_root = tmp_path / "stores"
    seed_shg_store(store_root)
    outcomes = _run(payload_document("isopercentile"), store_root, tmp_path / "work")
    assert [o.status for o in outcomes] == ["computed", "computed", "computed"]
    assert outcomes[2].summary["dss"]["normalized_by"] == "stochastics"
    again = _run(payload_document("isopercentile"), store_root, tmp_path / "work-again")
    assert [o.status for o in again] == ["skipped", "skipped", "skipped"]


def _every_event_exports(tmp_path: Path, catalog_name: str, margin: str | None) -> dict[str, Any]:
    """prepare and sample-events of the payload on a catalog, then export-event of every event under refuse."""
    from stochastics.catalog.blob import load_blob
    from stochastics.normalization import storm_displacement
    from stochastics.recipe.parquet import read_recipe

    document = payload_document("isopercentile")
    prepare, sample, export = document["actions"]
    assert export["attributes"]["normalization_outside_grid"] == "refuse"
    prepare["inputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/data/catalog/{catalog_name}"
    if margin is not None:
        prepare["attributes"]["normal_grid_margin_cells"] = margin
    store_root = tmp_path / "stores"
    store = seed_shg_store(store_root)
    document["actions"] = [prepare, sample]
    outcomes = _run(document, store_root, tmp_path / "work")
    catalog, _, data_valid = load_blob(SHG_FIXTURE / catalog_name)
    region = _region(catalog, data_valid)
    columns = read_recipe(store / SHG_OUTPUT / "recipes" / "shg-normalized").events().columns
    exports = {}
    for row, event in enumerate(columns["event_index"]):
        displacement = storm_displacement(region, int(columns["placement_index"][row]))
        single = payload_document("isopercentile")
        single["actions"] = [single["actions"][2]]
        action = single["actions"][0]
        if margin is not None:
            action["attributes"]["normal_grid_margin_cells"] = margin
        action["attributes"].update({"event_index": str(int(event)), "first_event_number": "0"})
        action["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/events/every-{event}"
        outcome, = _run(single, store_root, tmp_path / f"work-{event}")
        assert outcome.summary["dss"]["normalized_by"] == "stochastics"
        exports[int(event)] = {"displacement": displacement, "storm": int(columns["storm_index"][row]),
                               "file": store / SHG_OUTPUT / "events" / f"every-{event}" / "dss-precipitation" /
                               outcome.summary["dss"]["file"], "margin": outcome.summary.get(
                                   "normal_grid_margin_cells")}
    return {"prepare": outcomes[0], "exports": exports, "catalog": catalog, "data_valid": data_valid,
            "region": region}


def test_the_wide_catalog_keeps_every_move_on_its_own_grid(tmp_path: Path) -> None:
    """With refuse and no margin, every event of the wide catalog exports: no moved footprint leaves its grid."""
    from stochastics.normalization import read_normal_grid

    run = _every_event_exports(tmp_path, "shg-storms-wide.stormcat", "0")
    # The normal grid covers the wide catalog grid (read_normal_grid refuses a grid it does not cover).
    read_normal_grid(SHG_FIXTURE / "normal-grid.tif", run["catalog"].grid, duration_hours=72.0,
                     annual_exceedance_probability=0.01, units="in")
    assert any(item["displacement"] != (0, 0) for item in run["exports"].values())


def test_a_covering_grid_catalog_runs_under_refuse_with_a_margin_widened_normal_grid(tmp_path: Path) -> None:
    """The payload as written: the narrow catalog, the normal grid widened by the storms' reach, refuse.

    Every event exports, and a moved storm's DSS equals the engine's normalized_shg_grids by the margin-widened
    normal grid (cells moved off the catalog grid scaled by the normal depths of their new cells).
    """
    from stochastics.normalization import normalize_catalog, normalized_shg_grids, read_normal_grid

    from stochastics_plugin.actions._engine import storm_reach

    run = _every_event_exports(tmp_path, "shg-storms.stormcat", None)
    catalog = run["catalog"]
    reach = storm_reach(run["region"])
    assert reach > 0 and run["prepare"].summary["normalization"]["normal_grid_margin_cells"] == reach
    normal = read_normal_grid(SHG_FIXTURE / "normal-grid.tif", catalog.grid, duration_hours=72.0,
                              annual_exceedance_probability=0.01, units="in", margin_cells=reach)
    result = normalize_catalog(catalog, normal, applied_by="stochastics")
    record = result.record
    assert run["prepare"].summary["normalization"]["normal_grid_fingerprint"] == record.normal_grid_fingerprint
    moved = [item for item in run["exports"].values() if item["displacement"] != (0, 0)]
    assert moved and all(item["margin"] == reach for item in moved)
    from stochastics.exports.dss import grids_from_extracted_storm
    from stochastics.gridded.cache import ChunkCache
    from stochastics.gridded.mirror.extract import StormExtractor, read_sampling_map

    sampling_map = read_sampling_map(SHG_FIXTURE / "shg.shg4k")
    for item in moved:
        storm = catalog.storms[item["storm"]]
        with StormExtractor(ChunkCache(SHG_FIXTURE / "aorc-cache"), sampling_map, duration_hours=6,
                            depth_unit="mm") as extractor:
            raw = grids_from_extracted_storm(extractor.extract(np.datetime64(storm.storm_date, "s")))
        grids = normalized_shg_grids(raw, result.catalog, item["storm"], item["displacement"], normal, record,
                                     outside_grid="refuse")
        expected = _cells_of_grids(grids)
        cells = _cells_of(item["file"])
        assert sorted(cells) == sorted(expected)
        for pathname, values in expected.items():
            assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname


def test_the_default_normal_grid_margin_is_the_engines_storm_reach(spy) -> None:
    from stochastics.catalog.blob import load_blob

    from stochastics_plugin.actions._engine import normal_grid_margin

    calls = spy("stochastics.normalization", "storm_reach")
    catalog, _, data_valid = load_blob(SHG_FIXTURE / "shg-storms.stormcat")
    region = _region(catalog, data_valid)
    margin = normal_grid_margin({}, region)
    assert len(calls) == 1 and calls[0][0][0] is region and margin > 0
    assert normal_grid_margin({"normal_grid_margin_cells": 2}, region) == 2 and len(calls) == 1


def test_a_mean_annual_maximum_grid_records_no_aep(chain, tmp_path: Path) -> None:
    document = _document()
    document["actions"] = [document["actions"][0]]
    prepare = document["actions"][0]
    for output in prepare["outputs"]:
        output["paths"] = {key: value.replace("shg-normalized", "index") for key, value in output["paths"].items()}
    prepare["attributes"]["normal_grid_statistic"] = "mean-annual-maximum"
    with pytest.raises(ConfigurationError, match="annual_exceedance_probability"):
        _run(document, chain["store_root"], tmp_path / "with-aep")
    del prepare["attributes"]["normal_grid_annual_exceedance_probability"]
    _run(document, chain["store_root"], tmp_path / "work")
    output = next(o for o in prepare["outputs"] if o["name"] == "normalized_catalog")
    path = next((chain["store_root"]).rglob(output["paths"]["record"].rsplit("/", 1)[-1]))
    record = json.loads(path.read_text("utf-8"))
    assert (record["producer_version"], record["statistic"], record["annual_exceedance_probability"]) == (
        "2.0", "mean-annual-maximum", None)
