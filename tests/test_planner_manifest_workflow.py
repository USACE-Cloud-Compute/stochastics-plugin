"""Execute the shipped planner manifests against the documented seeded cache location."""

import json
import shutil
from pathlib import Path

from tests.conftest import ROOT, SHG_DATA, SHG_OUTPUT, seed_shg_store
from tests.test_actions import _run
from tests.test_manifests import _as_payload


def test_planner_manifest_exports_from_published_catalog_cache(tmp_path: Path, monkeypatch) -> None:
    stores = tmp_path / "stores"
    store = seed_shg_store(stores)
    # Model the seeder's producer location, not the unit payload fixture's input-only location.
    published = store / SHG_OUTPUT / "catalog/aorc-cache"
    published.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(store / SHG_DATA / "aorc-cache"), str(published))
    monkeypatch.setenv("CC_EVENT_NUMBER", "1")
    outcomes = []
    for name in ("sample-events-plan.json", "export-event-slices.json"):
        document = json.loads((ROOT / "manifests/compute" / name).read_text())
        outcomes.extend(_run(_as_payload(document), stores, tmp_path / "work"))
    assert [o.status for o in outcomes] == ["computed", "computed"]
    output = store / SHG_OUTPUT / "events/shg-plan/1"
    assert list(output.rglob("*.dss"))
    assert list(output.rglob("*.met"))
