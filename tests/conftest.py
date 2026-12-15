"""Shared fixtures: the committed six-storm fixture seeded into a local store, and payload helpers."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "six-storm"
PAYLOADS = ROOT / "payloads"

STUDY_ROOT = "model-library/six-storm-fixture"
"""The store key root of the sample payloads (store FFRD, params root /model-library/{ATTR::study})."""

DATA = f"{STUDY_ROOT}/baseline/data"
OUTPUT = f"{STUDY_ROOT}/baseline/simulations"


def seed_store(store_root: Path) -> Path:
    """Copy the fixture into ``<store_root>/FFRD`` at the keys the sample payloads read; return the store dir."""
    store = store_root / "FFRD"
    data = store / DATA
    (data / "catalog").mkdir(parents=True, exist_ok=True)
    (data / "geometry").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE / "synthetic-six-storm.stormcat", data / "catalog" / "synthetic-six-storm.stormcat")
    for name in ("watershed.geojson", "transposition-domain.geojson"):
        shutil.copyfile(FIXTURE / name, data / "geometry" / name)
    (data / "fragility").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE / "fragility-curves.json", data / "fragility" / "fragility-curves.json")
    (store / OUTPUT).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE / "seeds.json", store / OUTPUT / "seeds.json")
    return store


SHG_FIXTURE = ROOT / "tests" / "fixtures" / "shg-storms"
SHG_STUDY_ROOT = "model-library/shg-storms-fixture"
"""The store key root of the HEC export payloads (``payloads/hec-exports.payload.json``)."""

SHG_DATA = f"{SHG_STUDY_ROOT}/baseline/data"
SHG_OUTPUT = f"{SHG_STUDY_ROOT}/baseline/simulations"


def _seed_directory(source: Path, target: Path) -> None:
    """Copy a fixture directory into a store with the directory index a plugin output carries."""
    from stochastics_plugin.checkpoint import DIRECTORY_INDEX, canonical_json, directory_index

    shutil.copytree(source, target)
    (target / DIRECTORY_INDEX).write_bytes(canonical_json(directory_index(target)))


def seed_shg_store(store_root: Path) -> Path:
    """Copy the shg-storms fixture into ``<store_root>/FFRD`` at the keys the HEC payload reads; return the store."""
    store = store_root / "FFRD"
    data = store / SHG_DATA
    for directory in ("catalog", "geometry", "domain", "hms", "normal"):
        (data / directory).mkdir(parents=True, exist_ok=True)
    for name in ("shg-storms.stormcat", "shg-storms-mm.stormcat", "shg-storms-wide.stormcat"):
        shutil.copyfile(SHG_FIXTURE / name, data / "catalog" / name)
    for name in ("watershed.geojson", "transposition-domain.geojson"):
        shutil.copyfile(SHG_FIXTURE / name, data / "geometry" / name)
    for name in ("SST.met", "SST.control"):
        shutil.copyfile(SHG_FIXTURE / "hms" / name, data / "hms" / name)
    shutil.copyfile(SHG_FIXTURE / "normal-grid.tif", data / "normal" / "normal-grid.tif")
    for name in ("shg.geometry", "shg.shg4k"):
        _seed_directory(SHG_FIXTURE / name, data / "domain" / name)
    _seed_directory(SHG_FIXTURE / "aorc-cache", data / "aorc-cache")
    (store / SHG_OUTPUT).mkdir(parents=True, exist_ok=True)
    return store


def payload_document(name: str) -> dict[str, Any]:
    """Return a sample payload as a dictionary (to edit before writing it to a file)."""
    return json.loads((PAYLOADS / f"{name}.payload.json").read_text(encoding="utf-8"))


def write_payload(document: dict[str, Any], directory: Path, name: str = "payload.json") -> Path:
    """Write a payload dictionary and return its path."""
    path = directory / name
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


@pytest.fixture
def store_root(tmp_path: Path) -> Path:
    """A local store root seeded with the fixture."""
    root = tmp_path / "stores"
    seed_store(root)
    return root


MODE2_FIXTURE = ROOT / "tests" / "fixtures" / "mode2"
MODE2_STUDY_ROOT = "model-library/mode2-fixture"
"""The store key root of the rainfall-frequency payloads (``payloads/rainfall-frequency*.payload.json``)."""

MODE2_DATA = f"{MODE2_STUDY_ROOT}/baseline/data/mode2"
MODE2_OUTPUT = f"{MODE2_STUDY_ROOT}/baseline/simulations"


def seed_mode2_store(store_root: Path) -> Path:
    """Copy the mode2 fixture into ``<store_root>/FFRD`` at the keys the rainfall-frequency payloads read."""
    store = store_root / "FFRD"
    data = store / MODE2_DATA
    data.mkdir(parents=True, exist_ok=True)
    for name in ("frequency-curve.json", "stored-point-mean.json", "patterns.stochastics-patterns",
                 "areal-reduction-uncertainty.json"):
        shutil.copyfile(MODE2_FIXTURE / name, data / name)
    for name in ("pattern-summary", "forcing-units"):
        _seed_directory(MODE2_FIXTURE / name, data / name)
    (store / MODE2_OUTPUT).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(MODE2_FIXTURE / "seeds.json", store / MODE2_OUTPUT / "seeds.json")
    return store


SLAM_FIXTURE = ROOT / "tests" / "fixtures" / "slam"
SLAM_STUDY_ROOT = "model-library/slam-fixture"
"""The store key root of the SLAM build-domain tests and local-loop job."""

SLAM_DATA = f"{SLAM_STUDY_ROOT}/baseline/data"
SLAM_OUTPUT = f"{SLAM_STUDY_ROOT}/baseline/simulations"


def seed_slam_store(store_root: Path) -> Path:
    """Copy the slam fixture into ``<store_root>/FFRD``: the watershed and the eight-season chunk cache."""
    store = store_root / "FFRD"
    (store / SLAM_DATA / "geometry").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(SLAM_FIXTURE / "watershed.geojson", store / SLAM_DATA / "geometry" / "watershed.geojson")
    _seed_directory(SLAM_FIXTURE / "aorc-cache", store / SLAM_DATA / "aorc-cache")
    (store / SLAM_OUTPUT).mkdir(parents=True, exist_ok=True)
    return store


FLOWS_FIXTURE = ROOT / "tests" / "fixtures" / "flows"
FLOWS_STUDY_ROOT = "model-library/flows-fixture"
"""The store key root of the volume-frequency and chain payloads (``payloads/volume-frequency.payload.json``,
``payloads/chain-continuous.payload.json``)."""

FLOWS_DATA = f"{FLOWS_STUDY_ROOT}/baseline/data/flows"
FLOWS_OUTPUT = f"{FLOWS_STUDY_ROOT}/baseline/simulations"


def seed_flows_store(store_root: Path) -> Path:
    """Copy the flows fixture into ``<store_root>/FFRD``: the curve, the hydrographs and the records."""
    store = store_root / "FFRD"
    data = store / FLOWS_DATA
    (data / "records").mkdir(parents=True, exist_ok=True)
    for name in ("flow-curve.json", "hydrograph-patterns.json", "secondary-patterns.json", "met.csv", "inflow.csv"):
        shutil.copyfile(FLOWS_FIXTURE / name, data / name)
    shutil.copyfile(FLOWS_FIXTURE / "tributary.csv", data / "records" / "tributary.csv")
    (store / FLOWS_OUTPUT).mkdir(parents=True, exist_ok=True)
    return store


@pytest.fixture
def spy(monkeypatch):
    """Wrap a Stochastics function so a test sees that the plugin delegates to it: ``calls = spy(module, name)``.

    The wrapper records each call's arguments and returns the function's own result, so the outputs are unchanged.
    """
    import importlib

    def install(module_name: str, attribute: str) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
        module = importlib.import_module(module_name)
        owner_name, _, member = attribute.rpartition(".")
        owner = getattr(module, owner_name) if owner_name else module
        original = getattr(owner, member)
        calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        if isinstance(owner, type) and isinstance(owner.__dict__.get(member), classmethod):
            function = original.__func__

            def recorded_method(cls, *args, **kwargs):
                calls.append((args, kwargs))
                return function(cls, *args, **kwargs)

            monkeypatch.setattr(owner, member, classmethod(recorded_method))
            return calls

        def recorded(*args, **kwargs):
            calls.append((args, kwargs))
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, member, recorded)
        return calls

    return install
