"""The self-check (the container's smoke test) and the run identities."""

from __future__ import annotations

import json

import pytest

from stochastics_plugin.self_check import run_self_check
from stochastics_plugin.versions import engine_identity, identity_digest
from tests.conftest import PAYLOADS


def test_engine_identity_is_static_and_complete() -> None:
    identity = engine_identity()
    assert set(identity) == {"stochastics_plugin", "hydrostochastics", "stochastics_commit", "pynumerics",
                             "cc_py_sdk", "numerics_version", "numerics_sha256"}
    assert identity["hydrostochastics"] == "0.2.0" and identity["pynumerics"] == "2.3.0"
    assert len(identity["numerics_sha256"]) == 64
    assert len(identity_digest()) == 64


@pytest.mark.engine
def test_self_check_loads_numerics_and_validates_every_sample_payload(capsys) -> None:
    assert run_self_check(PAYLOADS) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "ok"
    assert report["numerics_loaded"]["sha256"] == report["identity"]["numerics_sha256"]
    assert set(report["engine_modules"].values()) == {"ok"}
    assert set(report["engine_functions"].values()) == {"ok"} and "normalized-dss" in report["engine_functions"]
    assert len(report["sample_payloads"]) == len(list(PAYLOADS.glob("*.payload.json")))


def test_self_check_fails_without_payloads(tmp_path, capsys, monkeypatch) -> None:
    import stochastics_plugin.self_check as module

    monkeypatch.setattr(module, "numerics_runtime_identity", lambda: {"matches_declared": True})
    assert run_self_check(tmp_path) == 2
    assert "no *.payload.json file" in capsys.readouterr().out


def test_self_check_probes_a_missing_key_and_fails_on_access_denied(capsys, monkeypatch) -> None:
    import stochastics_plugin.self_check as module
    from stochastics_plugin.storage import SdkObjectStore
    from tests.test_storage import _data_store, _DeniedSession

    monkeypatch.setattr(module, "numerics_runtime_identity", lambda: {"matches_declared": True})
    assert module.environment_stores({}) == []
    allowed = SdkObjectStore(_data_store())
    assert run_self_check(PAYLOADS, stores=[(allowed, "root")]) == 0
    assert json.loads(capsys.readouterr().out)["store_probes"]["FFRD"].startswith("ok")
    denied = _data_store()
    denied._session = _DeniedSession()
    assert run_self_check(PAYLOADS, stores=[(SdkObjectStore(denied), "root")]) == 2
    report = json.loads(capsys.readouterr().out)
    assert "s3:ListBucket" in report["store_probes"]["FFRD"] and report["result"] == "failed (exit code 2)"
