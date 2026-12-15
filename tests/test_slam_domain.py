"""build-domain with domain_method slam: SLAM transposition domains through stochastics.domain.

The record is the slam fixture's synthetic AORC chunk cache (eight seasons of three days, 16 by 20 cells). Every
domain file the action writes is compared with ``stochastics.domain.build_transposition_domains`` run directly on
the same search window, days and seed; the archive routes (the anonymous root and the signed mirror of
``tests.object_server``) must give the same file as the published-cache route.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError
from tests.conftest import SLAM_FIXTURE, SLAM_OUTPUT, payload_document, seed_slam_store, write_payload

pytestmark = pytest.mark.engine

YEARS = range(1980, 1988)
DAYS = [f"{year}-05-0{day}" for year in YEARS for day in (1, 2, 3)]
SEED = 20261023
OUT = f"{SLAM_OUTPUT}/domain"


def _store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_slam_store(store_root)


def _document(**attributes: Any) -> dict[str, Any]:
    document = payload_document("build-domain-slam")
    document["attributes"]["study"] = "slam-fixture"
    action = document["actions"][0]
    action["attributes"] = {"domain_method": "slam", "record_first_year": "1980", "record_last_year": "1987",
                            "season_start": "0501", "season_end": "0503", "storm_duration_hours": "24",
                            "domain_mode": "SIM", "domain_values": "[1.5, 3]", "bootstrap_trials": "200",
                            "domain_bootstrap_seed": str(SEED), "aorc_chunk_source": "cache-input"}
    document["inputs"] = [
        {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed.geojson"},
         "data_paths": {}, "store_name": "FFRD"},
        {"name": "aorc_cache", "paths": {"default": "{ATTR::scenario}/data/aorc-cache"}, "data_paths": {},
         "store_name": "FFRD"}]
    document["outputs"][0]["paths"] = {
        "transposition_domains": "{ATTR::scenario}/{ATTR::output_root}/domain/upper.transposition-domains.geojson",
        "run_metadata": "{ATTR::scenario}/{ATTR::output_root}/domain/upper.domain-run.json"}
    for name, value in attributes.items():
        if value is None:
            action["attributes"].pop(name, None)
        else:
            action["attributes"][name] = value
    return document


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _engine(tmp_path: Path, **options: Any) -> Any:
    """The engine's own run on the same window, days and options."""
    from stochastics.domain import build_transposition_domains, read_watershed, search_window
    from stochastics.exports.rainyday import day_file_name, export_rainyday_archive, read_rainyday_day
    from stochastics.gridded.cache import ChunkCache
    from stochastics.gridded.scan_geometry import GeometryGrid
    from stochastics.gridded.stamps import read_store_coordinates

    cache = ChunkCache(SLAM_FIXTURE / "aorc-cache")
    coordinates = read_store_coordinates(cache, 1980)
    watershed = read_watershed(SLAM_FIXTURE / "watershed.geojson")
    rows, columns = search_window(coordinates.latitude, coordinates.longitude, watershed.bounds, 1.0)
    lat, lon = coordinates.latitude[rows], coordinates.longitude[columns]
    grid = GeometryGrid(rows.start, columns.start, lat.size, lon.size, float(lat[0]), float(lon[0]),
                        float((lon[-1] - lon[0]) / (lon.size - 1)), float((lat[-1] - lat[0]) / (lat.size - 1)))
    archive = tmp_path / "engine-rainyday"
    export_rainyday_archive(cache, grid, DAYS, archive)
    arguments = {"duration_hours": 24, "mode": "SIM", "values": [1.5, 3.0], "season_start": "0501",
                 "season_end": "0503", "trials": 200, "seed": SEED}
    arguments.update(options)
    return build_transposition_domains(DAYS, lambda day: read_rainyday_day(archive / day_file_name("AORC", day)),
                                       watershed, **arguments)


