"""A scan-geometry build-domain on a SLAM domain file: transposition_domain_selection names the domain.

A SLAM build-domain run on the slam fixture writes the domain file; the scan-geometry run then reads it with the
archive commands replaced by a recorder that keeps the domain file each command was given. The chosen file is also
handed to the engine's ``build_scan_geometry`` on the fixture's cache, whose ``SourceFile`` records its name and
SHA-256: the geometry's own provenance names the chosen domain.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError
from tests.conftest import SLAM_FIXTURE, SLAM_OUTPUT, payload_document, seed_slam_store, write_payload

pytestmark = pytest.mark.engine

DOMAINS = f"{SLAM_OUTPUT}/domain"


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _slam(name: str, mode: str, values: str) -> dict[str, Any]:
    document = payload_document("build-domain-slam")
    document["attributes"]["study"] = "slam-fixture"
    action = document["actions"][0]
    action["attributes"] = {"domain_method": "slam", "record_first_year": "1980", "record_last_year": "1987",
                            "season_start": "0501", "season_end": "0503", "storm_duration_hours": "24",
                            "domain_mode": mode, "domain_values": values, "bootstrap_trials": "200",
                            "domain_bootstrap_seed": "20261023", "aorc_chunk_source": "cache-input"}
    document["inputs"] = [
        {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed.geojson"},
         "data_paths": {}, "store_name": "FFRD"},
        {"name": "aorc_cache", "paths": {"default": "{ATTR::scenario}/data/aorc-cache"}, "data_paths": {},
         "store_name": "FFRD"}]
    document["outputs"][0]["paths"] = {
        "transposition_domains": f"{{ATTR::scenario}}/{{ATTR::output_root}}/domain/{name}.geojson"}
    return document


@pytest.fixture(scope="module")
def slam_store(tmp_path_factory) -> tuple[Path, Path]:
    """A store with two SLAM domain files: SIM at 1.5 and 3, SIG at 0.05 and 0.25 (mean composite)."""
    root = tmp_path_factory.mktemp("selection")
    store_root = root / "stores"
    store = seed_slam_store(store_root)
    _run(_slam("similarity", "SIM", "[1.5, 3]"), store_root, root / "work-sim")
    _run(_slam("significance", "SIG", "[0.05, 0.25]"), store_root, root / "work-sig")
    shutil.copyfile(SLAM_FIXTURE / "watershed.geojson", store / DOMAINS / "plain.geojson")
    return store_root, store


class GeometryRecorder:
    """Stands in for ``stochastics.cli.archive.run_command``: keeps each command and the domain file it read."""

    def __init__(self, keep: Path) -> None:
        self.commands: list[list[str]] = []
        self.domains: list[Path] = []
        self.keep = keep

    def __call__(self, argv, out) -> int:
        self.commands.append(list(argv))
        option = dict(zip(argv[1::2], argv[2::2], strict=False))
        domain = Path(option["--domain"])
        kept = self.keep / f"{len(self.domains)}-{domain.name}"
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(domain, kept)
        self.domains.append(kept)
        Path(option["--out"]).mkdir(parents=True)
        (Path(option["--out"]) / f"{argv[0]}.json").write_text("{}")
        return 0


@pytest.fixture
def recorder(tmp_path: Path, monkeypatch) -> GeometryRecorder:
    import stochastics.cli.archive as archive

    recorded = GeometryRecorder(tmp_path / "kept")
    monkeypatch.setattr(archive, "run_command", recorded)
    return recorded


def _scan(source: str, selection: str | None, name: str = "chosen") -> dict[str, Any]:
    document = payload_document("build-domain")
    document["attributes"]["study"] = "slam-fixture"
    action = document["actions"][0]
    action["attributes"] = {"geometry_name": name, "confirm_archive_download": "true", "storm_duration_hours": "24"}
    if selection is not None:
        action["attributes"]["transposition_domain_selection"] = selection
    document["inputs"] = [
        {"name": "transposition_domain", "paths": {"default": f"{{ATTR::scenario}}/{{ATTR::output_root}}/domain/"
                                                              f"{source}.geojson"}, "data_paths": {},
         "store_name": "FFRD"},
        {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed.geojson"},
         "data_paths": {}, "store_name": "FFRD"}]
    paths = {"geometry": f"{{ATTR::scenario}}/{{ATTR::output_root}}/domain/{name}.geometry",
             "sampling_map": f"{{ATTR::scenario}}/{{ATTR::output_root}}/domain/{name}.shg4k"}
    if selection is not None:
        paths["domain_selection"] = f"{{ATTR::scenario}}/{{ATTR::output_root}}/domain/{name}.selection.json"
    document["outputs"][0]["paths"] = paths
    return document


@pytest.mark.parametrize(("source", "selection", "identity", "key", "value"), [
    ("similarity", "similarity:mean:1.5", "similarity:mean:1.5", "area_mult", 1.5),
    ("similarity", "similarity:3", "similarity:mean:3", "area_mult", 3.0),
    ("significance", "significance:0.05", "significance:mean:0.05", "GSL", 0.05),
    ("significance", "significance:mean:0.25", "significance:mean:0.25", "GSL", 0.25),
])
def test_the_named_domain_feeds_the_scan_geometry(slam_store, recorder, tmp_path: Path, source: str, selection: str,
                                                  identity: str, key: str, value: float) -> None:
    from stochastics_plugin.checkpoint import sha256_file

    store_root, store = slam_store
    name = identity.replace(":", "-")
    outcome, = _run(_scan(source, selection, name=name), store_root, tmp_path / "work")
    assert [c[0] for c in recorder.commands] == ["geometry", "sampling-map"]
    geometry_domain, map_domain = recorder.domains
    assert geometry_domain.read_bytes() == map_domain.read_bytes()
    assert geometry_domain.name.endswith(f"transposition-domain.{identity.replace(':', '-')}.geojson")
    chosen = json.loads(geometry_domain.read_text(encoding="utf-8"))
    source_document = json.loads((store / DOMAINS / f"{source}.geojson").read_text(encoding="utf-8"))
    expected = [f for f in source_document["features"] if f["properties"].get(key) == value]
    assert chosen == {"type": "FeatureCollection", "features": expected} and len(expected) == 1
    record = json.loads((store / DOMAINS / f"{name}.selection.json").read_text(encoding="utf-8"))
    assert record["format"] == "stochastics.plugin.domain-selection" and record["identity"] == identity
    assert record["selection"] == selection and record["properties"] == expected[0]["properties"]
    assert record["source_file_sha256"] == sha256_file(store / DOMAINS / f"{source}.geojson")
    assert record["domain_file_sha256"] == sha256_file(geometry_domain)
    assert record["source_metadata"] == source_document["metadata"]
    assert outcome.summary["transposition_domain_selection"]["identity"] == identity


def test_the_engine_geometry_records_the_chosen_domain(slam_store, recorder, tmp_path: Path) -> None:
    """The chosen file is a domain the engine's scan geometry builds on, and its SourceFile names it."""
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.mirror.geometry import build_scan_geometry

    from stochastics_plugin.checkpoint import sha256_file

    store_root, _ = slam_store
    _run(_scan("similarity", "similarity:mean:3"), store_root, tmp_path / "work")
    chosen = tmp_path / "transposition-domain.similarity-mean-3.geojson"
    shutil.copyfile(recorder.domains[0], chosen)
    geometry = build_scan_geometry(ChunkCache(SLAM_FIXTURE / "aorc-cache"), chosen, SLAM_FIXTURE / "watershed.geojson")
    assert geometry.domain.name == "transposition-domain.similarity-mean-3.geojson"
    assert geometry.domain.sha256 == sha256_file(chosen)


