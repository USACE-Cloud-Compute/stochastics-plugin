"""``docs/stubs.md`` lists every format ``export-event`` writes through Stochastics, with the functions it calls."""

from __future__ import annotations

import re
from pathlib import Path

from stochastics_plugin.actions.export_event import ENGINE_EXPORTERS

ROOT = Path(__file__).resolve().parents[1]


def _format_rows() -> dict[str, str]:
    """The export table: each row's formats (backticked in its first cell) to its functions cell."""
    text = (ROOT / "docs" / "stubs.md").read_text(encoding="utf-8")
    table = text[text.index("| Format | Functions |"):]
    rows = {}
    for line in table.split("\n")[2:]:
        if not line.startswith("|"):
            break
        first, functions = (cell.strip() for cell in line.strip("|").split("|")[:2])
        for name in re.findall(r"`([a-z0-9-]+)`", first):
            rows[name] = functions
    return rows


def test_every_engine_format_has_a_row_naming_its_functions() -> None:
    rows = _format_rows()
    assert set(ENGINE_EXPORTERS) <= set(rows), sorted(set(ENGINE_EXPORTERS) - set(rows))
    for export_format, (module, names) in ENGINE_EXPORTERS.items():
        named = set(re.findall(r"`(?:[\w.]+\.)?(\w+)`", rows[export_format]))
        assert set(names) <= named, (export_format, sorted(set(names) - named))
        assert module.rsplit(".", 1)[-1] in rows[export_format], (export_format, module)


def test_no_tracker_column() -> None:
    text = (ROOT / "docs" / "stubs.md").read_text(encoding="utf-8")
    assert "HYDRO" not in text
