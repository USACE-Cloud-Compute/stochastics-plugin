"""Each action's happy path on the committed six-storm fixture, through the plugin runtime and the engine.

The chain prepare -> sample-events -> export-event -> resample-catalog runs once per module (the engine's compiled
kernels are built on first use); the tests read its outputs back through the engine and compare them with direct
engine calls. build-domain and build-catalog read the AORC archive, so their tests replace the archive command
with a recorder and check the commands the plugin issues.
"""

from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from tests.conftest import FIXTURE, OUTPUT, PAYLOADS, payload_document, seed_store, write_payload

pytestmark = pytest.mark.engine


def _run(payload: Path | dict[str, Any], store_root: Path, work: Path, tmp: Path | None = None):
    if isinstance(payload, dict):
        payload = write_payload(payload, tmp or work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(payload), cli.local_store_factory(store_root), work_root=work)


@pytest.fixture(scope="module")
def chain(tmp_path_factory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("chain")
    store_root = root / "stores"
    store = seed_store(store_root)
    outcomes = _run(PAYLOADS / "chain.payload.json", store_root, root / "work")
    return {"root": root, "store_root": store_root, "out": store / OUTPUT, "outcomes": outcomes}


def test_chain_computes_every_action(chain) -> None:
    assert [(o.action, o.status) for o in chain["outcomes"]] == [
        ("prepare", "computed"), ("sample-events", "computed"), ("export-event", "computed"),
        ("resample-catalog", "computed")]
    again = _run(PAYLOADS / "chain.payload.json", chain["store_root"], chain["root"] / "work-again")
    assert [o.status for o in again] == ["skipped"] * 4
    assert [o.run_key for o in again] == [o.run_key for o in chain["outcomes"]]


def _binding():
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.geometry.spatial import rasterize, valid_placements

    catalog, _, valid = load_blob(FIXTURE / "synthetic-six-storm.stormcat")
    watershed = rasterize(read_geojson_polygon(FIXTURE / "watershed.geojson", "TEST", "TEST"), catalog.grid)
    domain = rasterize(read_geojson_polygon(FIXTURE / "transposition-domain.geojson", "TEST", "TEST"),
                       catalog.grid).restrict(valid)
    return catalog, watershed, valid_placements(watershed, domain)


def test_prepare_writes_a_cache_the_engine_restores(chain) -> None:
    from stochastics.transposition.prepared import load_prepared

    summary = json.loads((chain["out"] / "prepare" / "prepare-summary.json").read_text())
    catalog, watershed, region = _binding()
    assert summary["catalog_content_fingerprint"] == catalog.content_fingerprint
    assert summary["valid_placements"] == len(region.placement_indices)
    assert summary["watershed_cells"] == 2 and summary["design"]["strata_count"] == 2
    assert sum(summary["stratum_masses"]) == pytest.approx(1.0, abs=1e-15)
    kernels, enumeration = load_prepared(chain["out"] / "prepare" / "six-storm.prepared.npz", catalog, watershed,
                                         region)
    assert kernels.is_prepared and enumeration is None


def test_sample_events_recipe_equals_the_direct_engine_call(chain) -> None:
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.parquet import read_recipe
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import UniformTranspositionDesign
    from stochastics.transposition.kernels import ResponseKernels

    recipe = read_recipe(chain["out"] / "recipes" / "point-estimate")
    catalog, watershed, region = _binding()
    kernels = ResponseKernels(catalog, watershed, region).prepare()
    direct = generate_sst_fixed_quota(UniformTranspositionDesign(2), catalog, kernels,
                                      grid=GridDeclaration(1.0, 5, 1.0, unit_system="Metric"), events_per_stratum=5,
                                      master_seed=12345)
    assert recipe.manifest.fingerprint == direct.manifest.fingerprint
    ours, theirs = recipe.events(), direct.events()
    for name in ("storm_index", "placement_index", "weight", "basin_average_depth", "draw_id"):
        assert list(ours.columns[name]) == list(theirs.columns[name]), name
    manifests = sorted(p.name for p in (chain["out"] / "recipes" / "point-estimate-manifests").iterdir())
    assert manifests == [".files.json", "realization-0.events.csv", "realization-0.events.parquet"]


def test_export_event_row_is_the_events_draw(chain) -> None:
    import pyarrow.parquet as pq
    from stochastics.recipe.parquet import read_recipe

    recipe = read_recipe(chain["out"] / "recipes" / "point-estimate")
    events = recipe.events()
    position = int(np.flatnonzero(np.asarray(events.columns["event_index"]) == 3)[0])
    row = pq.read_table(chain["out"] / "events" / "event-3" / "event-event-3.events.parquet")
    assert row.num_rows == 1
    assert row["event_id"][0].as_py() == events.columns["draw_id"][position]
    assert row["storm_index"][0].as_py() == int(events.columns["storm_index"][position])
    full = pq.read_table(chain["out"] / "events" / "event-3" / "event-realization-0.events.parquet")
    assert row["event_id"][0].as_py() in full["event_id"].to_pylist()


def test_export_event_selects_the_row_offset_from_first_event_number(chain, tmp_path: Path) -> None:
    # CC events numbered from 1: CC event 4 is recipe row 3, the row the 0-based payload exports as event 3.
    store_root = tmp_path / "stores"
    store = seed_store(store_root)
    shutil.copytree(chain["out"] / "recipes" / "point-estimate", store / OUTPUT / "recipes" / "point-estimate")
    document = payload_document("export-event")
    document["actions"][0]["attributes"].update({"event_index": "4", "first_event_number": "1"})
    _run(document, store_root, tmp_path / "work")
    name = "event-event-3.events.parquet"
    expected = (chain["out"] / "events" / "event-3" / name).read_bytes()
    assert (store / OUTPUT / "events" / "event-3" / name).read_bytes() == expected
    document["actions"][0]["attributes"].update({"event_index": "0"})
    with pytest.raises(ConfigurationError, match="precedes first_event_number"):
        _run(document, store_root, tmp_path / "work-refused")


def test_resample_catalog_equals_the_direct_engine_draws(chain) -> None:
    import pyarrow.parquet as pq
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.knowledge.outer_loop import KnowledgeConfig, draw_knowledge

    directory = chain["out"] / "catalog-realizations"
    summary = json.loads((directory / "resample.json").read_text())
    catalog, _, _ = load_blob(FIXTURE / "synthetic-six-storm.stormcat")
    draws = draw_knowledge(KnowledgeConfig(catalog_uncertainty=StormCatalogSource(), catalog=catalog,
                                           lambda_basin=catalog.operative_arrival_rate), 4, 2026)
    assert summary["rate_scale"] == [float(v) for v in draws.rate_scale]
    assert summary["streams"] == ["Catalog.Uncertainty"]
    realizations = pq.read_table(directory / "realizations.parquet")
    assert realizations.num_rows == 4
    assert realizations["lambda_basin"].to_pylist() == [float(v) for v in draws.lambda_basin]


def test_two_runs_are_bitwise_identical(chain, tmp_path: Path) -> None:
    store_root = tmp_path / "stores"
    store = seed_store(store_root)
    _run(PAYLOADS / "chain.payload.json", store_root, tmp_path / "work")
    first, second = chain["out"], store / OUTPUT
    files = sorted(p.relative_to(first) for p in first.rglob("*") if p.is_file() and p.name != "seeds.json")
    assert files == sorted(p.relative_to(second) for p in second.rglob("*") if p.is_file() and p.name != "seeds.json")
    for relative in files:
        assert (first / relative).read_bytes() == (second / relative).read_bytes(), relative


def test_full_uncertainty_with_the_catalog_bootstrap(tmp_path: Path) -> None:
    from stochastics.recipe.parquet import read_recipe

    store_root = tmp_path / "stores"
    store = seed_store(store_root)
    document = payload_document("sample-events")
    attributes = document["actions"][0]["attributes"]
    attributes.update({"uncertainty_mode": "FullUncertainty", "realization_count": "3",
                       "catalog_uncertainty": "year-block-bootstrap"})
    document["inputs"] = [s for s in document["inputs"] if s["name"] != "prepared"]
    _run(write_payload(document, tmp_path), store_root, tmp_path / "work")
    recipe = read_recipe(store / OUTPUT / "recipes" / "point-estimate")
    assert (recipe.manifest.mode, recipe.manifest.counts.realizations) == ("FullUncertainty", 3)
    assert recipe.manifest.seeds.stream_layout == "stochastics-full-uncertainty-v1"
    manifests = sorted(p.name for p in (store / OUTPUT / "recipes" / "point-estimate-manifests").glob("*.parquet"))
    assert manifests == [f"realization-{r}.events.parquet" for r in range(3)]


def test_engine_refusal_is_a_configuration_error(tmp_path: Path) -> None:
    store_root = tmp_path / "stores"
    seed_store(store_root)
    document = payload_document("sample-events")
    document["actions"][0]["attributes"]["realization_count"] = "2"  # PointEstimate holds one realization
    with pytest.raises(ConfigurationError, match="sst-mode|one realization"):
        _run(write_payload(document, tmp_path), store_root, tmp_path / "work")


def test_engine_gaps_are_stubs(tmp_path: Path, monkeypatch) -> None:
    """An export format whose Stochastics module a build lacks is a stub naming that module, before any input."""
    import stochastics_plugin.actions.export_event as export_event

    store_root = tmp_path / "stores"
    seed_store(store_root)
    monkeypatch.setitem(export_event.ENGINE_EXPORTERS, "storms-csv",
                        ("stochastics.exports.not_in_this_build", ("write_storms_csv",)))
    document = payload_document("export-event")
    document["actions"][0]["attributes"]["export_formats"] = '["storms-csv"]'
    document["actions"][0]["attributes"]["basin_path_template"] = "basins/{event_number}"
    with pytest.raises(UnsupportedRequestError, match="stochastics.exports.not_in_this_build"):
        _run(write_payload(document, tmp_path), store_root, tmp_path / "work")


class ArchiveRecorder:
    """Stands in for ``stochastics.cli.gridded.run_command``: records each command and writes its outputs."""

    def __init__(self, status: int = 0) -> None:
        self.commands: list[list[str]] = []
        self.status = status

    def __call__(self, argv, out) -> int:
        self.commands.append(list(argv))
        print(f"recorded {argv[0]}", file=out)
        if self.status:
            return self.status
        option = dict(zip(argv[1::2], argv[2::2], strict=False))
        if argv[0] == "fetch" and "--yes" in argv:
            Path(option["--cache-dir"]).mkdir(parents=True, exist_ok=True)
            (Path(option["--cache-dir"]) / "stores.json").write_text("{}")
        if argv[0] in ("geometry", "sampling-map"):
            Path(option["--out"]).mkdir(parents=True)
            (Path(option["--out"]) / f"{argv[0]}.json").write_text("{}")
        elif argv[0] in ("stats", "rank"):
            Path(option["--out"]).write_text("table\n")
        elif argv[0] == "catalog":
            shutil.copyfile(FIXTURE / "synthetic-six-storm.stormcat", option["--out"])
        return 0


def test_build_domain_and_build_catalog_issue_the_archive_commands(tmp_path: Path, monkeypatch) -> None:
    import stochastics.cli.gridded as archive

    recorder = ArchiveRecorder()
    monkeypatch.setattr(archive, "run_command", recorder)
    store_root = tmp_path / "stores"
    store = seed_store(store_root)
    data = store / "model-library/six-storm-fixture/baseline/data/geometry"
    shutil.copyfile(data / "watershed.geojson", data / "watershed-wgs84.geojson")
    shutil.copyfile(data / "transposition-domain.geojson", data / "transposition-domain-wgs84.geojson")
    _run(PAYLOADS / "build-domain.payload.json", store_root, tmp_path / "work")
    # The temperature chunks need a real chunk cache: tests/test_catalog_outputs.py covers them.
    document = payload_document("build-catalog")
    document["actions"][0]["attributes"]["include_temperature_chunks"] = "false"
    _run(write_payload(document, tmp_path, "build-catalog.json"), store_root, tmp_path / "work")
    assert [c[0] for c in recorder.commands] == ["geometry", "sampling-map", "fetch", "stats", "rank", "catalog"]
    geometry, fetch, catalog = recorder.commands[0], recorder.commands[2], recorder.commands[5]
    assert "--yes" in geometry and geometry[geometry.index("--out") + 1].endswith("trinity.geometry")
    assert fetch[fetch.index("--first-start") + 1] == "2022-11-01T00" and "--yes" in fetch
    assert catalog[catalog.index("--top") + 1] == "2" and catalog[catalog.index("--record-years") + 1] == "1.0"
    out = store / OUTPUT
    assert (out / "domain" / "trinity.geometry" / "geometry.json").is_file()
    assert (out / "catalog" / "trinity.catalog").read_bytes() == (FIXTURE / "synthetic-six-storm.stormcat").read_bytes()
    assert sorted(p.name for p in (out / "catalog" / "reports").iterdir()) == [".files.json", "ranked-storms.csv",
                                                                              "storm-stats.csv"]
    assert (out / "catalog" / "aorc-cache" / "stores.json").read_text() == "{}"


def test_unconfirmed_download_is_a_configuration_error(tmp_path: Path, monkeypatch) -> None:
    import stochastics.cli.gridded as archive

    recorder = ArchiveRecorder()
    monkeypatch.setattr(archive, "run_command", recorder)
    store_root = tmp_path / "stores"
    store = seed_store(store_root)
    data = store / "model-library/six-storm-fixture/baseline/data/geometry"
    shutil.copyfile(data / "watershed.geojson", data / "watershed-wgs84.geojson")
    shutil.copyfile(data / "transposition-domain.geojson", data / "transposition-domain-wgs84.geojson")
    document = payload_document("build-domain")
    document["actions"][0]["attributes"]["confirm_archive_download"] = "false"
    with pytest.raises(ConfigurationError, match="confirm_archive_download"):
        _run(write_payload(document, tmp_path), store_root, tmp_path / "work")
    assert "--budget-only" in recorder.commands[0]


def test_stormhub_archive_with_traversal_is_refused(tmp_path: Path) -> None:
    from stochastics_plugin.actions.build_catalog import _events_directory, _safe_extract

    archive = tmp_path / "events.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("../escape.txt", "x")
    with pytest.raises(InputError, match="unsafe path"):
        _safe_extract(archive, tmp_path / "out")
    nested = tmp_path / "tree" / "72hr-events"
    (nested / "1").mkdir(parents=True)
    assert _events_directory(tmp_path / "tree") == nested
    (tmp_path / "flat").mkdir()
    with pytest.raises(InputError, match="no numbered rank"):
        _events_directory(tmp_path / "flat")


def test_resample_catalog_takes_its_annualizing_rate_from_the_engine(tmp_path: Path, spy) -> None:
    calls = spy("stochastics.knowledge.outer_loop", "KnowledgeConfig.storm_transposition")
    store_root = tmp_path / "stores"
    seed_store(store_root)
    outcome, = _run(PAYLOADS / "resample-catalog.payload.json", store_root, tmp_path / "work")
    assert outcome.status == "computed" and len(calls) == 1
    args, kwargs = calls[0]
    assert args[1] == 1.0 and type(kwargs["catalog_uncertainty"]).__name__ == "StormCatalogSource"


def test_export_event_refuses_event_index_0_under_the_default_numbering_at_validation(tmp_path: Path) -> None:
    # A whole recipe's CC events are numbered from first_event_number, 1 by default: event 0 is refused before
    # any input is fetched, and is accepted once the run says it is numbered from 0.
    document = payload_document("export-event")
    document["actions"][0]["attributes"]["event_index"] = "0"
    payload = cli.load_payload_file(write_payload(document, tmp_path, "zero.json"))
    with pytest.raises(ConfigurationError, match="first_event_number 1") as caught:
        cli.validate_payload(payload)
    assert caught.value.exit_code == 2
    document["actions"][0]["attributes"]["first_event_number"] = "0"
    assert cli.validate_payload(cli.load_payload_file(write_payload(document, tmp_path, "zero-ok.json"))) == [
        "export-event"]
