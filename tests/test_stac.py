"""STAC metadata through the actions: build-catalog's stormhub tree and export-event's checksummed event item.

build-catalog runs with its archive commands replaced by a recorder (no network): ``fetch`` fills the cache with the
committed shg-storms AORC cache, ``stats`` and ``rank`` write stormhub tables for the fixture storms, and ``catalog``
copies the shg-storms inch blob. The domain is a scan geometry whose kernel footprints at the valid stride-4
placements form one polygon (the fixture's own geometry has disjoint ones, so stormhub would build no valid region);
its grid takes the fixture store's coordinates, so the engine's ``statistics_grid`` accepts it and checks the valid
transposition region. Every document is compared with ``stochastics.exports.stac`` writing the same values directly.
"""

from __future__ import annotations

import dataclasses
import datetime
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

CATALOG = f"{SHG_OUTPUT}/catalog"
CREATED = "2026-10-22T09:00:00"
STORM_DATES = ("1980-05-01T03", "1980-05-01T20", "1980-05-02T10")
STATISTICS = {"1980-05-01T00": ("0.05", "0.2", "0.41", "-105.97083333333333", "37.020833333333336"),
              "1980-05-01T03": ("0.12", "0.53", "1.07", "-105.9625", "37.0375"),
              "1980-05-01T20": ("0.08", "0.47", "0.98", "-105.95416666666667", "37.029166666666667"),
              "1980-05-02T10": ("0.21", "0.61", "1.22", "-105.94583333333334", "37.045833333333334")}
LONLAT_WATERSHED = [[-105.98, 37.01], [-105.95, 37.01], [-105.95, 37.04], [-105.98, 37.04], [-105.98, 37.01]]
LONLAT_DOMAIN = [[-106.0, 37.0], [-105.9, 37.0], [-105.9, 37.083], [-106.0, 37.083], [-106.0, 37.0]]


def _stats_text() -> str:
    lines = ["storm_date,min,mean,max,x,y"] + [",".join((date, *values)) for date, values in STATISTICS.items()]
    return "\r\n".join(lines) + "\r\n"


class CatalogRecorder:
    """Stands in for ``stochastics.cli.gridded.run_command`` over the shg-storms fixture, with stormhub tables."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, argv, out) -> int:
        self.commands.append(list(argv))
        option = dict(zip(argv[1::2], argv[2::2], strict=False))
        if argv[0] == "fetch" and "--yes" in argv:
            shutil.copytree(SHG_FIXTURE / "aorc-cache", option["--cache-dir"], dirs_exist_ok=True)
        elif argv[0] == "stats":
            Path(option["--out"]).write_bytes(_stats_text().encode("utf-8"))
        elif argv[0] == "rank":
            Path(option["--out"]).write_bytes(b"storm_date,mean,min,max,por_rank,annual_rank\r\n"
                                              b"1980-05-02T10,0.61,0.21,1.22,1,1\r\n")
        elif argv[0] == "catalog":
            shutil.copyfile(SHG_FIXTURE / "shg-storms.stormcat", option["--out"])
        print(f"recorded {argv[0]}", file=out)
        return 0


@pytest.fixture
def recorder(monkeypatch) -> CatalogRecorder:
    import stochastics.cli.gridded as archive

    recorded = CatalogRecorder()
    monkeypatch.setattr(archive, "run_command", recorded)
    return recorded


def _stac_geometry() -> Any:
    """A scan geometry on the fixture store's grid whose 5-by-5 kernel at three stride-4 placements forms an L."""
    from stochastics.gridded.cache import ChunkCache
    from stochastics.gridded.scan_geometry import BinaryKernel, FractionKernel, ScanGeometry, read_geometry
    from stochastics.gridded.stamps import read_store_coordinates

    base = read_geometry(SHG_FIXTURE / "shg.geometry")
    coordinates = read_store_coordinates(ChunkCache(SHG_FIXTURE / "aorc-cache"), 1980)
    latitude, longitude = coordinates.latitude, coordinates.longitude
    # rioxarray's resolution of the grid's own coordinates, which stormhub's transform uses.
    grid = dataclasses.replace(base.grid, lat_first=float(latitude[0]), lon_first=float(longitude[0]),
                               resolution_x=float((longitude[-1] - longitude[0]) / (longitude.size - 1)),
                               resolution_y=float((latitude[-1] - latitude[0]) / (latitude.size - 1)))
    mask = np.ones((5, 5), dtype=bool)
    placements = np.ones((6, 8), dtype=bool)
    stride4 = np.zeros(placements.shape, dtype=bool)
    stride4[0, 0] = stride4[0, 4] = stride4[4, 0] = True
    return ScanGeometry(grid=grid, domain=base.domain, watershed=base.watershed, probe=base.probe,
                        valid_cells=base.valid_cells,
                        binary=BinaryKernel(mask=mask, row0=0, col0=0, valid_full=placements, valid_stride4=stride4),
                        fraction=FractionKernel(weights=mask.astype(np.float64), row0=0, col0=0, weight_sum=25.0,
                                            valid_full=placements),
                        watershed_centroid=base.watershed_centroid), coordinates


