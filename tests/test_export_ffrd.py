"""export-event's FFRD files: blocks.json, seeds.json and failure_elevations, equal to the Stochastics writers.

The recipe is the fragility sample payload's: IID storm occurrences laid over ten synthetic years, with a dam and a
levee location whose capacities are decided once per year. The files are those of the cloud-compute plugins
Stochastics replaces: the seed generator's (consequences-runner reads ``blocks.json``) and the fragility sampler's
(ras-runner and ressim-runner read the per-event ``failure_elevations.json``).
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError
from tests.conftest import OUTPUT, payload_document, seed_store, write_payload

DAM, LEVEE = ("133277878bd6be85ba410b8b7ff7a3ce6bf9c71ff2d0fa0a3e41d8949a1ba945#0",
              "81f37a6b9784c5ef5993c8673f5eb510419b46bd720d2347dd036e2064d2dd54#0")


def _run(document: dict[str, Any], store_root: Path, work: Path):
    payload = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(payload), cli.local_store_factory(store_root), work_root=work)


@pytest.fixture(scope="module")
def fragile(tmp_path_factory) -> dict[str, Any]:
    """The fragility sample payload run once: its recipe laid over ten synthetic years with two structures."""
    root = tmp_path_factory.mktemp("ffrd")
    store_root = root / "stores"
    seeded = seed_store(store_root)
    _run(payload_document("sample-events-fragility"), store_root, root / "work")
    return {"store_root": store_root, "seeded": seeded}


def _export(formats: list[str], name: str, **attributes: str) -> dict[str, Any]:
    """An export-event document over the fragility recipe, writing the formats under events/<name>."""
    document = copy.deepcopy(payload_document("sample-events-fragility"))
    document["inputs"] = [item for item in document["inputs"] if item["name"] in ("catalog", "watershed")] + [
        {"name": "recipe", "store_name": "FFRD", "data_paths": {},
         "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/recipes/fragility/recipe"}}]
    document["outputs"] = [{"name": "event_products", "store_name": "FFRD", "data_paths": {},
                            "paths": {"default": f"{{ATTR::scenario}}/{{ATTR::output_root}}/events/{name}"}}]
    document["actions"] = [{"name": "export-event", "type": "export-event", "description": "FFRD files",
                            "stores": [], "inputs": [], "outputs": [],
                            "attributes": {"export_formats": json.dumps(formats), **attributes}}]
    return document


def _recipe(fragile: dict[str, Any]) -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(fragile["seeded"] / OUTPUT / "recipes" / "fragility" / "recipe")


def test_the_files_are_the_stochastics_writers(fragile, tmp_path: Path) -> None:
    from stochastics.apply.fragility import failure_elevations
    from stochastics.exports.ffrd import (
        blocks_json_text,
        ffrd_blocks,
        ffrd_seeds,
        seeds_json_text,
        write_failure_elevations,
    )

    # Arrange
    document = _export(["ffrd-blocks", "ffrd-seeds", "failure-elevations"], "ffrd", numbering="exported",
                       ffrd_plugins='["ressim-runner", "consequences_lewisville"]',
                       fragility_locations=json.dumps({DAM: "Dam1", LEVEE: "LeveeA"}))

    # Act
    _run(document, fragile["store_root"], tmp_path / "work")

    # Assert: byte for byte the Stochastics writers on the same recipe and numbering.
    folder = fragile["seeded"] / OUTPUT / "events" / "ffrd"
    recipe = _recipe(fragile)
    assert (folder / "ffrd-blocks" / "blocks.json").read_text(encoding="utf-8") == blocks_json_text(
        ffrd_blocks(recipe, numbering="exported"))
    seeds = ffrd_seeds(recipe, ["ressim-runner", "consequences_lewisville"], master_seed=12345, numbering="exported")
    assert (folder / "ffrd-seeds" / "seeds.json").read_text(encoding="utf-8") == seeds_json_text(seeds)
    expected = tmp_path / "expected"
    table = failure_elevations(recipe, {DAM: "Dam1", LEVEE: "LeveeA"})
    files = write_failure_elevations(expected, recipe, table, numbering="exported")
    ours = folder / "failure-elevations"
    for path in (files.table, files.sidecar, *files.event_files):
        relative = path.relative_to(expected)
        assert (ours / relative).read_bytes() == path.read_bytes(), relative
    first = json.loads((ours / "event-data" / "1" / "system-response" / "failure_elevations.json").read_bytes())
    assert [entry["location"] for entry in first["results"]] == ["Dam1", "LeveeA"]


def test_the_block_ranges_cover_every_numbered_event_once(fragile, tmp_path: Path) -> None:
    from stochastics.exports.ffrd import ffrd_event_numbers

    # consequences-runner walks block_event_start..block_event_end of every block of a realization.
    _run(_export(["ffrd-blocks"], "blocks", numbering="exported"), fragile["store_root"], tmp_path / "work")
    blocks = json.loads((fragile["seeded"] / OUTPUT / "events" / "blocks" / "ffrd-blocks" / "blocks.json").read_bytes())
    seen = [n for block in blocks for n in range(block["block_event_start"], block["block_event_end"] + 1)]
    numbers = ffrd_event_numbers(_recipe(fragile), numbering="exported").numbers.tolist()
    assert seen == numbers == list(range(1, len(numbers) + 1))
    assert len(blocks) == 10  # every synthetic year is a block, empty years included


def test_a_no_failure_value_per_structure(fragile, tmp_path: Path) -> None:
    from stochastics.apply.fragility import failure_elevations

    _run(_export(["failure-elevations"], "values", numbering="exported",
                 fragility_locations=json.dumps({DAM: "Dam1", LEVEE: "LeveeA"}),
                 no_failure_values=json.dumps({DAM: 999.0, LEVEE: 888.0})), fragile["store_root"], tmp_path / "w")
    table = failure_elevations(_recipe(fragile), {DAM: "Dam1", LEVEE: "LeveeA"},
                               no_failure={DAM: 999.0, LEVEE: 888.0})
    sidecar = json.loads((fragile["seeded"] / OUTPUT / "events" / "values" / "failure-elevations" / "system-response"
                          / "failure_elevations.no-failure.json").read_bytes())
    assert sum(len(v) for v in sidecar["no_failure_events"].values()) == int(table.no_failure.sum())


@pytest.mark.parametrize(("formats", "attributes", "match"), [
    (["ffrd-seeds"], {}, "ffrd_plugins"),
    (["failure-elevations"], {}, "fragility_locations"),
    (["failure-elevations"], {"fragility_locations": json.dumps({"0" * 64 + "#0": "X"})}, "does not carry"),
    (["ffrd-blocks"], {"numbering": "event-index", "event_number_offset": "5"}, "numbering 'exported'"),
    (["failure-elevations"], {"fragility_locations": json.dumps({DAM: "Dam1"}), "no_failure": "refuse",
                              "no_failure_values": json.dumps({DAM: 1.0})}, "no_failure 'refuse'"),
    (["failure-elevations"], {"fragility_locations": json.dumps({DAM: "Dam1"}),
                              "no_failure_values": json.dumps({DAM: 1.0, LEVEE: 2.0})}, "not in fragility_locations"),
    (["failure-elevations"], {"fragility_locations": json.dumps({DAM: "Dam1"}), "no_failure_values": "{}"},
     "no_failure_values"),
])
def test_refusals(fragile, tmp_path: Path, formats: list[str], attributes: dict[str, str], match: str) -> None:
    with pytest.raises(ConfigurationError, match=match):
        _run(_export(formats, "refused", **attributes), fragile["store_root"], tmp_path / "work")