@pytest.mark.parametrize(("source", "selection", "match"), [
    ("similarity", None, "choose one with transposition_domain_selection. Available: similarity:mean:1.5, "
                         "similarity:mean:3"),
    ("similarity", "similarity:mean:7", "names no domain of the SLAM file. Available: similarity:mean:1.5, "
                                        "similarity:mean:3"),
    ("similarity", "similarity:median:1.5", "names no domain"),
    ("similarity", "significance:0.05", "names no domain"),
    ("significance", None, "Available: significance:mean:0.05, significance:mean:0.25"),
    ("plain", "similarity:2", "plain GeoJSON polygon"),
    ("similarity", "similar:2", "transposition_domain_selection"),
])
def test_a_missing_or_unknown_selection_exits_2(slam_store, recorder, tmp_path: Path, source: str,
                                                selection: str | None, match: str) -> None:
    store_root, _ = slam_store
    document = _scan(source, selection)
    document["actions"][0]["outputs"] = []
    document["outputs"][0]["paths"].pop("domain_selection", None)
    with pytest.raises(ConfigurationError, match=match) as caught:
        _run(document, store_root, tmp_path / "work")
    assert caught.value.exit_code == 2 and recorder.commands == []


def test_a_plain_geojson_needs_no_selection(slam_store, recorder, tmp_path: Path) -> None:
    store_root, _ = slam_store
    outcome, = _run(_scan("plain", None, name="plain"), store_root, tmp_path / "work")
    assert recorder.domains[0].name.endswith("plain.geojson")
    assert "transposition_domain_selection" not in outcome.summary


def test_the_slam_method_takes_no_selection(slam_store, tmp_path: Path) -> None:
    store_root, _ = slam_store
    document = _slam("other", "SIM", "[2]")
    document["actions"][0]["attributes"]["transposition_domain_selection"] = "similarity:2"
    with pytest.raises(ConfigurationError, match="belong to domain_method 'scan-geometry'"):
        _run(document, store_root, tmp_path / "work")


def _domain_file(path: Path, *values: Any) -> Path:
    from stochastics_plugin.actions._domain_selection import DOMAIN_FORMAT

    ring = [[0.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 0.0]]
    features = [{"type": "Feature", "geometry": {"type": "Polygon", "coordinates": [ring]},
                 "properties": {"mode": "SIM", "area_mult": value}} for value in values]
    path.write_text(json.dumps({"type": "FeatureCollection", "format": DOMAIN_FORMAT[0],
                                "format_version": DOMAIN_FORMAT[1], "metadata": {"composite": "mean"},
                                "features": features}), encoding="utf-8")
    return path


@pytest.mark.parametrize("value", ["large", None, True])
def test_a_domain_value_that_is_not_a_number_is_an_input_error(tmp_path: Path, value: Any) -> None:
    from stochastics_plugin.actions._domain_selection import select_domain
    from stochastics_plugin.errors import InputError

    path = _domain_file(tmp_path / "domains.geojson", 2, value)
    with pytest.raises(InputError, match="not a number") as caught:
        select_domain(path, "similarity:mean:2", tmp_path / "work")
    assert caught.value.exit_code == 3


def test_two_domains_of_one_selection_are_refused(tmp_path: Path) -> None:
    from stochastics_plugin.actions._domain_selection import select_domain
    from stochastics_plugin.errors import InputError

    path = _domain_file(tmp_path / "domains.geojson", 2, 2.0, 3)
    with pytest.raises(InputError, match="holds 2 domains") as caught:
        select_domain(path, "similarity:2", tmp_path / "work")
    assert caught.value.exit_code == 3
    target, record = select_domain(path, "similarity:3", tmp_path / "work")
    assert record["identity"] == "similarity:mean:3" and target.is_file()
