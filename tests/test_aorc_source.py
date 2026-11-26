"""The AORC source through the actions: the anonymous route and the signed mirror read the same bytes, same run key.

``tests.object_server`` serves the shg-storms fixture's 1980 store twice on one local port: anonymously at the root
(standing in for the public NOAA bucket, which the engine's default URL is pointed at) and in a bucket that checks
every request's AWS Signature Version 4 against its own credentials. export-event's archive fallback and
build-catalog's fetch run once on each route; the run keys are equal (the mirror run of a computed request skips on
its checkpoint), the products are equal, every mirror request is signed and verified, and no credential reaches a
log record, a summary or a checkpoint.
"""

from __future__ import annotations

import json
import logging
import shutil
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.checkpoint import identity_attributes
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.exit_codes import ExitCode, classify
from tests.conftest import SHG_FIXTURE, SHG_OUTPUT, payload_document, seed_shg_store, write_payload
from tests.object_server import Credentials, fixture_store_objects, serve

pytestmark = pytest.mark.engine

BUCKET = "aorc-mirror"
KEY_ID = "AKIDLOCALMIRROR0001"
SECRET = "local-mirror-secret-0001"
TOKEN = "local-mirror-session-token-0001"
SECRETS = (KEY_ID, SECRET, TOKEN)


@pytest.fixture(scope="module")
def server():
    with serve(fixture_store_objects(SHG_FIXTURE / "aorc-cache"), BUCKET, Credentials(KEY_ID, SECRET, TOKEN)) as state:
        yield state


@pytest.fixture
def anonymous_root(server, monkeypatch) -> str:
    """Point the engine's default AORC root (the CLI's, HttpObjectSource's and KeptAliveObjectSource's) at the
    server's anonymous root.

    ``StoreFetcher``'s own source is a ``KeptAliveObjectSource`` (Stochastics ``328f4697``), whose ``base_url``
    default is its own: without it the anonymous route reads the public bucket.
    """
    import stochastics.cli._common as common
    from stochastics.archive import fetch

    monkeypatch.setattr(common, "AORC_BUCKET_URL", server.url)
    for source in (fetch.HttpObjectSource, getattr(fetch, "KeptAliveObjectSource", None)):
        if source is not None and "__init__" in vars(source):
            defaults = source.__init__.__defaults__
            monkeypatch.setattr(source.__init__, "__defaults__", (server.url, *defaults[1:]))
    return server.url


def _profile(server) -> dict[str, str]:
    """The cloud-compute AORC credentials profile as it reaches the container, plus the local endpoint."""
    return {"AORC_AWS_ACCESS_KEY_ID": KEY_ID, "AORC_AWS_SECRET_ACCESS_KEY": SECRET, "AORC_AWS_SESSION_TOKEN": TOKEN,
            "AORC_AWS_DEFAULT_REGION": "us-east-1", "AORC_AWS_S3_BUCKET": BUCKET, "AORC_AWS_ENDPOINT": server.url,
            "AORC_S3_ALLOW_HTTP": "true"}


@pytest.fixture
def mirror_profile(server, monkeypatch) -> dict[str, str]:
    profile = _profile(server)
    for name, value in profile.items():
        monkeypatch.setenv(name, value)
    return profile


def _run(document: dict[str, Any], store_root: Path, work: Path):
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _sampled_store(root: Path) -> tuple[Path, Path]:
    """A seeded shg-storms store with the HEC payload's recipe, and its root."""
    store_root = root / "stores"
    store = seed_shg_store(store_root)
    document = payload_document("hec-exports")
    document["actions"] = [document["actions"][0]]
    _run(document, store_root, root / "work-sample")
    return store_root, store


def _archive_export(**attributes: Any) -> dict[str, Any]:
    """export-event of the HEC payload on the archive fallback: DSS with temperature and the NetCDF days."""
    document = payload_document("hec-exports")
    document["actions"] = [document["actions"][1]]
    action = document["actions"][0]
    action["attributes"].update({"export_formats": '["dss-precipitation", "netcdf"]', "aorc_chunk_source": "archive",
                                 "confirm_archive_download": "true", **attributes})
    action["inputs"] = [s for s in action["inputs"] if s["name"] != "aorc_cache"]
    return document


def _files(folder: Path) -> dict[str, bytes]:
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in sorted(folder.rglob("*")) if p.is_file()}


def _no_secret(*texts: str) -> None:
    for text in texts:
        for secret in SECRETS[1:]:
            assert secret not in text


