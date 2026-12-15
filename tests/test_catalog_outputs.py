"""``build-catalog`` outputs beyond the blob: forced storm dates, the published chunk cache and temperature chunks.

The archive commands are replaced by a recorder (no network): ``fetch`` fills the cache with the committed shg-storms
AORC cache (precipitation and temperature), ``stats`` and ``rank`` write placeholder tables, and ``catalog`` copies the
shg-storms inch blob and, with ``--forced-dates``, writes a forced-storms record for it through the engine's own
writer. The temperature chunks are planned by the engine's ``TemperatureExtractor`` and fetched by its
``StoreFetcher``, which finds every one cached. The published cache then serves ``export-event``.
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError
from tests.conftest import SHG_DATA, SHG_FIXTURE, SHG_OUTPUT, payload_document, seed_shg_store, write_payload

pytestmark = pytest.mark.engine

FORCED_DATE = "1980-05-02T10"
CATALOG = f"{SHG_OUTPUT}/catalog"


class CatalogRecorder:
    """Stands in for ``stochastics.cli.gridded.run_command`` over the shg-storms fixture."""

    def __init__(self) -> None:
        self.commands: list[list[str]] = []

    def __call__(self, argv, out) -> int:
        self.commands.append(list(argv))
        option = dict(zip(argv[1::2], argv[2::2], strict=False))
        if argv[0] == "fetch":
            if "--yes" in argv:
                shutil.copytree(SHG_FIXTURE / "aorc-cache", option["--cache-dir"], dirs_exist_ok=True)
        elif argv[0] in ("stats", "rank"):
            Path(option["--out"]).write_text("table\n")
        elif argv[0] == "catalog":
            shutil.copyfile(SHG_FIXTURE / "shg-storms.stormcat", option["--out"])
            if "--forced-dates" in option:
                _write_forced_record(Path(option["--out"]), option["--forced-mode"])
        print(f"recorded {argv[0]}", file=out)
        return 0


def _write_forced_record(blob: Path, mode: str) -> None:
    """Write the forced-storms record of the fixture blob: its last storm forced, as the engine writes records."""
    from stochastics.catalog.blob import load_blob
    from stochastics.gridded.assemble import (
        ForcedStorm,
        ForcedStormsRecord,
        forced_storms_path,
        statistical_arrival_rate,
        write_forced_storms,
    )

    catalog, header, _ = load_blob(blob)
    storms = tuple(ForcedStorm(storm.storm_date, entry.source_rank, index == 2, FORCED_DATE if index == 2 else None,
                               index != 2) for index, (storm, entry) in enumerate(zip(catalog.storms, header,
                                                                                      strict=True)))
    draft = ForcedStormsRecord(catalog.content_fingerprint, mode, (FORCED_DATE,), 3, 30, "statistical", 1.0, storms)
    rate = statistical_arrival_rate(catalog.storms, draft)
    write_forced_storms(forced_storms_path(blob), ForcedStormsRecord(
        catalog.content_fingerprint, mode, (FORCED_DATE,), 3, 30, "statistical", rate, storms))


def _build_document(**attributes: Any) -> dict[str, Any]:
    """The build-catalog payload over the shg-storms domain, with every output path declared."""
    document = payload_document("build-catalog")
    document["attributes"]["study"] = "shg-storms-fixture"
    document["inputs"][0]["paths"] = {"geometry": "{ATTR::scenario}/data/domain/shg.geometry",
                                      "sampling_map": "{ATTR::scenario}/data/domain/shg.shg4k"}
    document["outputs"][0]["paths"] = {
        "default": "{ATTR::scenario}/{ATTR::output_root}/catalog/shg.catalog",
        "reports": "{ATTR::scenario}/{ATTR::output_root}/catalog/reports",
        "forced_storms": "{ATTR::scenario}/{ATTR::output_root}/catalog/shg.catalog-forced.json",
        "aorc_cache": "{ATTR::scenario}/{ATTR::output_root}/catalog/aorc-cache"}
    action = document["actions"][0]["attributes"]
    action.update({"catalog_name": "shg", "first_window_start": "1980-05-01T00", "last_window_start": "1980-05-02T17",
                   "storm_duration_hours": "6", "storm_count": "3", "forced_dates": f'["{FORCED_DATE}"]',
                   "include_temperature_chunks": "true"})
    for name, value in attributes.items():
        if value is None:
            action.pop(name, None)
        else:
            action[name] = value
    return document


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


@pytest.fixture
def recorder(monkeypatch) -> CatalogRecorder:
    import stochastics.cli.gridded as archive

    recorded = CatalogRecorder()
    monkeypatch.setattr(archive, "run_command", recorded)
    return recorded


def test_forced_dates_reach_the_catalog_command_and_the_record_is_published(tmp_path: Path, recorder) -> None:
    from stochastics.gridded.assemble import read_forced_storms

    store_root = tmp_path / "stores"
    store = seed_shg_store(store_root)
    outcome, = _run(_build_document(), store_root, tmp_path / "work")
    catalog = recorder.commands[[c[0] for c in recorder.commands].index("catalog")]
    option = dict(zip(catalog[1::2], catalog[2::2], strict=False))
    assert option["--forced-dates"] == f'["{FORCED_DATE}"]' and option["--forced-mode"] == "enter"
    assert option["--rank-buffer"] == "24" and option["--rank-threshold"] == "1.0"
    assert "--ranked-storms" in option and "--forced-arrival-rate" not in option
    published = store / CATALOG / "shg.catalog-forced.json"
    record = read_forced_storms(published)
    assert record.content_fingerprint == outcome.summary["content_fingerprint"]
    assert outcome.summary["forced_storms"] == {"mode": "enter", "forced": 1, "forced_would_have_ranked": 0,
                                                "arrival_rate_rule": "statistical",
                                                "statistical_arrival_rate": record.statistical_arrival_rate}
    from stochastics.gridded.assemble import forced_storms_path

    shutil.copyfile(SHG_FIXTURE / "shg-storms.stormcat", tmp_path / "direct.catalog")
    _write_forced_record(tmp_path / "direct.catalog", "enter")
    assert published.read_bytes() == forced_storms_path(tmp_path / "direct.catalog").read_bytes()


def test_replace_candidates_reads_no_ranking_and_passes_the_rate_rule(tmp_path: Path, recorder) -> None:
    store_root = tmp_path / "stores"
    seed_shg_store(store_root)
    _run(_build_document(forced_mode="replace-candidates", include_temperature_chunks=None), store_root,
         tmp_path / "work")
    catalog = recorder.commands[-1]
    assert catalog[0] == "catalog" and "--ranked-storms" not in catalog
    assert catalog[catalog.index("--forced-mode") + 1] == "replace-candidates"
    _run(_build_document(forced_arrival_rate="record-count", include_temperature_chunks=None), store_root,
         tmp_path / "work-rate")
    catalog = recorder.commands[-1]
    assert catalog[catalog.index("--forced-arrival-rate") + 1] == "record-count"


@pytest.mark.parametrize(("attributes", "match"), [
    ({"forced_mode": "replace-candidates", "forced_arrival_rate": "statistical"}, "replace-candidates"),
    ({"forced_dates": None, "forced_arrival_rate": "statistical"}, "only with forced_dates"),
    ({"catalog_source": "stormhub-tree"}, "aorc-archive"),
])
def test_forced_options_are_refused_before_any_input(tmp_path: Path, recorder, attributes: dict, match: str) -> None:
    store_root = tmp_path / "stores"
    seed_shg_store(store_root)
    with pytest.raises(ConfigurationError, match=match):
        _run(_build_document(**attributes), store_root, tmp_path / "work")
    assert recorder.commands == []


def test_forced_dates_need_the_forced_storms_output(tmp_path: Path, recorder) -> None:
    store_root = tmp_path / "stores"
    seed_shg_store(store_root)
    document = _build_document()
    del document["outputs"][0]["paths"]["forced_storms"]
    with pytest.raises(ConfigurationError, match="forced_storms"):
        _run(document, store_root, tmp_path / "work")
    document = _build_document(forced_dates=None)
    with pytest.raises(ConfigurationError, match="forced_storms output is written only with forced_dates"):
        _run(document, store_root, tmp_path / "work")


def test_the_chunk_cache_is_published_with_its_temperature_chunks(tmp_path: Path, recorder) -> None:
    store_root = tmp_path / "stores"
    store = seed_shg_store(store_root)
    outcome, = _run(_build_document(), store_root, tmp_path / "work")
    published = store / CATALOG / "aorc-cache"
    fixture = sorted(p.relative_to(SHG_FIXTURE / "aorc-cache").as_posix()
                     for p in (SHG_FIXTURE / "aorc-cache").rglob("*") if p.is_file())
    files = sorted(p.relative_to(published).as_posix() for p in published.rglob("*") if p.is_file())
    assert files == sorted([*fixture, ".files.json"]) and not any(name.endswith(".lock") for name in files)
    for name in fixture:
        assert (published / name).read_bytes() == (SHG_FIXTURE / "aorc-cache" / name).read_bytes(), name
    assert any(name.startswith("aorc-v1.1-1km/1980.zarr/TMP_2maboveground/") for name in files)
    temperature = outcome.summary["temperature_chunks"]
    assert temperature["objects_required"] > 0 and temperature["objects_fetched"] == 0
    assert temperature["objects_already_cached"] == temperature["objects_required"]
    assert outcome.summary["aorc_cache_files"] == len(fixture)


def test_a_stormhub_tree_publishes_no_chunk_cache(tmp_path: Path, recorder) -> None:
    store_root = tmp_path / "stores"
    store = seed_shg_store(store_root)
    (store / SHG_DATA / "stormhub.zip").write_bytes(b"")
    document = _build_document(catalog_source="stormhub-tree", forced_dates=None, include_temperature_chunks=None)
    del document["outputs"][0]["paths"]["forced_storms"]
    document["actions"][0]["inputs"] = [{"name": "stormhub_events", "paths": {"default": "{ATTR::scenario}/data/"
                                                                                       "stormhub.zip"},
                                         "data_paths": {}, "store_name": "FFRD"}]
    with pytest.raises(ConfigurationError, match="aorc_cache output"):
        _run(document, store_root, tmp_path / "work")


def test_export_event_reads_the_published_cache(tmp_path: Path, recorder) -> None:
    """build-catalog publishes the cache once; export-event's DSS from it equals the engine's extraction."""
    from stochastics.catalog.blob import load_blob

    from tests.test_export_formats import _dss_cells, _expected_dss_cells

    store_root = tmp_path / "stores"
    store = seed_shg_store(store_root)
    _run(_build_document(), store_root, tmp_path / "work")
    shutil.rmtree(store / SHG_DATA / "aorc-cache")  # only the published cache is left
    document = payload_document("hec-exports")
    sample, export = document["actions"]
    sample["inputs"][0]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/catalog/shg.catalog"
    export["attributes"]["export_formats"] = '["dss-precipitation"]'
    export["inputs"][1]["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/catalog/shg.catalog"
    export["inputs"] = [s for s in export["inputs"] if s["name"] not in ("meteorologic_model",
                                                                         "control_specification")]
    cache = next(source for source in export["inputs"] if source["name"] == "aorc_cache")
    cache["paths"]["default"] = "{ATTR::scenario}/{ATTR::output_root}/catalog/aorc-cache"
    outcomes = _run(document, store_root, tmp_path / "work-export")
    summary = outcomes[1].summary["dss"]
    assert summary["temperature"] is True
    catalog, _, _ = load_blob(store / CATALOG / "shg.catalog")
    cells = _dss_cells(store / SHG_OUTPUT / "events" / "shg-event-2" / "dss-precipitation" / summary["file"])
    expected = _expected_dss_cells(catalog.storms[summary["storm_index"]].storm_date, temperature=True)
    assert sorted(cells) == sorted(expected)
    for pathname, values in expected.items():
        assert np.array_equal(cells[pathname].view(np.uint32), values.view(np.uint32)), pathname


def test_temperature_chunks_need_the_published_cache(tmp_path: Path) -> None:
    # Without the aorc_cache output the temperature chunks would be fetched and discarded: refused (exit 2).
    document = _build_document()
    document["outputs"][0]["paths"].pop("aorc_cache")
    with pytest.raises(ConfigurationError, match="aorc_cache") as caught:
        cli.validate_payload(cli.load_payload_file(write_payload(document, tmp_path)))
    assert caught.value.exit_code == 2


@pytest.mark.parametrize("profile", [None, "stormhub-6819c65", "stormhub", "strict"])
def test_the_ranking_profile_reaches_rank_and_catalog(tmp_path: Path, recorder, profile: str | None) -> None:
    from stochastics.gridded.mirror.ranking import DEFAULT_RANKING_PROFILE, RANKING_PROFILES

    store_root = tmp_path / "stores"
    seed_shg_store(store_root)
    _run(_build_document(ranking_profile=profile, include_temperature_chunks=None), store_root, tmp_path / "work")
    expected = DEFAULT_RANKING_PROFILE if profile is None else profile
    passed = {c[0]: c[c.index("--profile") + 1] for c in recorder.commands if "--profile" in c}
    assert passed == {"rank": expected, "catalog": expected}
    assert DEFAULT_RANKING_PROFILE == "stormhub-6819c65"
    from stochastics_plugin.validation import load_schema

    declared = load_schema("build-catalog")["properties"]["attributes"]["properties"]["ranking_profile"]
    assert (declared["default"], tuple(declared["enum"])) == (DEFAULT_RANKING_PROFILE, RANKING_PROFILES)