def _geojson(run: Any, path: Path, mode: str = "SIM") -> bytes:
    from stochastics.domain import write_domain_geojson

    domains = list(run.similarity) if mode == "SIM" else list(run.significance.domains if run.significance else [])
    return write_domain_geojson(path, domains, metadata=run.metadata).read_bytes()


def test_slam_domains_are_the_engines(tmp_path: Path) -> None:
    store_root, store = _store(tmp_path)
    outcome, = _run(_document(), store_root, tmp_path / "work")
    published = (store / OUT / "upper.transposition-domains.geojson").read_bytes()
    assert published == _geojson(_engine(tmp_path), tmp_path / "engine.geojson")
    document = json.loads(published)
    assert document["format"] == "stochastics.domain.transposition-domain" and document["format_version"] == "1.0"
    assert document["metadata"]["bootstrap"]["stream"] == "TranspositionDomain:Bootstrap"
    assert document["metadata"]["compatibility"] == "corrected" and document["features"]
    run = json.loads((store / OUT / "upper.domain-run.json").read_text(encoding="utf-8"))
    assert run["format"] == "stochastics.plugin.domain-run" and run["record"]["days"] == 24
    assert run["grid"]["rows"] == 16 and run["grid"]["columns"] == 20 and run["grid"]["coarsening_factor"] == 1
    assert outcome.summary["domains"] == len(document["features"])


def test_slam_compatible_reproduces_slams_fixed_seed(tmp_path: Path) -> None:
    store_root, store = _store(tmp_path)
    _run(_document(compatibility="slam-compatible", domain_bootstrap_seed=None), store_root, tmp_path / "work")
    published = (store / OUT / "upper.transposition-domains.geojson").read_bytes()
    engine = _engine(tmp_path, seed=None, compatibility="slam-compatible")
    assert published == _geojson(engine, tmp_path / "engine.geojson")
    assert json.loads(published)["metadata"]["bootstrap"]["generator"] == "RandomState"


def test_significance_and_p_values_only(tmp_path: Path) -> None:
    store_root, store = _store(tmp_path)
    _run(_document(domain_mode="SIG", domain_values="[0.05, 0.25]"), store_root, tmp_path / "work")
    published = (store / OUT / "upper.transposition-domains.geojson").read_bytes()
    engine = _engine(tmp_path, mode="SIG", values=[0.05, 0.25])
    assert published == _geojson(engine, tmp_path / "engine.geojson", mode="SIG")
    document = _document(domain_mode="none", domain_values=None)
    document["outputs"][0]["paths"]["transposition_domains"] = (
        "{ATTR::scenario}/{ATTR::output_root}/domain/none.geojson")
    del document["outputs"][0]["paths"]["run_metadata"]
    outcome, = _run(document, store_root, tmp_path / "work-none")
    assert json.loads((store / OUT / "none.geojson").read_text())["features"] == []
    assert outcome.summary["domains"] == 0


def test_coarsening_reaches_the_target_resolution(tmp_path: Path) -> None:
    store_root, store = _store(tmp_path)
    document = _document(coarsen_to_kilometres="2", domain_values="[1.5]", search_buffer_degrees="1")
    outcome, = _run(document, store_root, tmp_path / "work")
    assert outcome.summary["coarsening_factor"] == 2
    run = json.loads((store / OUT / "upper.domain-run.json").read_text(encoding="utf-8"))
    assert run["grid"]["coarsening_factor"] == 2


@pytest.fixture
def served():
    from tests.object_server import Credentials, fixture_bucket_objects, serve

    with serve(fixture_bucket_objects(SLAM_FIXTURE / "aorc-cache", YEARS), "aorc-mirror",
               Credentials("AKIDLOCALMIRROR0002", "local-mirror-secret-0002")) as state:
        yield state


