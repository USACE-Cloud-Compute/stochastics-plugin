"""Worker sizing from fake cgroup v1 and v2 filesystems, with payload and environment overrides."""

from __future__ import annotations

from pathlib import Path

import pytest

from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.worker_sizing import read_cgroup_limits, resolve_workers

GIB = 1024**3


def _v2(root: Path, memory: str, cpu: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "cgroup.controllers").write_text("cpuset cpu io memory pids\n")
    (root / "memory.max").write_text(memory + "\n")
    (root / "cpu.max").write_text(cpu + "\n")
    return root


def _v1(root: Path, memory: str | None, quota: str | None, period: str = "100000",
        cpu_directory: str = "cpu,cpuacct") -> Path:
    if memory is not None:
        (root / "memory").mkdir(parents=True)
        (root / "memory" / "memory.limit_in_bytes").write_text(memory + "\n")
    if quota is not None:
        (root / cpu_directory).mkdir(parents=True)
        (root / cpu_directory / "cpu.cfs_quota_us").write_text(quota + "\n")
        (root / cpu_directory / "cpu.cfs_period_us").write_text(period + "\n")
    return root


def test_v2_limits_take_the_smaller_of_cpu_and_memory(tmp_path: Path) -> None:
    root = _v2(tmp_path / "v2", str(16 * GIB), "400000 100000")
    limits = read_cgroup_limits(root)
    assert (limits.version, limits.memory_bytes, limits.cpus) == (2, 16 * GIB, 4.0)
    sizing = resolve_workers({}, {}, root, cpu_count=16)
    assert (sizing.workers, sizing.source) == (4, "cgroup v2")
    memory_bound = resolve_workers({"memory_per_worker_megabytes": 8192}, {}, root, cpu_count=16)
    assert memory_bound.workers == 2


def test_v2_fractional_cpu_rounds_down_but_never_below_one(tmp_path: Path) -> None:
    root = _v2(tmp_path / "v2", str(GIB), "50000 100000")
    assert resolve_workers({}, {}, root).workers == 1


def test_v2_unlimited_falls_back_to_the_processor_count(tmp_path: Path) -> None:
    root = _v2(tmp_path / "v2", "max", "max 100000")
    limits = read_cgroup_limits(root)
    assert (limits.memory_bytes, limits.cpus) == (None, None)
    sizing = resolve_workers({}, {}, root, cpu_count=12)
    assert (sizing.workers, sizing.source) == (12, "processor count")


def test_v2_memory_only(tmp_path: Path) -> None:
    root = _v2(tmp_path / "v2", str(10 * GIB), "max 100000")
    assert resolve_workers({}, {}, root, cpu_count=64).workers == 3  # 10240 MiB // 3072 MiB


def test_v1_limits(tmp_path: Path) -> None:
    root = _v1(tmp_path / "v1", str(4 * GIB), "800000")
    limits = read_cgroup_limits(root)
    assert (limits.version, limits.memory_bytes, limits.cpus) == (1, 4 * GIB, 8.0)
    assert resolve_workers({}, {}, root).workers == 1  # 4096 MiB // 3072 MiB


def test_v1_unlimited_sentinels(tmp_path: Path) -> None:
    root = _v1(tmp_path / "v1", "9223372036854771712", "-1", cpu_directory="cpu")
    limits = read_cgroup_limits(root)
    assert (limits.version, limits.memory_bytes, limits.cpus) == (1, None, None)
    assert resolve_workers({}, {}, root, cpu_count=3).source == "processor count"


def test_no_cgroup_filesystem(tmp_path: Path) -> None:
    limits = read_cgroup_limits(tmp_path / "absent")
    assert limits.version is None
    assert resolve_workers({}, {}, tmp_path / "absent", cpu_count=5).workers == 5