def _polygon_file(path: Path, ring: list[list[float]]) -> None:
    path.write_text(json.dumps({"type": "FeatureCollection", "features": [
        {"type": "Feature", "properties": {}, "geometry": {"type": "Polygon", "coordinates": [ring]}}]}),
        encoding="utf-8")


def _seed(store_root: Path) -> Path:
    """The shg-storms store with the STAC geometry and the longitude-latitude polygons."""
    from stochastics.gridded.scan_geometry import write_geometry

    from stochastics_plugin.checkpoint import DIRECTORY_INDEX, canonical_json, directory_index

    store = seed_shg_store(store_root)
    geometry, _ = _stac_geometry()
    target = store / SHG_DATA / "domain" / "stac.geometry"
    write_geometry(target, geometry)
    (target / DIRECTORY_INDEX).write_bytes(canonical_json(directory_index(target)))
    _polygon_file(store / SHG_DATA / "geometry" / "watershed-lonlat.geojson", LONLAT_WATERSHED)
    _polygon_file(store / SHG_DATA / "geometry" / "domain-lonlat.geojson", LONLAT_DOMAIN)
    return store


def _build_document(**attributes: Any) -> dict[str, Any]:
    """build-catalog over the STAC geometry with the stac output and its polygons."""
    document = payload_document("build-catalog")
    document["attributes"]["study"] = "shg-storms-fixture"
    document["inputs"] = [
        {"name": "domain", "paths": {"geometry": "{ATTR::scenario}/data/domain/stac.geometry",
                                     "sampling_map": "{ATTR::scenario}/data/domain/shg.shg4k"},
         "data_paths": {}, "store_name": "FFRD"},
        {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed-lonlat.geojson"},
         "data_paths": {}, "store_name": "FFRD"},
        {"name": "transposition_domain", "paths": {"default": "{ATTR::scenario}/data/geometry/domain-lonlat.geojson"},
         "data_paths": {}, "store_name": "FFRD"}]
    document["outputs"][0]["paths"] = {
        "default": "{ATTR::scenario}/{ATTR::output_root}/catalog/shg.catalog",
        "reports": "{ATTR::scenario}/{ATTR::output_root}/catalog/reports",
        "stac": "{ATTR::scenario}/{ATTR::output_root}/catalog/stac"}
    action = document["actions"][0]["attributes"]
    action.update({"catalog_name": "shg", "first_window_start": "1980-05-01T00", "last_window_start": "1980-05-02T17",
                   "storm_duration_hours": "6", "storm_count": "3", "include_temperature_chunks": "false",
                   "stac_created_time": CREATED, "stac_watershed_id": "upper", "stac_transposition_region_id": "shg"})
    for name, value in attributes.items():
        if value is None:
            action.pop(name, None)
        else:
            action[name] = value
    return document


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _tree(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != ".files.json"}


@pytest.fixture
def built(tmp_path: Path, recorder) -> dict[str, Any]:
    store_root = tmp_path / "stores"
    store = _seed(store_root)
    outcome, = _run(_build_document(), store_root, tmp_path / "work")
    return {"store_root": store_root, "store": store, "outcome": outcome, "stac": store / CATALOG / "stac"}


