"""Action schemas and payload validation: coercion of string attributes, JSON-pointer errors, defaults."""

from __future__ import annotations

import json
import re

import pytest
from jsonschema import Draft202012Validator

from stochastics_plugin.cli import load_payload_file, validate_payload
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.registry import ACTIONS
from stochastics_plugin.validation import action_document, coerce_attributes, load_schema, validate_document
from tests.conftest import PAYLOADS

NAME = re.compile(r"^[a-z]+(_[a-z]+)*$")
ABBREVIATIONS = {"num", "cnt", "dur", "hrs", "yrs", "tba", "ws", "dom", "cfg", "seq", "idx", "pct", "qty", "max",
                 "min", "src", "dst", "dir", "tmp", "crs"}


def test_actions_are_registered_in_pipeline_order() -> None:
    assert list(ACTIONS) == ["build-domain", "build-catalog", "prepare", "sample-events", "export-event",
                             "resample-catalog", "assemble-frequency", "run-study"]


@pytest.mark.parametrize("action", list(ACTIONS))
def test_schema_is_valid_draft_2020_12(action: str) -> None:
    schema = load_schema(action)
    Draft202012Validator.check_schema(schema)
    assert schema["title"] == action
    assert schema["properties"]["attributes"]["additionalProperties"] is False


@pytest.mark.parametrize("action", list(ACTIONS))
def test_attribute_and_data_source_names_are_spelled_out(action: str) -> None:
    schema = load_schema(action)
    names = list(schema["properties"]["attributes"]["properties"])
    for section in ("inputs", "outputs"):
        for source, block in schema["properties"][section]["properties"].items():
            names.append(source)
            names.extend(block["properties"])
    for name in names:
        assert NAME.match(name), name
        assert not set(name.split("_")) & ABBREVIATIONS, name
    for name, prop in schema["properties"]["attributes"]["properties"].items():
        assert prop.get("description"), f"{action}.{name} has no description"


@pytest.mark.parametrize("path", sorted(PAYLOADS.glob("*.payload.json")), ids=lambda p: p.name)
def test_every_sample_payload_is_valid(path) -> None:
    assert validate_payload(load_payload_file(path))


def test_string_attributes_are_parsed_into_their_declared_types() -> None:
    schema = load_schema("sample-events")
    coerced = coerce_attributes({"events_per_stratum": " 5 ", "basin_hit_probability": "0.5", "master_seed": "7",
                                 "restrict_domain_to_observed_cells": "FALSE",
                                 "transposition_design": '{"type": "UniformTranspositionDesign"}',
                                 "unit_system": "Metric", "unknown": "1"}, schema)
    assert coerced == {"events_per_stratum": 5, "basin_hit_probability": 0.5, "master_seed": 7,
                       "restrict_domain_to_observed_cells": False,
                       "transposition_design": {"type": "UniformTranspositionDesign"}, "unit_system": "Metric",
                       "unknown": "1"}
    formats = coerce_attributes({"export_formats": '["event-manifest"]'}, load_schema("export-event"))
    assert formats == {"export_formats": ["event-manifest"]}


@pytest.mark.parametrize("text", ["1_000", "\u0661\u0662", "0x10", "1e", ".", "+", "nan", "inf", "-Infinity", "1 000"])
def test_a_number_attribute_is_parsed_only_from_an_ascii_decimal_number(text: str) -> None:
    """Python's float() also reads digit-group underscores and non-ASCII digits; a manifest number is neither."""
    schema = load_schema("sample-events")
    assert coerce_attributes({"basin_hit_probability": text}, schema) == {"basin_hit_probability": text}


@pytest.mark.parametrize("text,value", [("0.5", 0.5), (" 5e-1 ", 0.5), ("+.5", 0.5), ("5.", 5.0), ("-1E3", -1000.0),
                                        ("7", 7)])
def test_a_number_attribute_reads_every_decimal_and_exponent_form(text: str, value: float) -> None:
    schema = load_schema("sample-events")
    parsed = coerce_attributes({"basin_hit_probability": text}, schema)["basin_hit_probability"]
    assert parsed == value and type(parsed) is type(value)


def _document(attributes: dict) -> dict:
    return action_document(attributes, {"catalog": {"default": "c"}}, {"catalog_realizations": {"default": "o"}})