def test_payload_override_wins_over_environment_and_cgroup(tmp_path: Path) -> None:
    root = _v2(tmp_path / "v2", str(GIB), "100000 100000")
    sizing = resolve_workers({"worker_count": 6}, {"CC_NUM_WORKERS": "3"}, root)
    assert (sizing.workers, sizing.source) == (6, "payload attribute worker_count")
    sizing = resolve_workers({}, {"CC_NUM_WORKERS": "3"}, root)
    assert (sizing.workers, sizing.source) == (3, "environment CC_NUM_WORKERS")
    assert sizing.as_dict()["memory_limit_bytes"] == GIB


@pytest.mark.parametrize("value", ["0", "-2", "many"])
def test_invalid_overrides_are_configuration_errors(tmp_path: Path, value: str) -> None:
    with pytest.raises(ConfigurationError):
        resolve_workers({}, {"CC_NUM_WORKERS": value}, tmp_path)
    with pytest.raises(ConfigurationError):
        resolve_workers({"worker_count": value}, {}, tmp_path)


def test_the_processor_count_is_the_affinity_mask(tmp_path: Path, monkeypatch) -> None:
    import os

    from stochastics_plugin import worker_sizing

    monkeypatch.setattr(os, "process_cpu_count", lambda: 2, raising=False)
    monkeypatch.setattr(os, "cpu_count", lambda: 64)
    assert worker_sizing.available_cpus() == 2
    assert resolve_workers({}, {}, tmp_path / "absent").workers == 2
    # A memory limit without a CPU quota is capped by the CPUs the process may run on.
    root = _v2(tmp_path / "v2", str(64 * GIB), "max 100000")
    assert resolve_workers({}, {}, root).workers == 2


def test_compute_threads_follow_the_cpu_quota_and_the_affinity_mask(tmp_path: Path) -> None:
    from stochastics_plugin.worker_sizing import compute_threads

    quota = read_cgroup_limits(_v2(tmp_path / "quota", "max", "250000 100000"))
    assert compute_threads(quota, cpu_count=16) == 2
    assert compute_threads(quota, cpu_count=1) == 1
    assert compute_threads(read_cgroup_limits(tmp_path / "absent"), cpu_count=6) == 6


def test_numba_threads_are_capped_unless_set_explicitly() -> None:
    import numba

    from stochastics_plugin.worker_sizing import limit_numba_threads

    before = numba.get_num_threads()
    try:
        assert limit_numba_threads(1, {}) == 1 and numba.get_num_threads() == 1
        assert limit_numba_threads(10**6, {}) == numba.config.NUMBA_NUM_THREADS
        assert limit_numba_threads(1, {"NUMBA_NUM_THREADS": "3"}) is None
        assert numba.get_num_threads() == numba.config.NUMBA_NUM_THREADS
    finally:
        numba.set_num_threads(before)


def test_a_cpu_quota_is_capped_by_the_affinity_mask(tmp_path: Path) -> None:
    # An 8-CPU quota on a process pinned to 2 CPUs (a cpuset) affords 2 workers, as it affords 2 compute threads.
    from stochastics_plugin.worker_sizing import compute_threads

    root = _v2(tmp_path / "v2", "max", "800000 100000")
    assert resolve_workers({}, {}, root, cpu_count=2).workers == 2
    assert compute_threads(read_cgroup_limits(root), 2) == 2
    both = _v2(tmp_path / "both", str(64 * GIB), "800000 100000")
    assert resolve_workers({}, {}, both, cpu_count=3).workers == 3


def test_a_memory_limit_below_one_workers_budget_is_warned(tmp_path: Path, caplog) -> None:
    import logging

    root = _v2(tmp_path / "small", str(2 * GIB), "max")
    with caplog.at_level(logging.WARNING, logger="stochastics_plugin.worker_sizing"):
        assert resolve_workers({}, {}, root, cpu_count=16).workers == 1
    assert any("below one worker's budget" in record.getMessage() for record in caplog.records)
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="stochastics_plugin.worker_sizing"):
        resolve_workers({}, {}, _v2(tmp_path / "large", str(8 * GIB), "max"), cpu_count=16)
    assert not caplog.records