def test_export_event_reads_the_signed_mirror_with_the_anonymous_run_key(server, anonymous_root, tmp_path: Path,
                                                                         monkeypatch, caplog) -> None:
    from tests.test_export_formats import _dss_cells

    caplog.set_level(logging.DEBUG)
    # The anonymous route: stochastics archive fetch and HttpObjectSource on the default root.
    store_root, store = _sampled_store(tmp_path / "anonymous")
    before = len(server.anonymous_requests())
    anonymous, = _run(_archive_export(), store_root, tmp_path / "anonymous" / "work")
    assert anonymous.status == "computed" and len(server.anonymous_requests()) > before
    assert "aorc_source" not in anonymous.summary

    # The signed route of the same request on the same store finds the anonymous route's checkpoint.
    for name, value in _profile(server).items():
        monkeypatch.setenv(name, value)
    again, = _run(_archive_export(aorc_source="signed-mirror"), store_root, tmp_path / "anonymous" / "work-mirror")
    assert again.status == "skipped" and again.run_key == anonymous.run_key

    # The signed route on a fresh store computes the same products from the mirror alone.
    mirror_root, mirror_store = _sampled_store(tmp_path / "mirror")
    anonymous_before, signed_before = len(server.anonymous_requests()), len(server.signed_requests())
    mirror, = _run(_archive_export(aorc_source="signed-mirror"), mirror_root, tmp_path / "mirror" / "work")
    assert mirror.status == "computed" and mirror.run_key == anonymous.run_key
    signed = server.signed_requests()[signed_before:]
    assert signed and all(r.accepted and r.authorization.startswith(f"AWS4-HMAC-SHA256 Credential={KEY_ID}/")
                          and r.security_token == TOKEN for r in signed)
    assert len(server.anonymous_requests()) == anonymous_before
    assert mirror.summary["aorc_source"] == {"route": "signed-mirror",
                                             "mirror": f"s3://{BUCKET} at {server.url} (us-east-1)"}
    assert mirror.summary["temperature_chunks"]["objects_fetched"] > 0

    folder = "events/shg-event-2"
    expected = _files(store / SHG_OUTPUT / folder)
    produced = _files(mirror_store / SHG_OUTPUT / folder)
    assert sorted(produced) == sorted(expected)
    for name, data in produced.items():
        if name.endswith(".dss"):  # DSS files carry their write times; their records are compared
            cells, reference = _dss_cells(mirror_store / SHG_OUTPUT / folder / name), \
                _dss_cells(store / SHG_OUTPUT / folder / name)
            assert sorted(cells) == sorted(reference)
            assert all((cells[path].view("uint32") == reference[path].view("uint32")).all() for path in cells)
        elif name != ".files.json":
            assert data == expected[name], name
    marker = next((mirror_store / SHG_OUTPUT / "events").glob("shg-event-2*.checkpoint.json")).read_text()
    _no_secret(caplog.text, json.dumps(mirror.summary), marker)
    assert "aorc_source" not in json.loads(marker)["identity"]["attributes"]


class _DelegatingRecorder:
    """Runs ``fetch`` with the real command and records ``stats``, ``rank`` and ``catalog`` over the fixture."""

    def __init__(self, real) -> None:
        self.real = real
        self.commands: list[list[str]] = []

    def __call__(self, argv, out) -> int:
        self.commands.append(list(argv))
        option = dict(zip(argv[1::2], argv[2::2], strict=False))
        if argv[0] in ("fetch", "geometry"):
            return self.real(argv, out)
        if argv[0] in ("stats", "rank"):
            Path(option["--out"]).write_text("table\n")
        elif argv[0] == "catalog":
            shutil.copyfile(SHG_FIXTURE / "shg-storms.pyhcatlg", option["--out"])
        return 0


def _build_document(**attributes: Any) -> dict[str, Any]:
    from tests.test_catalog_outputs import _build_document as build

    document = build(forced_dates=None, **attributes)
    del document["outputs"][0]["paths"]["forced_storms"]
    return document