def test_build_catalog_writes_the_stormhub_tree_of_its_catalog(built, tmp_path: Path) -> None:
    """The published tree equals stochastics.exports.stac writing the blob's storms and the tables' values."""
    from stochastics.catalog.blob import load_blob
    from stochastics.exports import stac

    from stochastics_plugin.actions._stac import valid_transposition_region

    store = built["store"]
    catalog, header, _ = load_blob(store / CATALOG / "shg.catalog")
    storms = []
    for storm, entry in zip(catalog.storms, header, strict=True):
        minimum, mean, maximum, x, y = STATISTICS[storm.storm_date.strftime("%Y-%m-%dT%H")]
        storms.append(stac.StormItem(rank=entry.source_rank, start=storm.storm_date,
                                     statistics=(float(minimum), float(mean), float(maximum)),
                                     centroid=(float(x), float(y)), thumbnail=False))
    geometry, coordinates = _stac_geometry()
    blob = stac.ExportFile(key="catalog_blob", path=store / CATALOG / "shg.catalog", href="../../shg.catalog",
                           media_type="application/octet-stream", title="shg.catalog",
                           description="The storm catalog blob (stochastics.forcing.catalog-blob) the items "
                                       "describe.")
    expected = tmp_path / "expected"
    stac.write_storm_catalog(
        expected, catalog_id="shg", description="A storm catalog built from AORC by stochastics-plugin build-catalog",
        watershed=stac.HydroDomain("upper", "watershed", {"type": "Polygon", "coordinates": [LONLAT_WATERSHED]},
                                   "Watershed", "Watershed upper"),
        transposition_region=stac.HydroDomain("shg", "transposition_region",
                                              {"type": "Polygon", "coordinates": [LONLAT_DOMAIN]},
                                              "Transposition Region", "Transposition region shg"),
        valid_transposition_region=stac.HydroDomain("shg_valid", "valid_transposition_region",
                                                    valid_transposition_region(geometry, coordinates),
                                                    "Valid Transposition Region",
                                                    "Valid transposition region for upper watershed"),
        duration_hours=6, storms=storms, created=datetime.datetime.fromisoformat(CREATED),
        collection_exports=(blob,))
    shutil.copyfile(store / CATALOG / "reports" / "ranked-storms.csv", expected / "6hr-events" / "ranked-storms.csv")
    published = _tree(built["stac"])
    assert published == _tree(expected)
    assert set(published) >= {"catalog.json", "hydro_domains/upper.json", "hydro_domains/shg.json",
                              "hydro_domains/shg_valid.json", "6hr-events/collection.json", "6hr-events/1/1.json",
                              "6hr-events/2/2.json", "6hr-events/3/3.json", "6hr-events/ranked-storms.csv",
                              "6hr-events/transposed_watershed_centroids.geojson",
                              "6hr-events/max_precip_locations.geojson"}
    summary = built["outcome"].summary["stac"]
    assert summary["items"] == 3 and summary["collection"] == "6hr-events"
    # The fixture geometry records placeholder digests, so the polygons are reported as not the recorded files.
    assert summary["domain_files_recorded_by_geometry"] == {"watershed": False, "transposition_domain": False}


def test_the_catalog_blob_asset_ties_the_tree_to_the_published_blob(built) -> None:
    from stochastics.exports.stac import FILE_EXTENSION, file_checksum

    collection = json.loads((built["stac"] / "6hr-events" / "collection.json").read_text(encoding="utf-8"))
    asset = collection["assets"]["catalog_blob"]
    blob = built["store"] / CATALOG / "shg.catalog"
    assert asset["file:checksum"] == file_checksum(blob) and asset["file:size"] == blob.stat().st_size
    assert (built["stac"] / "6hr-events" / asset["href"]).resolve() == blob.resolve()
    assert collection["stac_extensions"] == [FILE_EXTENSION]
    item = json.loads((built["stac"] / "6hr-events" / "1" / "1.json").read_text(encoding="utf-8"))
    assert item["properties"]["start_datetime"] == "1980-05-01T03:00:00Z"  # source rank 1 of the fixture blob
    assert item["properties"]["aorc:statistics"] == {"min": 0.12, "mean": 0.53, "max": 1.07, "units": "inches"}
    assert item["geometry"] == {"type": "Point", "coordinates": [-105.9625, 37.0375]}
    assert "aorc:transform" not in item["properties"] and "thumbnail" not in item["assets"]
    assert item["bbox"] == json.loads((built["stac"] / "hydro_domains" / "shg_valid.json").read_text(
        encoding="utf-8"))["bbox"]


