"""The HEC export formats of ``export-event`` on the shg-storms fixture, through the plugin runtime and the engine.

The module runs ``payloads/hec-exports.payload.json`` once (sample-events on the inch catalog, then export-event
with storms-csv, hms-grid, hms-met, dss-precipitation with temperature and netcdf from the committed AORC chunk
cache, the route of a cache build-catalog published) and compares every file with the direct Stochastics calls on
the same inputs: the plugin must add nothing but routing. The other tests rerun export-event alone with changed
attributes against the recipe of that chain.
"""

from __future__ import annotations

import csv
import importlib.util
import io
import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from tests.conftest import PAYLOADS, SHG_DATA, SHG_FIXTURE, SHG_OUTPUT, payload_document, seed_shg_store, write_payload

pytestmark = pytest.mark.engine

EVENT_INDEX = 2
GRID_MODIFIED = datetime(2026, 10, 22, 9, 0, 0)
TEMPLATE = "basins/{storm_date:%Y-%m-%d}_Upper_calibration1"


def _run(payload: Path | dict[str, Any], store_root: Path, work: Path):
    if isinstance(payload, dict):
        payload = write_payload(payload, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(payload), cli.local_store_factory(store_root), work_root=work)


def _fixture_module():
    """The fixture generator, for its constants (the synthetic counts are regenerated from its seed)."""
    spec = importlib.util.spec_from_file_location("shg_make_fixture", SHG_FIXTURE / "make_fixture.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def chain(tmp_path_factory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("hec")
    store_root = root / "stores"
    store = seed_shg_store(store_root)
    outcomes = _run(PAYLOADS / "hec-exports.payload.json", store_root, root / "work")
    return {"root": root, "store_root": store_root, "store": store, "out": store / SHG_OUTPUT,
            "products": store / SHG_OUTPUT / "events" / "shg-event-2", "outcomes": outcomes}


def _export_document(**attributes: Any) -> dict[str, Any]:
    """The export-event action of the HEC payload alone, with attributes changed (None removes one)."""
    document = payload_document("hec-exports")
    document["actions"] = [document["actions"][1]]
    action = document["actions"][0]
    for name, value in attributes.items():
        if value is None:
            action["attributes"].pop(name, None)
        else:
            action["attributes"][name] = value
    return document


def _set_output(document: dict[str, Any], name: str) -> None:
    document["actions"][0]["outputs"][0]["paths"]["default"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/events/{name}"


def _engine(chain) -> dict[str, Any]:
    """The recipe, the catalog and the derived names, read directly through the engine."""
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.exports.hms_grid import storm_file_name
    from stochastics.geometry import rasterize, watershed_anchor
    from stochastics.recipe.parquet import read_recipe

    catalog, header, data_valid = load_blob(SHG_FIXTURE / "shg-storms.pyhcatlg")
    polygon = read_geojson_polygon(SHG_FIXTURE / "watershed.geojson", source_crs="EPSG:5070",
                                   target_crs=catalog.grid.crs)
    recipe = read_recipe(chain["out"] / "recipes" / "shg-point-estimate")
    names = [storm_file_name(storm.storm_date, 6, entry.source_rank) for storm, entry in
             zip(catalog.storms, header, strict=True)]
    columns = recipe.events().columns
    row = int(np.flatnonzero(np.asarray(columns["event_index"]) == EVENT_INDEX)[0])
    return {"catalog": catalog, "header": header, "recipe": recipe, "names": names,
            "storm": int(columns["storm_index"][row]), "event_start": int(columns["event_start"][row]),
            "anchor": watershed_anchor(rasterize(polygon, catalog.grid)),
            "sources": [catalog.grid.flat_index(s.source_row, s.source_column) for s in catalog.storms]}


def test_chain_computes_then_skips(chain) -> None:
    assert [(o.action, o.status) for o in chain["outcomes"]] == [("sample-events", "computed"),
                                                                ("export-event", "computed")]
    again = _run(PAYLOADS / "hec-exports.payload.json", chain["store_root"], chain["root"] / "work-again")
    assert [o.status for o in again] == ["skipped", "skipped"]
    assert [o.run_key for o in again] == [o.run_key for o in chain["outcomes"]]
    files = sorted(p.relative_to(chain["products"]).as_posix() for p in chain["products"].rglob("*") if p.is_file())
    assert files == [".files.json", "dss-precipitation/19800501_6hr_st1_r003.dss", "hms-grid/shg.grid",
                     "hms-met/SST.control", "hms-met/SST.met", "netcdf/AORC.19800501.nc", "netcdf/AORC.19800502.nc",
                     "storms-csv/storms.crs.json", "storms-csv/storms.csv", "storms-csv/storms.weights.csv"]


def test_storms_csv_equals_the_engine_tables(chain) -> None:
    from stochastics.exports.storms_csv import (
        crs_sidecar,
        format_storms_csv,
        format_weights_csv,
        read_storms_csv,
        storms_rows_from_recipe,
    )

    engine = _engine(chain)
    # The chain payload sets storm_center_unit (there is no default), which export-event passes to the engine.
    unit = "us-survey-foot"
    rows = storms_rows_from_recipe(engine["recipe"], grid=engine["catalog"].grid, storm_paths=engine["names"],
                                   basin_path=TEMPLATE, realization=0, watershed_anchor=engine["anchor"],
                                   source_placements=engine["sources"], storm_center_unit=unit)
    folder = chain["products"] / "storms-csv"
    assert (folder / "storms.csv").read_bytes() == format_storms_csv(rows).encode("utf-8")
    assert (folder / "storms.weights.csv").read_bytes() == format_weights_csv(rows).encode("utf-8")
    sidecar = crs_sidecar(source_crs="EPSG:5070", storm_center_unit=unit, recipe=engine["recipe"])
    import json

    assert json.loads((folder / "storms.crs.json").read_text(encoding="utf-8")) == sidecar
    table = read_storms_csv((folder / "storms.csv").read_text(encoding="utf-8"))
    assert len(table) == 6 and {row.storm_path for row in table} <= set(engine["names"])
    assert (folder / "storms.csv").read_text(encoding="utf-8").splitlines()[0] == \
        "event_number,storm_path,x,y,storm_type,storm_date,basin_path"


def test_hms_grid_names_every_catalog_storm(chain) -> None:
    from pyproj import Transformer
    from stochastics.exports.dss import grid_pathname
    from stochastics.exports.hms_grid import STORM_CENTER_UNITS, GridRecord, write_grid_file

    engine = _engine(chain)
    catalog = engine["catalog"]
    transformer = Transformer.from_crs("EPSG:5070", STORM_CENTER_UNITS["us-survey-foot"], always_xy=True)
    records = []
    for storm, name in zip(catalog.storms, engine["names"], strict=True):
        x, y = transformer.transform(*catalog.grid.cell_center(storm.source_row, storm.source_column))
        records.append(GridRecord(name.removesuffix(".dss"), "Precipitation", f"data/{name}",
                                  grid_pathname("precipitation", storm.storm_date + timedelta(hours=1), "shg storms"),
                                  float(x), float(y)))
    expected = write_grid_file(records, manager_name="shg-storms", modified=GRID_MODIFIED)
    text = (chain["products"] / "hms-grid" / "shg.grid").read_bytes().decode("utf-8")
    assert text == expected
    assert "/SHG4K/SHG STORMS/PRECIPITATION/01MAY1980:0300/01MAY1980:0400/AORC/" in text
    assert "Last Modified Date: 22 October 2026" in text and "\r" not in text


def _expected_met(chain, start: datetime) -> tuple[str, str, int, str, Any]:
    """The engine's .met and .control of the event for a control start, its time shift and grid name."""
    from stochastics.exports.hms_met import rewrite_control, rewrite_met, time_shift_minutes
    from stochastics.exports.storms_csv import read_storms_csv

    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    row = next(r for r in read_storms_csv((chain["products"] / "storms-csv" / "storms.csv").read_text("utf-8"))
               if r.event_number == EVENT_INDEX + 1)
    grid_name = engine["names"][engine["storm"]].removesuffix(".dss")
    assert row.storm_path == f"{grid_name}.dss"
    met_source = (SHG_FIXTURE / "hms" / "SST.met").read_bytes().decode("utf-8")
    control_source = (SHG_FIXTURE / "hms" / "SST.control").read_bytes().decode("utf-8")
    shift = time_shift_minutes(start, storm.storm_date)
    expected_met = rewrite_met(met_source, precipitation_grid_name=grid_name, storm_center_x=row.x,
                               storm_center_y=row.y, normalize_time_shift=True, time_shift_minutes=shift)
    expected_control = rewrite_control(control_source, start=start, end=start + timedelta(hours=6))
    return expected_met, expected_control, shift, grid_name, row


def test_hms_met_runs_at_the_storm_date_without_a_time_shift(chain) -> None:
    """The default clock: the .control starts at the storm's own date and the .met shifts it by zero minutes."""
    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    expected_met, expected_control, shift, grid_name, row = _expected_met(chain, storm.storm_date)
    assert shift == 0
    met = (chain["products"] / "hms-met" / "SST.met").read_bytes()
    assert met == expected_met.encode("utf-8")
    assert (chain["products"] / "hms-met" / "SST.control").read_bytes() == expected_control.encode("utf-8")
    summary = chain["outcomes"][1].summary["hms_met"]
    assert summary["time_shift_minutes"] == 0 and summary["control_start"] == storm.storm_date.isoformat()
    # The recipe's month anchor stays in storms.csv as provenance (storm_date), not in the HEC-HMS clock.
    assert row.storm_date == f"{datetime(1, 1, 1) + timedelta(microseconds=engine['event_start'] // 10):%Y%m%d}"
    assert row.storm_date != f"{storm.storm_date:%Y%m%d}"
    text = met.decode("utf-8")
    assert f"     Precip Grid Name: {grid_name}\r\n" in text and f"     Temperature Grid Name: {grid_name}\r\n" in text
    assert f"     Storm Center X-coordinate: {row.x:.6f}\r\n" in text
    grid = (chain["products"] / "hms-grid" / "shg.grid").read_text(encoding="utf-8")
    assert f"Grid: {grid_name}\n" in grid


def test_hms_met_event_start_is_an_explicit_option(chain, tmp_path: Path) -> None:
    """control_start_rule event-start moves HEC-HMS to the recipe's month anchor, shifting the storm onto it."""
    engine = _engine(chain)
    start = datetime(1, 1, 1) + timedelta(microseconds=engine["event_start"] // 10)
    expected_met, expected_control, shift, _, _ = _expected_met(chain, start)
    document = _export_document(export_formats='["hms-met"]', control_start_rule="event-start")
    _set_output(document, "event-start")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    folder = chain["store"] / SHG_OUTPUT / "events" / "event-start" / "hms-met"
    assert (folder / "SST.met").read_bytes() == expected_met.encode("utf-8")
    assert (folder / "SST.control").read_bytes() == expected_control.encode("utf-8")
    assert outcome.summary["hms_met"]["time_shift_minutes"] == shift != 0


def _dss_cells(path: Path) -> dict[str, np.ndarray]:
    from hecdss import HecDss

    dss = HecDss(str(path))
    try:
        return {str(name): np.asarray(dss.get(str(name)).data, dtype=np.float32) for name in dss.get_catalog()}
    finally:
        dss.close()


def _expected_dss_cells(storm_start: datetime, temperature: bool = False) -> dict[str, np.ndarray]:
    """The SHG grids the engine writes for a storm, from its own extraction in millimetres (and its temperature)."""
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.mirror.extract import StormExtractor, TemperatureExtractor, read_sampling_map
    from stochastics.exports.dss import (
        DSS_UNDEFINED,
        grid_pathname,
        grids_from_extracted_storm,
        grids_from_extracted_temperature,
    )

    sampling_map = read_sampling_map(SHG_FIXTURE / "shg.shg4k")
    with StormExtractor(ChunkCache(SHG_FIXTURE / "aorc-cache"), sampling_map, duration_hours=6,
                        depth_unit="mm") as extractor:
        grids = grids_from_extracted_storm(extractor.extract(np.datetime64(storm_start, "s")))
    expected = {grid_pathname("precipitation", stamp, "shg storms"):
                np.where(np.isnan(grids.values[step]), DSS_UNDEFINED, grids.values[step]).astype(np.float32)
                for step, stamp in enumerate(grids.stamps)}
    if temperature:
        with TemperatureExtractor(ChunkCache(SHG_FIXTURE / "aorc-cache"), sampling_map, duration_hours=6) as extractor:
            field = grids_from_extracted_temperature(extractor.extract(np.datetime64(storm_start, "s")))
        for step, stamp in enumerate(field.stamps[:grids.steps]):
            celsius = np.where(np.isnan(field.values[step]), DSS_UNDEFINED, field.values[step] - 273.15)
            expected[grid_pathname("temperature", stamp, "shg storms")] = celsius.astype(np.float32)
    return expected


def test_dss_holds_the_event_storm_grids_and_temperature(chain) -> None:
    """Precipitation and temperature records equal the engine's extraction of the published chunk cache."""
    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    cells = _dss_cells(chain["products"] / "dss-precipitation" / engine["names"][engine["storm"]])
    expected = _expected_dss_cells(storm.storm_date, temperature=True)
    assert sorted(cells) == sorted(expected) and len(cells) == 12
    assert sum("/TEMPERATURE/" in name for name in cells) == 6
    for pathname, values in expected.items():
        assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname
    assert chain["outcomes"][1].summary["dss"]["temperature"] is True


def test_dss_temperature_equals_the_engine_file(chain, tmp_path: Path) -> None:
    """The plugin's DSS file holds the records export_storm writes for the same extractions."""
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.mirror.extract import StormExtractor, TemperatureExtractor, read_sampling_map
    from stochastics.exports.dss import export_storm, grids_from_extracted_storm, grids_from_extracted_temperature

    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    start = np.datetime64(storm.storm_date, "s")
    sampling_map = read_sampling_map(SHG_FIXTURE / "shg.shg4k")
    cache = ChunkCache(SHG_FIXTURE / "aorc-cache")
    with StormExtractor(cache, sampling_map, duration_hours=6, depth_unit="mm") as extractor:
        precipitation = grids_from_extracted_storm(extractor.extract(start))
    with TemperatureExtractor(cache, sampling_map, duration_hours=6) as extractor:
        temperature = grids_from_extracted_temperature(extractor.extract(start))
    path = export_storm(tmp_path, area_name="shg storms", precipitation=precipitation, temperature=temperature,
                        rank=int(engine["header"][engine["storm"]].source_rank), duration_hours=6)
    direct = _dss_cells(path)
    cells = _dss_cells(chain["products"] / "dss-precipitation" / path.name)
    assert sorted(direct) == sorted(cells)
    for pathname, values in direct.items():
        assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname


def test_dss_from_a_millimetre_catalog_equals_the_reextraction(chain, tmp_path: Path) -> None:
    """dss_grid_source catalog on the millimetre catalog writes the same records as the AORC re-extraction."""
    store_root = tmp_path / "stores"
    store = seed_shg_store(store_root)
    sample = payload_document("hec-exports")
    sample["actions"] = [sample["actions"][0]]
    sample["actions"][0]["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/data/catalog/shg-storms-mm.pyhcatlg"
    sample["actions"][0]["attributes"]["unit_system"] = "Metric"
    _run(sample, store_root, tmp_path / "work")
    document = _export_document(export_formats='["dss-precipitation"]', dss_grid_source="catalog",
                                aorc_chunk_source=None, dss_include_temperature=None)
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] in ("recipe", "catalog")]
    action["inputs"][1]["paths"]["default"] = "{ATTR::scenario}/data/catalog/shg-storms-mm.pyhcatlg"
    outcome, = _run(document, store_root, tmp_path / "work")
    assert outcome.summary["dss"]["grid_source"] == "catalog"
    from stochastics.catalog.blob import load_blob

    catalog, header, _ = load_blob(SHG_FIXTURE / "shg-storms-mm.pyhcatlg")
    storm = catalog.storms[outcome.summary["dss"]["storm_index"]]
    cells = _dss_cells(store / SHG_OUTPUT / "events" / "shg-event-2" / "dss-precipitation" /
                       outcome.summary["dss"]["file"])
    expected = _expected_dss_cells(storm.storm_date)
    assert sorted(cells) == sorted(expected)
    for pathname, values in expected.items():
        assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname


GAP = 3
"""The hour of the event storm's window that the archive is made to hold no data in."""


def _without_hour(monkeypatch, storm, dry_catalog: bool) -> None:
    """Blank hour ``GAP`` of every read to the fill value, and with ``dry_catalog`` make the catalog storm dry there."""
    from stochastics.archive.conventions import FILL_VALUE
    from stochastics.archive.mirror import extract
    from stochastics.catalog.storm import CatalogStorm

    gather = extract._SampledGridReader._gather

    def without_hour(self, start, hours=None):
        origin, stamps, counts = gather(self, start, hours)
        counts = counts.copy()
        counts[GAP] = FILL_VALUE
        return origin, stamps, counts

    monkeypatch.setattr(extract._SampledGridReader, "_gather", without_hour)
    if dry_catalog:
        block = CatalogStorm.block

        def dry(self):
            values = block.fget(self)
            if self.storm_date != storm.storm_date:
                return values
            values = values.copy()
            values[GAP] = 0.0
            return values

        monkeypatch.setattr(CatalogStorm, "block", property(dry))


def test_a_storm_running_into_an_hour_without_data_is_the_catalogs_whole_window(chain, tmp_path: Path,
                                                                                monkeypatch) -> None:
    """The re-extraction reads the catalog storm's own window through an hour the archive holds no data in.

    A catalog built over fixed windows (Stochastics' POT build: ``grid_counts`` over the storm's hours, a fill count
    as dry) keeps every hour after such an hour; ``StormExtractor.extract`` stops at it, as a stormhub build does. The
    archive's hour 3 of the event storm is blanked to the fill value at the read and the catalog storm is dry there:
    the export must still write all six hours, hour 3 dry (0.0) in the cells the storm observes and undefined in the
    others, the hours around it equal to the archive's.
    """
    from stochastics.exports.dss import DSS_UNDEFINED

    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    expected = _expected_dss_cells(storm.storm_date)
    _without_hour(monkeypatch, storm, dry_catalog=True)
    document = _export_document(export_formats='["dss-precipitation"]', dss_include_temperature=None)
    _set_output(document, "hour-without-data")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    cells = _dss_cells(chain["out"] / "events" / "hour-without-data" / "dss-precipitation" /
                       outcome.summary["dss"]["file"])
    assert sorted(cells) == sorted(expected) and len(cells) == storm.steps == 6
    never = np.all([values == DSS_UNDEFINED for step, values in enumerate(expected.values()) if step != GAP], axis=0)
    assert never.any() and not never.all()
    for step, (pathname, values) in enumerate(expected.items()):
        if step == GAP:
            assert np.array_equal(cells[pathname], np.where(never, DSS_UNDEFINED, 0.0).astype(np.float32)), pathname
        else:
            assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname


def test_an_hour_without_data_where_the_catalog_holds_rain_is_refused(chain, tmp_path: Path, monkeypatch) -> None:
    """An archive hour without data where the catalog storm holds rain is a cache that is not the catalog's."""
    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    assert np.any(np.asarray(storm.block)[GAP] != 0.0)
    _without_hour(monkeypatch, storm, dry_catalog=False)
    document = _export_document(export_formats='["dss-precipitation"]', dss_include_temperature=None)
    _set_output(document, "hour-without-data-wet")
    with pytest.raises(InputError, match="hold no data at .* where catalog storm .* holds rain"):
        _run(document, chain["store_root"], tmp_path / "work")


def test_dss_catalog_source_refuses_an_inch_catalog(chain, tmp_path: Path) -> None:
    document = _export_document(export_formats='["dss-precipitation"]', dss_grid_source="catalog",
                                dss_include_temperature=None)
    _set_output(document, "inch-catalog")
    with pytest.raises(ConfigurationError, match="binary32|float32"):
        _run(document, chain["store_root"], tmp_path / "work")


def test_netcdf_days_equal_the_decoded_counts(chain) -> None:
    from stochastics.exports.rainyday import rainrate_from_counts, read_rainyday_day

    fixture = _fixture_module()
    counts = np.random.default_rng(fixture.SEED).integers(
        0, 80, size=(fixture.STAMPS, fixture.DOMAIN_ROWS, fixture.DOMAIN_COLUMNS)).astype(np.int16)
    for offset, name in ((0, "AORC.19800501.nc"), (24, "AORC.19800502.nc")):
        day = read_rainyday_day(chain["products"] / "netcdf" / name)
        assert np.array_equal(day.rainrate.view(np.uint32),
                              rainrate_from_counts(counts[offset:offset + 24]).view(np.uint32))
        assert day.latitude[0] == fixture.LATITUDE_FIRST and day.longitude[0] == fixture.LONGITUDE_FIRST


def test_netcdf_day_range_needs_no_event(chain, tmp_path: Path) -> None:
    document = _export_document(export_formats='["netcdf"]', event_index=None, rainyday_first_day="1980-05-03",
                                rainyday_last_day="1980-05-03", rainyday_file_prefix="SHG")
    _set_output(document, "rainyday-range")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    assert outcome.summary["files"] == ["netcdf/SHG.19800503.nc"]
    assert outcome.summary["netcdf"] == {"days": ["1980-05-03"], "unseen_stamps": 0}


class FetchRecorder:
    """Stands in for ``stochastics.cli.archive.run_command``: records each fetch and fills its cache directory."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, argv, out) -> int:
        self.commands.append(list(argv))
        option = dict(zip(argv[1::2], argv[2::2], strict=False))
        if "--yes" in argv:
            shutil.copytree(SHG_FIXTURE / "aorc-cache", option["--cache-dir"], dirs_exist_ok=True)
        print(f"recorded {argv[0]}", file=out)
        return 0


def test_archive_chunks_are_fetched_for_the_event_windows(chain, tmp_path: Path, monkeypatch) -> None:
    import stochastics.cli.archive as archive

    recorder = FetchRecorder()
    monkeypatch.setattr(archive, "run_command", recorder)
    document = _export_document(export_formats='["dss-precipitation", "netcdf"]', aorc_chunk_source="archive",
                                confirm_archive_download="true")
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] != "aorc_cache"]
    _set_output(document, "archive-fetch")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    windows = [(c[c.index("--first-start") + 1], c[c.index("--duration") + 1]) for c in recorder.commands]
    assert windows == [("1980-05-01T20", "6"), ("1980-04-30T23", "24"), ("1980-05-01T23", "24")]
    assert all(c[0] == "fetch" and "--yes" in c and c[c.index("--geometry") + 1].endswith("domain.geometry")
               for c in recorder.commands)
    folder = chain["store"] / SHG_OUTPUT / "events" / "archive-fetch"
    for name in ("netcdf/AORC.19800501.nc", "netcdf/AORC.19800502.nc"):
        assert (folder / name).read_bytes() == (chain["products"] / name).read_bytes()
    name = outcome.summary["dss"]["file"]
    assert _dss_cells(folder / "dss-precipitation" / name).keys() == \
        _dss_cells(chain["products"] / "dss-precipitation" / name).keys()
    # The temperature chunks were planned by the engine and found in the fetched cache: nothing downloaded.
    temperature = outcome.summary["temperature_chunks"]
    assert temperature["objects_fetched"] == 0 and temperature["objects_required"] > 0
    assert temperature["objects_already_cached"] == temperature["objects_required"]


def test_unconfirmed_archive_download_is_a_configuration_error(chain, tmp_path: Path, monkeypatch) -> None:
    import stochastics.cli.archive as archive

    recorder = FetchRecorder()
    monkeypatch.setattr(archive, "run_command", recorder)
    document = _export_document(export_formats='["netcdf"]', aorc_chunk_source="archive")
    _set_output(document, "unconfirmed")
    with pytest.raises(ConfigurationError, match="confirm_archive_download"):
        _run(document, chain["store_root"], tmp_path / "work")
    assert "--budget-only" in recorder.commands[0]


def test_gage_series_from_supplied_hyetographs(chain, tmp_path: Path) -> None:
    from hecdss import HecDss

    data = chain["store"] / SHG_DATA / "hms"
    values = np.arange(12, dtype=np.float64).reshape(6, 2) * 0.5
    text = io.StringIO()
    writer = csv.writer(text, lineterminator="\n")
    writer.writerow(["Upper", "Lower"])
    writer.writerows(values.tolist())
    (data / "hyetographs.csv").write_text(text.getvalue(), encoding="utf-8", newline="\n")
    document = _export_document(export_formats='["dss-precipitation"]', dss_include_temperature=None,
                                gage_basin_name="SHG",
                                gage_version="EVENT 3", gage_output_unit="IN")
    action = document["actions"][0]
    action["inputs"].append({"name": "sub_basin_hyetographs", "paths": {"default": "{ATTR::scenario}/data/hms/"
                                                                                    "hyetographs.csv"},
                             "data_paths": {}, "store_name": "FFRD"})
    _set_output(document, "gages")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    assert "dss-precipitation/shg.gages.dss" in outcome.summary["files"]
    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    dss = HecDss(str(chain["store"] / SHG_OUTPUT / "events" / "gages" / "dss-precipitation" / "shg.gages.dss"))
    try:
        for column, name in enumerate(("Upper", "Lower")):
            series = dss.get(f"/SHG/{name}/PRECIP-INC//1HOUR/EVENT 3/")
            assert series.units == "IN" and series.times[0] == storm.storm_date + timedelta(hours=1)
            assert np.allclose(np.asarray(series.values), values[:, column] / 25.4, rtol=0, atol=0)
    finally:
        dss.close()


def test_hms_grid_413_metres_and_offset_rule(chain, tmp_path: Path) -> None:
    from stochastics.exports.storms_csv import format_storms_csv, storms_rows_from_recipe

    document = _export_document(export_formats='["storms-csv", "hms-grid"]', grid_schema="hms-4.13",
                                storm_center_unit="metre", storm_center_rule="grid-center-minus-offset",
                                event_index=None, aorc_chunk_source=None,
                                grid_modified_time="2026-10-22T04:00:00-05:00")
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] in ("recipe", "catalog", "watershed")]
    _set_output(document, "metres")
    _run(document, chain["store_root"], tmp_path / "work")
    folder = chain["store"] / SHG_OUTPUT / "events" / "metres"
    grid = (folder / "hms-grid" / "shg.grid").read_bytes().decode("utf-8")
    assert "\r\n" in grid and "End: " in grid and "Last Modified Time: 09:00:00" in grid
    engine = _engine(chain)
    catalog = engine["catalog"]
    centers = [catalog.grid.cell_center(s.source_row, s.source_column) for s in catalog.storms]
    rows = storms_rows_from_recipe(engine["recipe"], grid=catalog.grid, storm_paths=engine["names"],
                                   basin_path=TEMPLATE, realization=0, storm_center_unit="metre",
                                   storm_center_rule="grid-center-minus-offset", storm_centers=centers,
                                   watershed_anchor=engine["anchor"])
    assert (folder / "storms-csv" / "storms.csv").read_bytes() == format_storms_csv(rows).encode("utf-8")


@pytest.mark.parametrize(("attributes", "pointer"), [
    ({"basin_path_template": None}, "basin_path_template"),
    ({"grid_manager_name": None}, "grid_manager_name"),
    ({"dss_area_name": None}, "dss_area_name"),
    ({"grid_modified_time": None}, "grid_modified_time"),
])
def test_conditionally_required_attributes(chain, tmp_path: Path, attributes: dict, pointer: str) -> None:
    document = _export_document(**attributes)
    with pytest.raises(ConfigurationError, match=pointer):
        _run(document, chain["store_root"], tmp_path / "work")


def test_conditionally_required_inputs(chain, tmp_path: Path) -> None:
    document = _export_document()
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] not in ("control_specification", "aorc_cache")]
    with pytest.raises(ConfigurationError) as caught:
        _run(document, chain["store_root"], tmp_path / "work")
    assert "control_specification" in str(caught.value) and "aorc_cache" in str(caught.value)


def test_the_published_cache_is_the_default_chunk_source(chain, tmp_path: Path) -> None:
    """Without aorc_chunk_source the DSS and NetCDF formats need the aorc_cache input (no per-event download)."""
    document = _export_document(export_formats='["netcdf"]', aorc_chunk_source=None)
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] != "aorc_cache"]
    with pytest.raises(ConfigurationError, match="aorc_cache"):
        _run(document, chain["store_root"], tmp_path / "work")
    # Temperature reads the cache even when the precipitation comes from the catalog.
    document = _export_document(export_formats='["dss-precipitation"]', dss_grid_source="catalog",
                                aorc_chunk_source=None)
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] != "aorc_cache"]
    with pytest.raises(ConfigurationError, match="aorc_cache"):
        _run(document, chain["store_root"], tmp_path / "work")


@pytest.mark.parametrize(("attributes", "error", "match"), [
    ({"event_index": None}, ConfigurationError, "set event_index"),
    ({"export_formats": '["netcdf"]', "rainyday_first_day": "1980-05-01"}, ConfigurationError, "both"),
])
def test_refusals_before_any_input(chain, tmp_path: Path, attributes: dict, error: type, match: str) -> None:
    document = _export_document(**attributes)
    with pytest.raises(error, match=match):
        _run(document, chain["store_root"], tmp_path / "work")
    assert not (tmp_path / "work").exists()


def test_missing_engine_function_is_the_stub(monkeypatch) -> None:
    import stochastics.exports.storms_csv as storms_csv

    from stochastics_plugin.actions.export_event import engine_module

    monkeypatch.delattr(storms_csv, "write_storms_csv")
    with pytest.raises(UnsupportedRequestError, match="write_storms_csv") as caught:
        engine_module("storms-csv")
    assert caught.value.exit_code == 2 and "write_storms_csv" in caught.value.missing


def test_unrouted_event_writes_a_notice(chain, tmp_path: Path, monkeypatch) -> None:
    import stochastics_plugin.actions.export_event as export_event

    original = export_event._event
    monkeypatch.setattr(export_event, "_event", lambda recipe, index: original(recipe, index).__class__(
        **{**original(recipe, index).__dict__, "status": 2}))
    document = _export_document(export_formats='["hms-met", "dss-precipitation"]')
    _set_output(document, "unrouted")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    assert outcome.summary["not_routed"] == {"event_index": EVENT_INDEX, "status": 2,
                                             "formats": ["hms-met", "dss-precipitation"]}
    assert outcome.summary["files"] == ["shg-event-2.not-routed.json"]


def test_storms_csv_needs_the_watershed_for_its_anchor(chain, tmp_path: Path) -> None:
    # The storm centre is measured from the watershed's anchor cell, which only the watershed gives.
    document = _export_document(export_formats='["storms-csv"]', event_index=None)
    action = document["actions"][0]
    action["inputs"] = [s for s in action["inputs"] if s["name"] in ("recipe", "catalog")]
    _set_output(document, "no-watershed")
    with pytest.raises(InputError, match="watershed") as caught:
        _run(document, chain["store_root"], tmp_path / "work")
    assert caught.value.exit_code == 3


def test_the_storms_csv_anchor_is_the_watersheds_whatever_the_placement(chain) -> None:
    # Rows at the identity placement give the storm's own centre; any other placement moves it by anchor - placement.
    from pyproj import Transformer
    from stochastics.exports.hms_grid import STORM_CENTER_UNITS
    from stochastics.exports.storms_csv import read_storms_csv

    engine = _engine(chain)
    catalog, recipe = engine["catalog"], engine["recipe"]
    grid = catalog.grid
    anchor_row, anchor_column = engine["anchor"]
    events = recipe.events().columns
    transformer = Transformer.from_crs(grid.crs, STORM_CENTER_UNITS["us-survey-foot"], always_xy=True)
    rows = read_storms_csv((chain["products"] / "storms-csv" / "storms.csv").read_text(encoding="utf-8"))
    routed = [i for i in range(len(events["event_index"])) if int(events["status"][i]) == 0]
    assert len(rows) == len(routed)
    for row, i in zip(rows, routed, strict=True):
        storm = catalog.storms[int(events["storm_index"][i])]
        placement_row, placement_column = divmod(int(events["placement_index"][i]), grid.columns)
        x0, y0 = grid.cell_center(storm.source_row, storm.source_column)
        x, y = transformer.transform(x0 + (anchor_column - placement_column) * grid.cell_width,
                                     y0 + (anchor_row - placement_row) * grid.cell_height)
        assert (row.x, row.y) == (pytest.approx(float(x), abs=1e-6), pytest.approx(float(y), abs=1e-6))


def test_recipe_of_another_catalog_is_an_input_error(chain, tmp_path: Path) -> None:
    document = _export_document(export_formats='["storms-csv"]')
    document["actions"][0]["inputs"][1]["paths"]["default"] = "{ATTR::scenario}/data/catalog/shg-storms-mm.pyhcatlg"
    _set_output(document, "other-catalog")
    with pytest.raises(InputError, match="not the catalog the recipe was decided on"):
        _run(document, chain["store_root"], tmp_path / "work")


def test_modified_time_is_required_and_converted_to_utc() -> None:
    from types import SimpleNamespace

    from stochastics_plugin.actions.export_event import _modified_time

    with pytest.raises(ConfigurationError, match="grid_modified_time"):
        _modified_time(SimpleNamespace(attributes={}))
    given = SimpleNamespace(attributes={"grid_modified_time": "2026-10-22T04:00:00.250-05:00"})
    assert _modified_time(given) == datetime(2026, 10, 22, 9, 0, 0)
    with pytest.raises(ConfigurationError, match="ISO 8601"):
        _modified_time(SimpleNamespace(attributes={"grid_modified_time": "yesterday"}))


def test_the_grid_is_byte_stable_across_runs(chain, tmp_path: Path) -> None:
    """Two runs of hms-grid (different work roots, different clocks) write the same .grid bytes."""
    texts = []
    for name in ("grid-a", "grid-b"):
        document = _export_document(export_formats='["hms-grid"]', event_index=None)
        action = document["actions"][0]
        action["inputs"] = [s for s in action["inputs"] if s["name"] in ("recipe", "catalog")]
        _set_output(document, name)
        _run(document, chain["store_root"], tmp_path / name)
        texts.append((chain["store"] / SHG_OUTPUT / "events" / name / "hms-grid" / "shg.grid").read_bytes())
    assert texts[0] == texts[1] == (chain["products"] / "hms-grid" / "shg.grid").read_bytes()


def test_the_export_time_and_grid_arithmetic_is_the_engines(chain, tmp_path: Path, spy) -> None:
    """Ticks, record stamps, the grid start, SHG cells and RainyDay days come from Stochastics, not the plugin."""
    ticks = spy("stochastics.identity", "datetime_from_ticks")
    stamps = spy("stochastics.exports.dss", "storm_stamps")
    grid_start = spy("stochastics.exports.dss", "storm_grid_start")
    cell = spy("stochastics.archive.mirror.extract", "grid_lower_left_cell")
    footprint = spy("stochastics.archive.mirror.extract", "footprint_lower_left")
    storm_days = spy("stochastics.exports.rainyday", "storm_days")
    day_range = spy("stochastics.exports.rainyday", "day_range")
    windows = spy("stochastics.exports.rainyday", "day_windows")
    document = _export_document()
    _set_output(document, "engine-arithmetic")
    outcome, = _run(document, chain["store_root"], tmp_path / "work")
    engine = _engine(chain)
    storm = engine["catalog"].storms[engine["storm"]]
    assert ticks and ticks[0][0][0] == engine["event_start"]
    assert any(args[1:] == (1,) for args, _ in stamps)  # the first record of each storm, for the .grid
    assert grid_start == [((storm.storm_date,), {})]
    assert cell and storm_days == [((storm.storm_date, storm.steps), {"step_hours": float(storm.step_hours)})]
    assert windows and outcome.summary["netcdf"]["days"] == ["1980-05-01", "1980-05-02"]
    range_document = _export_document(export_formats='["netcdf"]', event_index=None, rainyday_first_day="1980-05-03",
                                      rainyday_last_day="1980-05-03", rainyday_file_prefix="SHG")
    _set_output(range_document, "engine-day-range")
    _run(range_document, chain["store_root"], tmp_path / "work-range")
    assert day_range[-1] == ((datetime(1980, 5, 3), datetime(1980, 5, 3)), {})  # storm_days reads it too
    inch = _export_document(export_formats='["dss-precipitation"]', dss_grid_source="catalog",
                            dss_include_temperature=None)
    _set_output(inch, "engine-footprint")
    with pytest.raises(ConfigurationError):
        _run(inch, chain["store_root"], tmp_path / "work-inch")
    assert footprint and footprint[0][0][1:] == (storm.footprint_row, storm.footprint_column)


def test_a_whole_run_storms_csv_is_numbered_from_first_event_number(chain, tmp_path: Path) -> None:
    # hms-runner matches EventNumber == CC_EVENT_IDENTIFIER: under CC events numbered from first_event_number the
    # row of the recipe's event e must carry e + first_event_number, so the offset defaults to first_event_number.
    from stochastics.exports.storms_csv import read_storms_csv

    numbers = {}
    # The payload numbers its CC events from the default 1 (event_index EVENT_INDEX + 1 is recipe row EVENT_INDEX).
    zero = {"first_event_number": "0", "event_index": str(EVENT_INDEX)}
    for name, attributes in (("from-0", zero), ("from-0-explicit-1", {**zero, "event_number_offset": "1"}),
                             ("unnumbered", {})):
        document = _export_document(export_formats='["storms-csv", "hms-met"]', **attributes)
        _set_output(document, f"numbering-{name}")
        outcome, = _run(document, chain["store_root"], tmp_path / f"work-{name}")
        folder = chain["store"] / SHG_OUTPUT / "events" / f"numbering-{name}"
        rows = read_storms_csv((folder / "storms-csv" / "storms.csv").read_text(encoding="utf-8"))
        numbers[name] = [row.event_number for row in rows]
        number = EVENT_INDEX + (0 if name == "from-0" else 1)
        row = next(r for r in rows if r.event_number == number)
        assert outcome.summary["hms_met"]["storm_center"] == [row.x, row.y]
    engine = _engine(chain)
    routed = [int(i) for i, status in zip(engine["recipe"].events()["event_index"], engine["recipe"].events()["status"],
                                          strict=True) if int(status) == 0]
    assert numbers["from-0"] == routed
    assert numbers["from-0-explicit-1"] == numbers["unnumbered"] == [i + 1 for i in routed]


def test_a_rainyday_day_with_a_utc_offset_is_refused(chain, tmp_path: Path) -> None:
    # The archive's days are naive UTC days; a day given with an offset names no single archive day.
    document = _export_document(export_formats='["netcdf"]', event_index=None,
                                rainyday_first_day="1980-05-03T00:00:00-05:00", rainyday_last_day="1980-05-03")
    _set_output(document, "rainyday-offset")
    with pytest.raises(ConfigurationError, match="rainyday_first_day .*naive UTC date") as caught:
        _run(document, chain["store_root"], tmp_path / "work")
    assert caught.value.exit_code == 2


def test_the_control_end_is_the_engines(chain, tmp_path: Path, spy) -> None:
    calls = spy("stochastics.exports.hms_met", "control_end")
    document = _export_document(export_formats='["hms-met"]', simulation_duration_hours="9")
    _set_output(document, "control-end")
    _run(document, chain["store_root"], tmp_path / "work")
    engine = _engine(chain)
    assert calls == [((engine["catalog"].storms[engine["storm"]].storm_date, 9), {})]
