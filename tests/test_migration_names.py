"""``docs/guide/migration.md`` names only actions, attributes, inputs, outputs and values that exist.

Every backticked name in the plugin's column of the guide's tables (the second cell of each row) is an action of the
registry, an export format, or a name or value declared in an action schema: an attribute, a data source, a path
key, or an enumerated value. Names of the replaced plugins sit in the first cell and are not checked.
"""

from __future__ import annotations

import json
import re
from typing import Any

from stochastics_plugin.actions.export_event import ENGINE_EXPORTERS
from stochastics_plugin.registry import ACTIONS
from tests.conftest import ROOT

GUIDE = ROOT / "docs" / "guide" / "migration.md"
NAME = re.compile(r"^[a-z][a-z0-9_-]*$")


def _declared(node: Any, names: set[str]) -> None:
    """Collect every property name and every enumerated or constant string value of a schema."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "properties" and isinstance(value, dict):
                names.update(value)
            elif key in ("enum", "const"):
                names.update(v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str))
            _declared(value, names)
    elif isinstance(node, list):
        for item in node:
            _declared(item, names)


def _known() -> set[str]:
    names = set(ACTIONS) | set(ENGINE_EXPORTERS)
    for path in (ROOT / "src" / "stochastics_plugin" / "schemas").glob("*.schema.json"):
        _declared(json.loads(path.read_text(encoding="utf-8")), names)
    return names


def _plugin_cells() -> list[str]:
    """The second cell of every table row of the guide, header and rule rows excluded."""
    cells = []
    for line in GUIDE.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|") or set(line) <= set("|- "):
            continue
        parts = [part.strip() for part in line.strip("|").split("|")]
        if len(parts) >= 2 and parts[1] not in ("stochastics-plugin", "Reads"):
            cells.append(parts[1])
    return cells


def test_every_plugin_name_the_guide_gives_exists() -> None:
    known = _known()
    named = {token for cell in _plugin_cells() for token in re.findall(r"`([^`]+)`", cell) if NAME.match(token)}
    assert named, "the guide names no plugin action or attribute"
    assert not named - known, sorted(named - known)


def test_every_replaced_plugin_has_a_section_and_its_parity_page() -> None:
    text = GUIDE.read_text(encoding="utf-8")
    for heading, page in [("Seed generator", "seed-generator-parity.md"), ("hms-mutator", "hms-mutator-inventory.md"),
                          ("SLAM", "slam-parity.md"), ("storm-cloud", "storm-cloud-parity.md"),
                          ("Fragility sampler", "fragility-sampler-parity.md"),
                          ("Frequency-curve aggregation", "frequency-curve-aggregator-parity.md")]:
        section = text[text.index(f"## {heading}"):]
        assert f"../parity/{page}" in section.split("\n## ", 1)[0], heading
    for rule in ("Fishnets need no export", "basin-record-gen stays a prerequisite"):
        assert rule in text