def test_the_valid_transposition_region_is_the_engine_statistics_region() -> None:
    """The polygon's all-touched mask on the statistics grid is the region the engine's statistics_grid builds."""
    import rasterio.features
    import shapely.geometry
    from affine import Affine
    from stochastics.gridded.mirror.stats import statistics_grid

    from stochastics_plugin.actions._stac import valid_transposition_region

    geometry, coordinates = _stac_geometry()
    polygon = valid_transposition_region(geometry, coordinates)
    grid = statistics_grid(geometry, coordinates)
    mask = rasterio.features.geometry_mask([shapely.geometry.shape(polygon)], out_shape=grid.shape,
                                           transform=Affine(*grid.transform), all_touched=True, invert=True)
    assert np.array_equal(mask, grid.region) and not grid.region.all()  # an L, not its bounding box


def test_the_fixture_geometry_has_no_valid_region() -> None:
    import dataclasses

    from stochastics.gridded.scan_geometry import read_geometry

    from stochastics_plugin.actions._stac import valid_transposition_region

    # The fixture geometry's 2-by-3 kernel at its stride-4 placements forms 9 polygons (stormhub refuses it too).
    stac_geometry, coordinates = _stac_geometry()
    geometry = dataclasses.replace(read_geometry(SHG_FIXTURE / "shg.geometry"), grid=stac_geometry.grid)
    with pytest.raises(InputError, match="9 polygons") as caught:
        valid_transposition_region(geometry, coordinates)
    assert caught.value.exit_code == 3


@pytest.mark.parametrize(("change", "error", "match"), [
    ({"stac_created_time": None}, ConfigurationError, "stac_created_time"),
    ({"catalog_source": "stormhub-tree"}, ConfigurationError, "stac output"),
])
def test_the_stac_output_refusals(tmp_path: Path, recorder, change: dict, error: type, match: str) -> None:
    store_root = tmp_path / "stores"
    store = _seed(store_root)
    document = _build_document(**change)
    if change.get("catalog_source") == "stormhub-tree":
        (store / SHG_DATA / "stormhub.zip").write_bytes(b"")
        document["actions"][0]["inputs"] = [{"name": "stormhub_events", "paths": {
            "default": "{ATTR::scenario}/data/stormhub.zip"}, "data_paths": {}, "store_name": "FFRD"}]
        document["inputs"] = [s for s in document["inputs"] if s["name"] != "domain"]
    with pytest.raises(error, match=match):
        _run(document, store_root, tmp_path / "work")


def test_the_stac_output_needs_the_polygons_and_a_statistics_row(tmp_path: Path, recorder, monkeypatch) -> None:
    store_root = tmp_path / "stores"
    _seed(store_root)
    document = _build_document()
    document["inputs"] = [s for s in document["inputs"] if s["name"] != "watershed"]
    with pytest.raises(ConfigurationError, match="watershed"):
        _run(document, store_root, tmp_path / "work")
    monkeypatch.delitem(STATISTICS, "1980-05-01T03")
    with pytest.raises(InputError, match="no row for catalog storm 0"):
        _run(_build_document(), store_root, tmp_path / "work-rows")


# -- export-event: one checksummed item per event -----------------------------------------------------------------


def _export_document(**attributes: Any) -> dict[str, Any]:
    """The HEC payload (sample-events, export-event) with stac-item and the build-catalog tree as catalog_stac."""
    document = payload_document("hec-exports")
    export = document["actions"][1]
    export["attributes"]["export_formats"] = '["storms-csv", "hms-met", "dss-precipitation", "stac-item"]'
    export["inputs"].append({"name": "catalog_stac", "paths": {
        "default": "{ATTR::scenario}/{ATTR::output_root}/catalog/stac"}, "data_paths": {}, "store_name": "FFRD"})
    for name, value in attributes.items():
        if value is None:
            export["attributes"].pop(name, None)
        else:
            export["attributes"][name] = value
    return document