def test_the_archive_routes_give_the_published_cache_routes_file(tmp_path: Path, served, monkeypatch) -> None:
    store_root, store = _store(tmp_path)
    _run(_document(), store_root, tmp_path / "work-cache")
    expected = (store / OUT / "upper.transposition-domains.geojson").read_bytes()
    base = served.url
    from stochastics.gridded.fetch import HttpObjectSource

    defaults = HttpObjectSource.__init__.__defaults__
    monkeypatch.setattr(HttpObjectSource.__init__, "__defaults__", (base, *defaults[1:]))
    with pytest.raises(ConfigurationError, match="confirm_archive_download"):
        _run(_document(aorc_chunk_source="archive"), store_root, tmp_path / "work-unconfirmed")
    for name, attributes in (("anonymous", {}), ("mirror", {"aorc_source": "signed-mirror"})):
        if name == "mirror":
            for variable, value in {"AORC_AWS_ACCESS_KEY_ID": "AKIDLOCALMIRROR0002",
                                    "AORC_AWS_SECRET_ACCESS_KEY": "local-mirror-secret-0002",
                                    "AORC_AWS_S3_BUCKET": "aorc-mirror", "AORC_AWS_ENDPOINT": base,
                                    "AORC_S3_ALLOW_HTTP": "true"}.items():
                monkeypatch.setenv(variable, value)
        document = _document(aorc_chunk_source="archive", confirm_archive_download="true", **attributes)
        document["inputs"] = document["inputs"][:1]
        document["outputs"][0]["paths"] = {
            "transposition_domains": f"{{ATTR::scenario}}/{{ATTR::output_root}}/domain/{name}.geojson"}
        outcome, = _run(document, store_root, tmp_path / f"work-{name}")
        assert (store / OUT / f"{name}.geojson").read_bytes() == expected, name
        assert outcome.summary["precipitation_chunks"]["objects_fetched"] > 0
    assert served.signed_requests() and all(request.accepted for request in served.signed_requests())


@pytest.mark.parametrize(("attributes", "match"), [
    ({"domain_bootstrap_seed": None}, "domain_bootstrap_seed"),
    ({"compatibility": "slam-compatible"}, "fixed seed 42"),
    ({"domain_values": None}, "needs domain_values"),
    ({"season_start": "0601"}, "season_end precedes"),
    ({"geometry_name": "other"}, "scan-geometry"),
    ({"record_last_year": "1979"}, "record_last_year precedes"),
])
def test_slam_refusals_exit_2(tmp_path: Path, attributes: dict, match: str) -> None:
    store_root, _ = _store(tmp_path)
    with pytest.raises(ConfigurationError, match=match) as caught:
        _run(_document(**attributes), store_root, tmp_path / "work")
    assert caught.value.exit_code == 2


def test_scan_geometry_refuses_slam_attributes(tmp_path: Path) -> None:
    store_root, _ = _store(tmp_path)
    document = payload_document("build-domain")
    document["actions"][0]["attributes"]["domain_bootstrap_seed"] = "5"
    with pytest.raises(ConfigurationError, match="belong to domain_method 'slam'"):
        _run(document, store_root, tmp_path / "work")


def test_a_record_year_the_cache_lacks_is_an_input_error(tmp_path: Path) -> None:
    # The cache holds the stores 1980 to 1987; the engine's lookup of 1979 is a LookupError, an unreadable input.
    store_root, _ = _store(tmp_path)
    with pytest.raises(InputError, match="1979") as caught:
        _run(_document(record_first_year="1979"), store_root, tmp_path / "work")
    assert caught.value.exit_code == 3


