"""Choose a worker count the container can afford, from its cgroup memory and CPU limits.

Inside a container ``os.cpu_count()`` and the host memory describe the host, not the job: a pool sized from them
can exceed the job's memory limit and be killed (exit 137). ``resolve_workers`` reads the limits of the cgroup
the process runs in, version 2 (``/sys/fs/cgroup/memory.max``, ``cpu.max``) or version 1
(``memory/memory.limit_in_bytes``, ``cpu/cpu.cfs_quota_us`` over ``cpu.cfs_period_us``), and returns

    workers = max(1, min(floor(cpu limit), floor(memory limit / memory per worker)))

with each missing limit dropped from the minimum (no limit at all falls back to the processor count). The processor
count is the CPUs the process may run on (``available_cpus``: its affinity mask, which a cpuset such as Docker's
``--cpuset-cpus`` narrows), not the host's ``os.cpu_count()``, and it caps a count sized by the cgroup limits. A
memory limit below one worker's budget is logged as a warning. An explicit
worker count wins: the payload attribute ``worker_count`` first, then the ``CC_NUM_WORKERS`` environment variable
(the name storm-cloud-plugin reads); the per-worker memory budget comes from the payload attribute
``memory_per_worker_megabytes`` (default ``DEFAULT_MEMORY_PER_WORKER_MEGABYTES``).

The Stochastics kernels that run in parallel (numba ``prange``) size their thread pool from the processor count
too; ``limit_numba_threads`` caps it at the CPUs the job may use (``compute_threads``: the cgroup CPU quota and the
affinity mask), so a container on a large host does not run one thread per host CPU. The memory budget does not
apply to these threads, which share their kernel's arrays.
"""

from __future__ import annotations

import logging
import math
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError

__all__ = ["DEFAULT_MEMORY_PER_WORKER_MEGABYTES", "CgroupLimits", "WorkerSizing", "available_cpus", "compute_threads",
           "limit_numba_threads", "read_cgroup_limits", "resolve_workers"]

log = logging.getLogger("stochastics_plugin.worker_sizing")

DEFAULT_MEMORY_PER_WORKER_MEGABYTES = 3072
"""The default memory budget of one worker, in MiB: storm-cloud-plugin's measured AORC window plus headroom.
Stochastics' archive scan reports its own estimate (``stochastics.gridded.scan.scan_memory_estimate``); pass a
measured value through ``memory_per_worker_megabytes`` (cc-standards STD-PLG-030)."""

_UNLIMITED = 1 << 62
"""Byte counts at or above this are the kernel's "no limit" sentinels (cgroup v1 reports 2**63 rounded to pages)."""

MEBIBYTE = 1024 * 1024


@dataclass(frozen=True)
class CgroupLimits:
    """The limits read from the cgroup filesystem.

    Parameters
    ----------
    version : int or None
        1 or 2, or None when no cgroup filesystem was found.
    memory_bytes : int or None
        The memory limit, or None when unlimited.
    cpus : float or None
        The CPU quota in CPUs, or None when unlimited.
    """

    version: int | None
    memory_bytes: int | None
    cpus: float | None


@dataclass(frozen=True)
class WorkerSizing:
    """A resolved worker count and how it was decided.

    Parameters
    ----------
    workers : int
        The worker count, at least 1.
    source : str
        ``"payload attribute worker_count"``, ``"environment CC_NUM_WORKERS"``, ``"cgroup v1"``,
        ``"cgroup v2"`` or ``"processor count"``.
    limits : CgroupLimits
        The limits read (also when an override decided).
    memory_per_worker_megabytes : int
        The budget used.
    """

    workers: int
    source: str
    limits: CgroupLimits
    memory_per_worker_megabytes: int

    def as_dict(self) -> dict[str, Any]:
        """Return a JSON-ready summary (for the run log).

        Returns
        -------
        dict
            The worker count, its source, the cgroup version and limits, and the memory per worker.
        """
        return {"workers": self.workers, "source": self.source, "cgroup_version": self.limits.version,
                "memory_limit_bytes": self.limits.memory_bytes, "cpu_limit": self.limits.cpus,
                "memory_per_worker_megabytes": self.memory_per_worker_megabytes}


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return None


def _bytes(text: str | None) -> int | None:
    if text is None or text == "max":
        return None
    try:
        value = int(text)
    except ValueError:
        return None
    return None if value <= 0 or value >= _UNLIMITED else value


def _v1_directory(root: Path, controller: str) -> Path | None:
    for name in (controller, f"{controller},cpuacct", f"cpuacct,{controller}"):
        if (root / name).is_dir():
            return root / name
    return None


def read_cgroup_limits(root: Path | str = "/sys/fs/cgroup") -> CgroupLimits:
    """Read the memory and CPU limits of a cgroup filesystem mounted at ``root``.

    Parameters
    ----------
    root : pathlib.Path or str, default "/sys/fs/cgroup"
        The mount point (a container sees its own cgroup there).

    Returns
    -------
    CgroupLimits
        Version 2 when ``cgroup.controllers`` exists at the root, version 1 when a ``memory`` or ``cpu``
        controller directory exists, otherwise no limits.
    """
    root = Path(root)
    if (root / "cgroup.controllers").is_file():
        memory = _bytes(_read(root / "memory.max"))
        cpus = None
        quota = _read(root / "cpu.max")
        if quota:
            parts = quota.split()
            if len(parts) == 2 and parts[0] != "max":
                try:
                    cpus = int(parts[0]) / int(parts[1])
                except (ValueError, ZeroDivisionError):
                    cpus = None
        return CgroupLimits(2, memory, cpus if cpus and cpus > 0 else None)
    memory_dir = _v1_directory(root, "memory")
    cpu_dir = _v1_directory(root, "cpu")
    if memory_dir is None and cpu_dir is None:
        return CgroupLimits(None, None, None)
    memory = _bytes(_read(memory_dir / "memory.limit_in_bytes")) if memory_dir else None
    cpus = None
    if cpu_dir is not None:
        try:
            quota = int(_read(cpu_dir / "cpu.cfs_quota_us") or "-1")
            period = int(_read(cpu_dir / "cpu.cfs_period_us") or "0")
        except ValueError:
            quota, period = -1, 0
        if quota > 0 and period > 0:
            cpus = quota / period
    return CgroupLimits(1, memory, cpus)


