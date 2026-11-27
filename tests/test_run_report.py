"""The run report's last record: the objects and bytes committed, the wall time and the process's peak memory."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from stochastics_plugin import cli
from stochastics_plugin.runtime import peak_memory_bytes
from tests.conftest import payload_document, seed_store, write_payload


def test_peak_memory_is_reported_where_the_platform_reports_it() -> None:
    import importlib.util

    peak = peak_memory_bytes()
    reported = importlib.util.find_spec("resource") or importlib.util.find_spec("psutil")
    assert (peak is not None) == bool(reported)
    assert peak is None or 1_000_000 < peak < 1_000_000_000_000


def test_the_run_report_records_bytes_wall_time_and_peak_memory(tmp_path: Path, caplog) -> None:
    store_root = tmp_path / "stores"
    seed_store(store_root)
    payload = write_payload(payload_document("prepare"), tmp_path)
    with caplog.at_level(logging.INFO, logger="stochastics_plugin.runtime"):
        cli.run_payload(cli.load_payload_file(payload), cli.local_store_factory(store_root), work_root=tmp_path / "w")
    records = [r.getMessage() for r in caplog.records if r.getMessage().startswith("prepare computed:")]
    assert len(records) == 1
    match = re.fullmatch(r"prepare computed: (\d+) objects committed \((\d+) bytes\), marker \S+, ([\d.]+) s, "
                         r"peak memory (unreported|[\d.]+ GB)", records[0])
    assert match, records[0]
    assert int(match.group(1)) >= 2 and int(match.group(2)) > 0
    assert (match.group(4) == "unreported") == (peak_memory_bytes() is None)