def test_a_record_the_stores_do_not_cover_is_refused_before_any_chunk_is_fetched(tmp_path: Path, served,
                                                                                monkeypatch) -> None:
    from stochastics.gridded.fetch import HttpObjectSource

    store_root, _ = _store(tmp_path)
    defaults = HttpObjectSource.__init__.__defaults__
    monkeypatch.setattr(HttpObjectSource.__init__, "__defaults__", (served.url, *defaults[1:]))
    # The source serves the stores 1980 to 1987: 1979 has none, refused before a precipitation chunk is fetched.
    document = _document(aorc_chunk_source="archive", confirm_archive_download="true", record_first_year="1979")
    document["inputs"] = document["inputs"][:1]
    with pytest.raises(InputError, match="record years 1979 have no AORC store at the source") as caught:
        _run(document, store_root, tmp_path / "work-archive")
    assert caught.value.exit_code == 3
    assert not [r for r in served.anonymous_requests() if "APCP_surface/" in r.path]
    # The cache route refuses the same record at the same point.
    with pytest.raises(InputError, match="record years 1979 have no AORC store in the aorc_cache input"):
        _run(_document(record_first_year="1979"), store_root, tmp_path / "work-cache")


def test_record_days_no_store_holds_are_refused(tmp_path: Path, monkeypatch) -> None:
    import numpy as np
    from stochastics.gridded import stamps

    store_root, _ = _store(tmp_path)
    original = stamps.read_store_coordinates

    def late_start(cache, year):
        # A store whose time axis starts on 3 May, as the 1979 store starts on 1 February.
        coordinates = original(cache, year)
        time = np.asarray(coordinates.time)
        return SimpleNamespace(latitude=coordinates.latitude, longitude=coordinates.longitude,
                               time=time[time >= np.datetime64(f"{year}-05-03T00:00:00")])

    monkeypatch.setattr(stamps, "read_store_coordinates", late_start)
    with pytest.raises(InputError, match="holds a stamp of the record days 1980-05-01, 1980-05-02") as caught:
        _run(_document(), store_root, tmp_path / "work")
    assert caught.value.exit_code == 3


@pytest.mark.parametrize("attributes", [{"aorc_source": "signed-mirror"}, {"confirm_archive_download": "true"},
                                        {"archive_base_url": "https://mirror.example/aorc"}],
                         ids=["aorc_source", "confirm_archive_download", "archive_base_url"])
def test_download_settings_with_the_cache_input_are_refused(tmp_path: Path, attributes: dict) -> None:
    # The aorc_cache input serves the record, so a download setting would be ignored: refused (exit 2).
    name = next(iter(attributes))
    with pytest.raises(ConfigurationError, match=name) as caught:
        cli.validate_payload(cli.load_payload_file(write_payload(_document(**attributes), tmp_path)))
    assert caught.value.exit_code == 2


def test_the_record_days_window_and_coarsening_are_the_engines(tmp_path: Path, served, monkeypatch, spy) -> None:
    """Season days, the search-window grid, day stamps, scan ranges and the coarsened reader come from Stochastics."""
    season = spy("stochastics.domain", "season_days")
    window = spy("stochastics.domain", "search_window_grid")
    reader = spy("stochastics.domain", "coarsened_day_reader")
    stamps = spy("stochastics.exports.rainyday", "day_stamps")
    ranges = spy("stochastics.exports.rainyday", "day_scan_ranges")
    store_root, _ = _store(tmp_path)
    outcome, = _run(_document(coarsen_to_kilometres="2", domain_values="[1.5]"), store_root, tmp_path / "work")
    assert outcome.summary["coarsening_factor"] == 2
    assert season and season[0][0] == (1980, 1987, "0501", "0503")
    assert window and reader and reader[0][0][1:] == (2, "mean")
    assert any(len(args[0]) == len(DAYS) for args, _ in stamps)  # the record check reads every day at once
    from stochastics.gridded.fetch import HttpObjectSource

    defaults = HttpObjectSource.__init__.__defaults__
    monkeypatch.setattr(HttpObjectSource.__init__, "__defaults__", (served.url, *defaults[1:]))
    document = _document(aorc_chunk_source="archive", confirm_archive_download="true")
    document["inputs"] = document["inputs"][:1]
    document["outputs"][0]["paths"] = {
        "transposition_domains": "{ATTR::scenario}/{ATTR::output_root}/domain/archive.geojson"}
    _run(document, store_root, tmp_path / "work-archive")
    assert ranges and len(ranges[-1][0][0]) == len(DAYS)