def test_export_event_writes_one_item_with_every_file_checksummed(built, tmp_path: Path) -> None:
    from stochastics.exports.stac import FILE_EXTENSION, file_checksum

    outcomes = _run(_export_document(), built["store_root"], tmp_path / "work-export")
    summary = outcomes[1].summary
    folder = built["store"] / SHG_OUTPUT / "events" / "shg-event-2"
    assert summary["files"][-1] == "stac-item/shg-event-2.json"
    item = json.loads((folder / "stac-item" / "shg-event-2.json").read_text(encoding="utf-8"))
    exported = summary["files"][:-1]
    assert sorted(item["assets"]) == sorted(["AORC", *exported])
    for relative in exported:
        asset = item["assets"][relative]
        path = folder / relative
        assert asset["file:checksum"] == file_checksum(path) and asset["file:size"] == path.stat().st_size
        assert (folder / "stac-item" / asset["href"]).resolve() == path.resolve()
    dss = next(name for name in exported if name.endswith(".dss"))
    assert item["assets"][dss]["type"] == "application/x-dss" and item["assets"][dss]["roles"] == ["data"]
    assert item["assets"]["storms-csv/storms.csv"]["type"] == "text/csv"
    # The event's storm item of the catalog tree, with the files added: same window, statistics, point and bbox.
    rank = summary["stac_item"]["rank"]
    source = json.loads((built["stac"] / "6hr-events" / str(rank) / f"{rank}.json").read_text(encoding="utf-8"))
    assert item["id"] == source["id"] and item["properties"] == source["properties"]
    assert item["geometry"] == source["geometry"] and item["bbox"] == source["bbox"]
    assert item["assets"]["AORC"] == source["assets"]["AORC"] and item["links"] == []
    assert FILE_EXTENSION in item["stac_extensions"]


def test_export_event_refuses_a_tree_of_another_catalog(built, tmp_path: Path) -> None:
    document = _export_document(export_formats='["stac-item"]')
    for action in document["actions"]:
        catalog = next(s for s in action["inputs"] if s["name"] == "catalog")
        catalog["paths"]["default"] = "{ATTR::scenario}/data/catalog/shg-storms-mm.stormcat"
    document["actions"][0]["attributes"]["unit_system"] = "Metric"
    with pytest.raises(InputError, match="catalog_stac describes the blob"):
        _run(document, built["store_root"], tmp_path / "work-other")


def test_stac_item_needs_the_catalog_tree_and_an_event(built, tmp_path: Path) -> None:
    document = _export_document()
    document["actions"][1]["inputs"] = [s for s in document["actions"][1]["inputs"] if s["name"] != "catalog_stac"]
    with pytest.raises(ConfigurationError, match="catalog_stac"):
        _run(document, built["store_root"], tmp_path / "work-no-tree")
    document = _export_document(export_formats='["stac-item"]', event_index=None)
    with pytest.raises(ConfigurationError, match="event_index"):
        _run(document, built["store_root"], tmp_path / "work-no-event")


@pytest.mark.parametrize("damage", ["statistics", "properties"])
def test_a_malformed_catalog_item_is_an_input_error(built, tmp_path: Path, damage: str) -> None:
    for path in (built["stac"] / "6hr-events").glob("*/*.json"):
        item = json.loads(path.read_text(encoding="utf-8"))
        if damage == "statistics":
            del item["properties"]["aorc:statistics"]
        else:
            item["properties"] = [item["properties"]]
        path.write_text(json.dumps(item), encoding="utf-8")
    from stochastics_plugin import checkpoint

    index = checkpoint.directory_index(built["stac"])  # the published index the next action verifies
    (built["stac"] / checkpoint.DIRECTORY_INDEX).write_bytes(checkpoint.canonical_json(index))
    with pytest.raises(InputError, match="catalog_stac item .* is malformed") as caught:
        _run(_export_document(export_formats='["stac-item"]'), built["store_root"], tmp_path / "work-malformed")
    assert caught.value.exit_code == 3
