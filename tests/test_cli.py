"""The command: process exit codes, the terminal error record, dispatch, and the structured log lines."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from stochastics_plugin import cli
from stochastics_plugin.logging_setup import ContextFilter
from stochastics_plugin.registry import action_name
from tests.conftest import PAYLOADS, payload_document, seed_store, write_payload


@pytest.fixture(autouse=True)
def _quiet_logging(monkeypatch):
    """Keep the root logger of the test process untouched (the subprocess tests check the real setup)."""
    monkeypatch.setattr(cli, "configure", lambda: None)
    monkeypatch.setattr(cli, "_install_signal_handlers", lambda: None)


def _run_local(payload: Path, store_root: Path, work: Path) -> int:
    return cli.main(["run-local", "--payload", str(payload), "--store-root", str(store_root),
                     "--work-directory", str(work)])


def test_version_and_help_exit_zero(capsys) -> None:
    assert cli.main(["--version"]) == 0
    assert "stochastics-plugin" in capsys.readouterr().out
    assert cli.main(["--no-such-option"]) == 2


def test_validate_command(capsys) -> None:
    assert cli.main(["validate", str(PAYLOADS / "prepare.payload.json")]) == 0
    assert "valid (prepare)" in capsys.readouterr().out


def test_invalid_attribute_exits_2_before_any_work(tmp_path: Path) -> None:
    document = payload_document("resample-catalog")
    document["actions"][0]["attributes"]["realization_count"] = "zero"
    assert _run_local(write_payload(document, tmp_path), tmp_path / "empty", tmp_path / "work") == 2
    assert not (tmp_path / "work").exists()


def test_unknown_action_exits_2(tmp_path: Path) -> None:
    document = payload_document("resample-catalog")
    document["actions"][0]["type"] = document["actions"][0]["name"] = "compute-everything"
    assert _run_local(write_payload(document, tmp_path), tmp_path / "empty", tmp_path / "work") == 2


def test_missing_input_exits_3(tmp_path: Path) -> None:
    payload = PAYLOADS / "resample-catalog.payload.json"
    assert _run_local(payload, tmp_path / "empty-store", tmp_path / "work") == 3


def test_a_configuration_refusal_ends_with_one_terminal_record(tmp_path: Path, store_root: Path, caplog) -> None:
    document = payload_document("build-domain-slam")
    del document["actions"][0]["attributes"]["domain_bootstrap_seed"]  # corrected SLAM needs its seed
    with caplog.at_level(logging.INFO):
        assert _run_local(write_payload(document, tmp_path), store_root, tmp_path / "work") == 2
    terminal = [r.getMessage() for r in caplog.records if r.levelno == logging.ERROR]
    assert len(terminal) == 1 and "domain_bootstrap_seed" in terminal[0] and "exit_code=2" in terminal[0]


def test_the_planner_writes_the_recipe_and_its_slices(tmp_path: Path, store_root: Path) -> None:
    assert _run_local(PAYLOADS / "sample-events-plan.payload.json", store_root, tmp_path / "work") == 0


def test_unset_environment_template_is_a_configuration_error(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("STOCHASTICS_PLUGIN_TEST_UNSET", raising=False)
    document = payload_document("resample-catalog")
    document["actions"][0]["attributes"]["master_seed"] = "{ENV::STOCHASTICS_PLUGIN_TEST_UNSET}"
    assert _run_local(write_payload(document, tmp_path), tmp_path, tmp_path / "work") == 2


def test_dispatch_reads_the_action_type(tmp_path: Path) -> None:
    # cc-py-sdk 05aa719 overwrites Action.name with a data source name while substituting the templates of an
    # action that declares its own data sources; the action type still names the action.
    payload = cli.load_payload_file(PAYLOADS / "chain.payload.json")
    assert [action_name(a) for a in payload.actions] == ["prepare", "sample-events", "export-event",
                                                         "resample-catalog"]
    assert [a.type for a in payload.actions] == [action_name(a) for a in payload.actions]


def test_context_filter_appends_identity_fields() -> None:
    record = logging.LogRecord("x", logging.INFO, __file__, 1, "message", (), None)
    ContextFilter({"plugin": "stochastics-plugin", "event": "7", "payload": ""}).filter(record)
    assert record.context == " | event=7 plugin=stochastics-plugin"


def _process(arguments: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "stochastics_plugin", *arguments], cwd=cwd, capture_output=True,
                          text=True, env={**_environment(), "CC_EVENT_NUMBER": "7", "CC_LOGGING_LEVEL": "INFO"})


def _environment() -> dict[str, str]:
    import os

    return {k: v for k, v in os.environ.items() if not k.startswith("CC_")}


def test_process_exit_code_and_terminal_record_on_stderr(tmp_path: Path) -> None:
    completed = _process(["run-local", "--payload", str(PAYLOADS / "resample-catalog.payload.json"),
                          "--store-root", str(tmp_path / "empty"), "--work-directory", str(tmp_path / "w")], tmp_path)
    assert completed.returncode == 3
    errors = [line for line in completed.stderr.splitlines() if line.startswith("ERROR")]
    assert len(errors) == 1
    assert "terminal failure: class=input-error exit_code=3 retryable=False data_source=catalog" in errors[0]
    assert "event=7" in errors[0] and "plugin=stochastics-plugin" in errors[0]
    assert "action=resample-catalog" in errors[0]
    assert "ERROR" not in completed.stdout
    assert any(line.startswith("INFO | ") and "event=7" in line for line in completed.stdout.splitlines())


def test_process_runs_a_refused_payload_and_exits_2(tmp_path: Path) -> None:
    store_root = tmp_path / "stores"
    seed_store(store_root)
    document = payload_document("build-domain-slam")
    del document["actions"][0]["attributes"]["domain_bootstrap_seed"]  # corrected SLAM needs its seed
    completed = _process(["run-local", "--payload", str(write_payload(document, tmp_path)),
                          "--store-root", str(store_root), "--work-directory", str(tmp_path / "w")], tmp_path)
    assert completed.returncode == 2, completed.stderr
    assert "class=usage-or-configuration-error" in completed.stderr and "domain_bootstrap_seed" in completed.stderr


def test_load_payload_file_uses_the_sdk_substitution() -> None:
    payload = cli.load_payload_file(PAYLOADS / "prepare.payload.json")
    assert payload.stores[0].params["root"] == "/model-library/six-storm-fixture"
    assert payload.inputs[0].paths["default"] == "baseline/data/catalog/synthetic-six-storm.pyhcatlg"
    design = json.loads(payload.actions[0].attributes["transposition_design"])
    assert design["type"] == "UniformTranspositionDesign"