def available_cpus() -> int:
    """Return the CPUs this process may run on.

    The affinity mask where the platform reports one (``os.process_cpu_count``, then ``os.sched_getaffinity``),
    else ``os.cpu_count()``.

    Returns
    -------
    int
        The processor count, at least 1.
    """
    counter = getattr(os, "process_cpu_count", None)  # Python 3.13+: the affinity mask
    if counter is not None:
        return max(1, int(counter() or 1))
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        return max(1, len(affinity(0)))
    return max(1, int(os.cpu_count() or 1))


def compute_threads(limits: CgroupLimits, cpu_count: int | None = None) -> int:
    """Return the threads a compute kernel may use: the cgroup CPU quota (rounded down) capped by the processors.

    Parameters
    ----------
    limits : CgroupLimits
        The container's cgroup limits; ``cpus`` is None without a CPU quota.
    cpu_count : int, optional
        The processor count; ``available_cpus()`` when None.

    Returns
    -------
    int
        The thread count, at least 1.
    """
    count = cpu_count if cpu_count is not None else available_cpus()
    if limits.cpus is not None:
        count = min(count, math.floor(limits.cpus))
    return max(1, int(count))


def limit_numba_threads(threads: int, environment: Mapping[str, str] | None = None) -> int | None:
    """Cap numba's parallel thread count at ``threads``.

    An explicit ``NUMBA_NUM_THREADS`` in the environment is the operator's choice and is kept. The count can only
    lower numba's pool, which numba sizes once, at import, from the processor count.

    Parameters
    ----------
    threads : int
        The thread count the run may use (``compute_threads``).
    environment : mapping, optional
        The environment to read ``NUMBA_NUM_THREADS`` from; ``os.environ`` when None.

    Returns
    -------
    int or None
        The count set, or None when ``NUMBA_NUM_THREADS`` was given and numba was left alone.
    """
    env = os.environ if environment is None else environment
    if str(env.get("NUMBA_NUM_THREADS", "")).strip():
        return None
    import numba

    count = max(1, min(int(threads), int(numba.config.NUMBA_NUM_THREADS)))
    numba.set_num_threads(count)
    return count


def _positive_int(value: Any, name: str) -> int:
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ConfigurationError(f"{name} must be a positive integer; got {value!r}.") from None
    if number < 1:
        raise ConfigurationError(f"{name} must be a positive integer; got {value!r}.")
    return number


def resolve_workers(attributes: Mapping[str, Any] | None = None, environment: Mapping[str, str] | None = None,
                    cgroup_root: Path | str = "/sys/fs/cgroup", cpu_count: int | None = None) -> WorkerSizing:
    """Return the worker count: payload override, environment override, cgroup limits, or the processor count.

    Parameters
    ----------
    attributes : mapping, optional
        The validated action attributes (``worker_count``, ``memory_per_worker_megabytes``).
    environment : mapping, optional
        The environment (``CC_NUM_WORKERS``); the process environment by default.
    cgroup_root : pathlib.Path or str, default "/sys/fs/cgroup"
        The cgroup mount point.
    cpu_count : int, optional
        The processor count used without a CPU limit; ``available_cpus()`` by default.

    Returns
    -------
    WorkerSizing
        The decision.

    Raises
    ------
    ConfigurationError
        If an override is not a positive integer.
    """
    attributes = attributes or {}
    env = os.environ if environment is None else environment
    budget = _positive_int(attributes.get("memory_per_worker_megabytes", DEFAULT_MEMORY_PER_WORKER_MEGABYTES),
                           "memory_per_worker_megabytes")
    limits = read_cgroup_limits(cgroup_root)
    if limits.memory_bytes is not None and limits.memory_bytes < budget * MEBIBYTE:
        log.warning("the memory limit (%d MiB) is below one worker's budget (memory_per_worker_megabytes %d MiB): "
                    "a single worker may be killed for memory (exit 137)", limits.memory_bytes // MEBIBYTE, budget)
    if attributes.get("worker_count") not in (None, ""):
        return WorkerSizing(_positive_int(attributes["worker_count"], "worker_count"),
                            "payload attribute worker_count", limits, budget)
    if env.get("CC_NUM_WORKERS", "").strip():
        return WorkerSizing(_positive_int(env["CC_NUM_WORKERS"], "CC_NUM_WORKERS"), "environment CC_NUM_WORKERS",
                            limits, budget)
    candidates = []
    if limits.cpus is not None:
        candidates.append(max(1, math.floor(limits.cpus)))
    if limits.memory_bytes is not None:
        candidates.append(max(1, limits.memory_bytes // (budget * MEBIBYTE)))
    if candidates:
        # The affinity mask (a cpuset) bounds the CPUs too, under a CPU quota as well as without one.
        candidates.append(cpu_count if cpu_count is not None else available_cpus())
        return WorkerSizing(max(1, min(candidates)), f"cgroup v{limits.version}", limits, budget)
    count = cpu_count if cpu_count is not None else available_cpus()
    return WorkerSizing(max(1, int(count)), "processor count", limits, budget)