def test_defaults_are_applied_after_validation() -> None:
    validated = validate_document("resample-catalog", _document({"realization_count": 3, "master_seed": 1}))
    assert validated["attributes"] == {"realization_count": 3, "master_seed": 1, "resampling_method":
                                       "year-block-bootstrap", "basin_hit_probability": 1,
                                       "seed_source": "master-seed", "memory_per_worker_megabytes": 3072}


def test_errors_carry_json_pointers_and_list_every_violation() -> None:
    with pytest.raises(ConfigurationError) as caught:
        validate_document("resample-catalog", _document({"realization_count": 0, "spurious": "x"}))
    message = str(caught.value)
    assert "/attributes: 'master_seed' is a required property" in message
    assert "/attributes/realization_count: 0 is less than the minimum of 1" in message
    assert "Additional properties are not allowed ('spurious' was unexpected)" in message
    assert caught.value.exit_code == 2


def test_an_unparsable_string_is_reported_as_a_type_error() -> None:
    schema = load_schema("resample-catalog")
    attributes = coerce_attributes({"realization_count": "four", "master_seed": "1"}, schema)
    with pytest.raises(ConfigurationError, match=r"/attributes/realization_count: 'four' is not of type 'integer'"):
        validate_document("resample-catalog", _document(attributes))


def test_conditional_requirements() -> None:
    with pytest.raises(ConfigurationError, match="'seeds-json' is not one of"):
        validate_document("resample-catalog", _document({"realization_count": 1, "seed_source": "seeds-json"}))
    with pytest.raises(ConfigurationError, match="'storm_count' is a required property"):
        validate_document("build-catalog", action_document(
            {"record_years": 1, "first_window_start": "2022-01-01T00", "last_window_start": "2022-01-02T00"},
            {}, {"catalog": {"default": "c.catalog"}}))
    validate_document("build-catalog", action_document({"record_years": 1, "catalog_source": "stormhub-tree"},
                                                       {}, {"catalog": {"default": "c.catalog"}}))


def test_data_sources_and_path_keys_are_validated() -> None:
    with pytest.raises(ConfigurationError, match=r"/inputs: 'catalog' is a required property"):
        validate_document("resample-catalog", action_document({"realization_count": 1, "master_seed": 1}, {},
                                                              {"catalog_realizations": {"default": "o"}}))
    with pytest.raises(ConfigurationError, match=r"/outputs/domain: 'geometry' is a required property"):
        validate_document("build-domain", action_document({}, {"watershed": {"default": "w"},
                                                               "transposition_domain": {"default": "d"}},
                                                          {"domain": {"sampling_map": "s"}}))


def test_schema_command_prints_the_schema(capsys) -> None:
    from stochastics_plugin.cli import main

    assert main(["schema", "prepare"]) == 0
    assert json.loads(capsys.readouterr().out)["title"] == "prepare"


@pytest.mark.parametrize("kind, source, misspelled",
                         [("outputs", "recipe", "recipes"), ("inputs", "catalog", "catalogs")])
def test_an_undeclared_action_data_source_is_refused(kind: str, source: str, misspelled: str, tmp_path) -> None:
    # A data source the action declares itself and does not take is a misspelling, refused with exit 2; the
    # payload's own data sources may serve other actions and are not checked.
    document = json.loads((PAYLOADS / "sample-events.payload.json").read_text(encoding="utf-8"))
    entry = dict(next(item for item in document[kind] if item["name"] == source), name=misspelled)
    document["actions"][0].setdefault(kind, []).append(entry)
    path = tmp_path / "payload.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(ConfigurationError, match=f"declares {kind} {misspelled}") as caught:
        validate_payload(load_payload_file(path))
    assert caught.value.exit_code == 2 and caught.value.data_source == misspelled


def test_the_anchor_day_is_one_every_month_holds() -> None:
    # stochastics.recipe.GridDeclaration takes an anchor day of 1 to 28; 29 to 31 could never match a grid.
    from stochastics.recipe import GridDeclaration

    declared = load_schema("sample-events")["properties"]["attributes"]["properties"]["anchor_day_of_month"]
    validator = Draft202012Validator(declared)
    assert validator.is_valid(28) and not validator.is_valid(29)
    with pytest.raises(ValueError, match="anchor_day_of_month"):
        GridDeclaration(1.0, 6, 1.0, anchor_day_of_month=29)
