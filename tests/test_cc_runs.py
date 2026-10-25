"""The job numbering of a cloud-compute run (``stochastics_plugin.cc_runs``)."""

from __future__ import annotations

import pytest

from stochastics_plugin.cc_runs import FAILED_STATUSES, cc_event_numbers, event_key
from stochastics_plugin.errors import ConfigurationError


def test_event_key_templates_name_the_event() -> None:
    assert event_key("simulations/recipes/run/events/{event_number}", 7) == "simulations/recipes/run/events/7"
    with pytest.raises(ConfigurationError):
        event_key("simulations/recipes/run", 7)


def test_the_run_numbers_its_jobs_from_the_first_event_number() -> None:
    # Arrange / Act
    numbers = cc_event_numbers(3, 2, 4)

    # Assert
    assert numbers == list(range(3, 11))
    assert {"FAILED", "CANCELLED"} <= set(FAILED_STATUSES)
