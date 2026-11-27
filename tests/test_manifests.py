"""The plugin and compute manifests: the cccli schema, and the payload each compute manifest becomes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from stochastics_plugin.cli import load_payload_file, validate_payload
from tests.conftest import ROOT

MANIFESTS = ROOT / "manifests"
COMPUTE = sorted(p for p in (MANIFESTS / "compute").glob("*.json") if not p.name.endswith(".compute.json"))
SCHEMA = json.loads((MANIFESTS / "schemas" / "compute-manifest-schema.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("path", COMPUTE, ids=lambda p: p.name)
def test_compute_manifest_matches_the_cccli_schema(path: Path) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    for dependency in document.pop("depends-on", []):
        assert (path.parent / dependency).is_file(), dependency
    errors = sorted(Draft202012Validator(SCHEMA).iter_errors(document), key=lambda e: list(e.absolute_path))
    assert not errors, [f"{list(e.absolute_path)}: {e.message}" for e in errors]
    assert document["plugin_definition"] == "stochastics-plugin-local"


def _as_payload(document: dict) -> dict:
    """The payload cccli writes for a compute manifest: attributes, stores, inputs, outputs and actions."""
    return {"attributes": document["inputs"]["payload_attributes"], "stores": document["stores"],
            "inputs": document["inputs"]["data_sources"], "outputs": document["outputs"],
            "actions": document["actions"]}


@pytest.mark.parametrize("path", COMPUTE, ids=lambda p: p.name)
def test_compute_manifest_payload_validates_against_the_action_schema(path: Path, tmp_path: Path,
                                                                      monkeypatch) -> None:
    monkeypatch.setenv("CC_EVENT_NUMBER", "1")
    document = json.loads(path.read_text(encoding="utf-8"))
    payload = tmp_path / "payload.json"
    payload.write_text(json.dumps(_as_payload(document)), encoding="utf-8")
    assert validate_payload(load_payload_file(payload)) == [document["actions"][0]["type"]]


@pytest.mark.parametrize("name", ["stochastics-plugin.json", "stochastics-plugin.local.json"])
def test_plugin_manifest_fields(name: str) -> None:
    manifest = json.loads((MANIFESTS / "plugin" / name).read_text(encoding="utf-8"))
    assert set(manifest) <= {"name", "image_and_tag", "description", "command", "compute_environment",
                             "environment", "credentials", "retry_attempts", "execution_timeout"}
    assert manifest["command"] == ["stochastics-plugin", "run"]  # explicit, not inherited (STD-WIRE-023)
    assert not manifest["image_and_tag"].endswith(":latest")  # STD-OPS-001
    assert manifest["execution_timeout"] > 0  # STD-PLG-013
    assert {"vcpu", "memory"} <= set(manifest["compute_environment"])
    for entry in manifest["environment"]:
        assert "SECRET" not in entry["name"] and "ACCESS_KEY" not in entry["name"]  # credentials block only


def test_local_loop_compute_file_references_existing_manifests() -> None:
    path = MANIFESTS / "compute" / "local-loop.compute.json"
    compute = json.loads(path.read_text(encoding="utf-8"))
    assert compute["provider"]["type"] == "docker"
    for plugin in compute["plugins"]:
        assert json.loads((path.parent / plugin).read_text(encoding="utf-8"))["name"] == "stochastics-plugin-local"
    names = compute["event"]["compute-manifests"]
    for name in names:
        document = json.loads((path.parent / name).read_text(encoding="utf-8"))
        assert set(document.get("depends-on", [])) <= set(names)  # cccli matches depends-on by listed file name
    local = json.loads((MANIFESTS / "plugin" / "stochastics-plugin.local.json").read_text(encoding="utf-8"))
    assert {c["value"] for c in local["credentials"]} <= set(compute["secrets-manager"]["secrets"])


AWS = sorted((MANIFESTS / "aws-batch").glob("*.json"))
LOCAL_ONLY = ("manifest_name", "plugin_definition", "retry_attempts", "job_timeout", "resource_requirements", "tags",
              "depends-on")


def test_every_action_has_a_local_and_an_aws_compute_manifest() -> None:
    from stochastics_plugin.registry import ACTIONS

    local = {json.loads(path.read_text(encoding="utf-8"))["actions"][0]["type"] for path in COMPUTE}
    assert set(ACTIONS) <= local, sorted(set(ACTIONS) - local)
    assert [path.stem for path in AWS] == sorted(ACTIONS)


@pytest.mark.parametrize("path", AWS, ids=lambda p: p.name)
def test_aws_compute_manifest_is_its_local_manifest_sized(path: Path, tmp_path: Path, monkeypatch) -> None:
    document = json.loads(path.read_text(encoding="utf-8"))
    errors = sorted(Draft202012Validator(SCHEMA).iter_errors(document), key=lambda e: list(e.absolute_path))
    assert not errors, [f"{list(e.absolute_path)}: {e.message}" for e in errors]
    plugin = json.loads((MANIFESTS / "plugin" / "stochastics-plugin.json").read_text(encoding="utf-8"))
    assert document["plugin_definition"] == plugin["name"]
    assert document["actions"][0]["type"] == path.stem == document["tags"]["action"]
    assert document["tags"]["verified"] == "false"  # no AWS run has been made (manifests/aws-batch/README.md)
    resources = {item["resource_type"]: int(item["value"]) for item in document["resource_requirements"]}
    assert set(resources) == {"VCPU", "MEMORY"} and all(value > 0 for value in resources.values())
    assert 0 < document["job_timeout"] <= plugin["execution_timeout"] * 2
    local = json.loads((MANIFESTS / "compute" / document["tags"]["local_manifest"]).read_text(encoding="utf-8"))
    assert {k: v for k, v in document.items() if k not in LOCAL_ONLY} == {
        k: v for k, v in local.items() if k not in LOCAL_ONLY}
    readme = (MANIFESTS / "aws-batch" / "README.md").read_text(encoding="utf-8")
    row = next(line for line in readme.splitlines() if line.startswith(f"| `{path.stem}` |"))
    assert row.split("|")[2:5] == [f" {resources['VCPU']} ", f" {resources['MEMORY']} ", f" {document['job_timeout']} "]
    monkeypatch.setenv("CC_EVENT_NUMBER", "1")
    payload = tmp_path / "payload.json"
    payload.write_text(json.dumps(_as_payload(document)), encoding="utf-8")
    assert validate_payload(load_payload_file(payload)) == [path.stem]


def test_the_plugin_manifest_names_every_action() -> None:
    from stochastics_plugin.registry import ACTIONS

    manifest = json.loads((MANIFESTS / "plugin" / "stochastics-plugin.json").read_text(encoding="utf-8"))
    named = manifest["description"].split(":", 1)[1].replace(" ", "").split(",")
    assert named == list(ACTIONS)
    version = manifest["image_and_tag"].rsplit(":", 1)[1]
    from stochastics_plugin import __version__

    assert version == __version__
