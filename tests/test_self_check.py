"""The self-check (the container's smoke test) and the run identities."""

from __future__ import annotations

import json

import pytest

from stochastics_plugin.self_check import run_self_check
from stochastics_plugin.versions import engine_identity, identity_digest
from tests.conftest import PAYLOADS


def test_engine_identity_is_static_and_complete() -> None:
    identity = engine_identity()
    assert set(identity) == {"stochastics_plugin", "hydrostochastics", "stochastics_commit", "rmc_numerics",
                             "cc_py_sdk", "numerics_version", "numerics_sha256"}
    assert identity["hydrostochastics"] == "0.2.0" and identity["rmc_numerics"] == "2.3.0.dev1"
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
