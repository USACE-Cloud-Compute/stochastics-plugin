"""Reading seeds.json as seed-generator-plugin writes it, and the cc-per-event stub."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stochastics_plugin.errors import InputError, UnsupportedRequestError
from stochastics_plugin.seeds import read_seed_set, require_cc_per_event_generator
from tests.conftest import FIXTURE


def test_array_form_is_indexed_by_event_number() -> None:
    first = read_seed_set(FIXTURE / "seeds.json", "stochastics-plugin", 1)
    second = read_seed_set(FIXTURE / "seeds.json", "stochastics-plugin", 2)
    assert first.event_seed == 8717895732742166973 and second.event_seed == 6050128673802997517
    assert first.realization_seed == second.realization_seed == 7896273520871236257
    assert first.block_seed == 4037200794235010051
    assert read_seed_set(FIXTURE / "seeds.json", "stochastics-plugin", 0, first_event_number=0) == first


def test_single_event_form(tmp_path: Path) -> None:
    path = tmp_path / "seeds.json"
    path.write_text(json.dumps({"seeds": {"stochastics-plugin": {"event_seed": -5, "realization_seed": 9}}}))
    seeds = read_seed_set(path, "stochastics-plugin", 99)
    assert seeds.as_dict() == {"event_seed": -5, "realization_seed": 9, "block_seed": None}


@pytest.mark.parametrize(("content", "message"), [
    ("not json", "cannot be read"),
    ("[]", "outside the seeds array"),
    ('{"other": 1}', "is not an event configuration"),
    ('{"seeds": {"hms-runner": {"event_seed": 1, "realization_seed": 2}}}', "holds no seeds for plugin"),
    ('{"seeds": {"stochastics-plugin": {"event_seed": "1", "realization_seed": 2}}}', "64-bit integer"),
    ('{"seeds": {"stochastics-plugin": {"event_seed": 18446744073709551615, "realization_seed": 2}}}',
     "64-bit integer"),
])
def test_malformed_seeds_are_input_errors(tmp_path: Path, content: str, message: str) -> None:
    path = tmp_path / "seeds.json"
    path.write_text(content)
    with pytest.raises(InputError, match=message) as caught:
        read_seed_set(path, "stochastics-plugin", 1)
    assert caught.value.exit_code == 3


def test_cc_per_event_is_a_documented_stub() -> None:
    with pytest.raises(UnsupportedRequestError, match="HYDRO-1334") as caught:
        require_cc_per_event_generator("sample-events")
    assert caught.value.exit_code == 2 and caught.value.issue == "HYDRO-1334"
