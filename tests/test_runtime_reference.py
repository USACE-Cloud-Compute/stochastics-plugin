"""``docs/runtime-reference.md``'s measured-resources table has a row for every action."""

from __future__ import annotations

import re

from stochastics_plugin.registry import ACTIONS
from tests.conftest import ROOT


def _rows() -> list[list[str]]:
    text = (ROOT / "docs" / "runtime-reference.md").read_text(encoding="utf-8")
    table = text[text.index("## Measured resources"):]
    table = table[table.index("| Action | Size |"):]
    rows = []
    for line in table.splitlines()[2:]:
        if not line.startswith("|"):
            break
        rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return rows


def test_every_action_has_a_row() -> None:
    named = {match.group(1) for row in _rows() if (match := re.fullmatch(r"`([a-z-]+)`", row[0]))}
    assert named == set(ACTIONS), sorted(set(ACTIONS) ^ named)


def test_a_row_states_its_figures_or_that_they_are_not_measured() -> None:
    for row in _rows():
        assert len(row) == 7, row
        assert row[2] and "pending" not in row[2], row  # every row measured, or marked not measured
        if "not measured" not in row[2]:
            assert row[1] and row[6], row  # a measured row names its size and how it was measured
