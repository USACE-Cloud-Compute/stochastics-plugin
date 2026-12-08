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
    assert identity["hydrostochastics"] == "0.3.0" and identity["pynumerics"] == "2.3.0"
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
    allowed = SdkObjectStore(_data_store())
    assert run_self_check(PAYLOADS, stores=[(allowed, "root")]) == 0
    assert json.loads(capsys.readouterr().out)["store_probes"]["FFRD"].startswith("ok")
    denied = _data_store()
    denied._session = _DeniedSession()
    assert run_self_check(PAYLOADS, stores=[(SdkObjectStore(denied), "root")]) == 2
    report = json.loads(capsys.readouterr().out)
    assert "s3:ListBucket" in report["store_probes"]["FFRD"] and report["result"] == "failed (exit code 2)"


def _sdk_store(name: str, root: str, session=None):
    from types import SimpleNamespace

    from tests.test_storage import _FakeSession

    store = SimpleNamespace(name=name, store_type="S3", params={"root": root}, profile=name)
    store.full_path = lambda relative: store.params["root"] + "/" + relative
    store._session = session or _FakeSession()
    return store


def _fake_manager(monkeypatch, stores=None, error: BaseException | None = None) -> None:
    """Replace the SDK's PluginManager with one whose payload declares ``stores`` (or that raises ``error``)."""
    from types import SimpleNamespace

    import cc.plugin_manager

    class Manager(cc.plugin_manager.PluginManager):
        def __init__(self) -> None:
            if error is not None:
                raise error

        def get_payload(self):
            return SimpleNamespace(stores=list(stores or []), actions=[], attributes={})

    monkeypatch.setattr(cc.plugin_manager, "PluginManager", Manager)


def test_self_check_probes_every_payload_store_below_its_own_root(capsys, monkeypatch) -> None:
    import stochastics_plugin.self_check as module

    monkeypatch.setattr(module, "numerics_runtime_identity", lambda: {"matches_declared": True})
    ffrd, aorc = _sdk_store("FFRD", "/model-library/study"), _sdk_store("AORC", "mirror/aorc")
    looked: list[str] = []
    for store in (ffrd, aorc):
        filestore = store._session.filestore
        original = filestore.get_object_info

        def recorded(path, original=original):
            looked.append(path)
            return original(path)
        filestore.get_object_info = recorded
    _fake_manager(monkeypatch, [ffrd, aorc])
    monkeypatch.setenv("CC_PAYLOAD_ID", "payload-1")
    assert run_self_check(PAYLOADS) == 0
    probes = json.loads(capsys.readouterr().out)["store_probes"]
    assert set(probes) == {"FFRD", "AORC"} and all(value.startswith("ok") for value in probes.values())
    assert [key.split("/.stochastics-plugin-probe/")[0] for key in looked] == ["model-library/study", "mirror/aorc"]
    # The probe only reads: nothing was written, copied or deleted.
    assert not ffrd._session.filestore.objects and not aorc._session.filestore.objects


def test_self_check_skips_the_store_probe_without_a_payload(capsys, monkeypatch) -> None:
    import stochastics_plugin.self_check as module

    monkeypatch.setattr(module, "numerics_runtime_identity", lambda: {"matches_declared": True})
    monkeypatch.delenv("CC_PAYLOAD_ID", raising=False)
    _fake_manager(monkeypatch, error=AssertionError("the payload must not be loaded"))
    assert run_self_check(PAYLOADS) == 0
    probes = json.loads(capsys.readouterr().out)["store_probes"]
    assert list(probes) == ["(none)"] and "CC_PAYLOAD_ID" in probes["(none)"]


def test_self_check_reports_missing_store_credentials_as_a_configuration_error(capsys, monkeypatch) -> None:
    import stochastics_plugin.self_check as module

    monkeypatch.setattr(module, "numerics_runtime_identity", lambda: {"matches_declared": True})
    monkeypatch.setenv("CC_PAYLOAD_ID", "payload-1")
    _fake_manager(monkeypatch, error=KeyError("FFRD_AWS_ACCESS_KEY_ID"))
    assert run_self_check(PAYLOADS) == 2
    report = json.loads(capsys.readouterr().out)
    assert report["result"] == "failed (exit code 2)"
    assert "FFRD_AWS_ACCESS_KEY_ID" in json.dumps(report["store_probes"])
