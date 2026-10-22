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
    shutil.copyfile(FIXTURE / "synthetic-six-storm.pyhcatlg", data / "catalog" / "synthetic-six-storm.pyhcatlg")
    for name in ("watershed.geojson", "transposition-domain.geojson"):
        shutil.copyfile(FIXTURE / name, data / "geometry" / name)
    (store / OUTPUT).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(FIXTURE / "seeds.json", store / OUTPUT / "seeds.json")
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