def test_build_catalog_reads_the_signed_mirror_with_the_anonymous_run_key(server, anonymous_root, tmp_path: Path,
                                                                          monkeypatch, caplog) -> None:
    import stochastics.cli.archive as archive

    caplog.set_level(logging.DEBUG)
    recorder = _DelegatingRecorder(archive.run_command)
    monkeypatch.setattr(archive, "run_command", recorder)
    anonymous_root_dir = tmp_path / "anonymous" / "stores"
    anonymous_store = seed_shg_store(anonymous_root_dir)
    anonymous, = _run(_build_document(), anonymous_root_dir, tmp_path / "anonymous" / "work")
    assert [c[0] for c in recorder.commands] == ["fetch", "stats", "rank", "catalog"]

    for name, value in _profile(server).items():
        monkeypatch.setenv(name, value)
    recorder.commands.clear()
    mirror_root_dir = tmp_path / "mirror" / "stores"
    mirror_store = seed_shg_store(mirror_root_dir)
    signed_before = len(server.signed_requests())
    mirror, = _run(_build_document(aorc_source="signed-mirror"), mirror_root_dir, tmp_path / "mirror" / "work")
    assert [c[0] for c in recorder.commands] == ["stats", "rank", "catalog"]  # the fetch is the plugin's own
    assert mirror.run_key == anonymous.run_key
    assert all(r.accepted for r in server.signed_requests()[signed_before:])
    assert mirror.summary["precipitation_chunks"]["objects_fetched"] > 0
    assert mirror.summary["temperature_chunks"] == anonymous.summary["temperature_chunks"]
    cache = "catalog/aorc-cache"
    assert _files(mirror_store / SHG_OUTPUT / cache) == _files(anonymous_store / SHG_OUTPUT / cache)
    _no_secret(caplog.text, json.dumps(mirror.summary))


def test_the_job_role_signs_with_boto3_credentials_consulted_per_request(server, monkeypatch) -> None:
    """Without the profile's keys the mirror is signed with boto3's current credentials (a job role)."""
    import boto3

    from stochastics_plugin.actions._aorc_source import signed_mirror

    calls = []

    class _Found:
        def get_frozen_credentials(self):
            calls.append(1)
            return SimpleNamespace(access_key=KEY_ID, secret_key=SECRET, token=TOKEN)

    monkeypatch.setattr(boto3.session.Session, "get_credentials", lambda self: _Found())
    environment = {name: value for name, value in _profile(server).items() if "KEY" not in name and "TOKEN" not in name}
    source = signed_mirror(environment, retries=0)
    before = len(server.signed_requests())
    data = source.get(1980, ".zmetadata").data
    assert data == fixture_store_objects(SHG_FIXTURE / "aorc-cache")[".zmetadata"]
    assert calls and server.signed_requests()[before].accepted
    _no_secret(repr(source), source.source_identity)

    monkeypatch.setattr(boto3.session.Session, "get_credentials", lambda self: None)
    with pytest.raises(ConfigurationError, match="found no credentials"):
        signed_mirror(environment)


def test_a_wrong_secret_is_a_configuration_error_that_names_no_secret(server) -> None:
    from stochastics_plugin.actions._aorc_source import signed_mirror

    environment = {**_profile(server), "AORC_AWS_SECRET_ACCESS_KEY": "a-wrong-secret-value"}
    with pytest.raises(OSError) as caught:
        signed_mirror(environment, retries=0).get(1980, ".zmetadata")
    assert classify(caught.value).code == ExitCode.CONFIGURATION
    assert "a-wrong-secret-value" not in str(caught.value) and SECRET not in str(caught.value)


@pytest.mark.parametrize(("change", "match"), [
    ({"AORC_AWS_S3_BUCKET": None}, "AORC_AWS_S3_BUCKET"),
    ({"AORC_AWS_SECRET_ACCESS_KEY": None}, "AORC_AWS_SECRET_ACCESS_KEY"),
    ({"AORC_S3_ALLOW_HTTP": None}, "http"),
    ({"AORC_S3_ALLOW_HTTP": "perhaps"}, "AORC_S3_ALLOW_HTTP"),
])
def test_an_incomplete_profile_is_a_configuration_error(server, change: dict, match: str) -> None:
    from stochastics_plugin.actions._aorc_source import signed_mirror

    environment = {**_profile(server), **change}
    environment = {name: value for name, value in environment.items() if value is not None}
    with pytest.raises(ConfigurationError, match=match) as caught:
        signed_mirror(environment)
    _no_secret(str(caught.value))


def test_the_signed_mirror_takes_no_anonymous_root_and_no_credential_attribute(tmp_path: Path) -> None:
    store_root = tmp_path / "stores"
    seed_shg_store(store_root)
    document = _archive_export(aorc_source="signed-mirror", archive_base_url="https://example.org/aorc")
    with pytest.raises(ConfigurationError, match="archive_base_url"):
        _run(document, store_root, tmp_path / "work")
    document = _archive_export(aorc_source="signed-mirror", aorc_secret_access_key="never-an-attribute")
    with pytest.raises(ConfigurationError, match="aorc_secret_access_key"):
        _run(document, store_root, tmp_path / "work")


def test_the_source_is_left_out_of_the_run_identity() -> None:
    attributes = {"aorc_source": "signed-mirror", "export_formats": ["netcdf"], "archive_base_url": "https://x"}
    assert identity_attributes(attributes) == {"export_formats": ["netcdf"]}
