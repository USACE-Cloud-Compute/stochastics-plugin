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


def test_every_action_numbers_the_run_from_one_by_default() -> None:
    # sample-events, assemble-frequency and export-event (its recipe row and its storms.csv number) share one
    # default first event number, so a payload that leaves it out stays consistent across the run's actions.
    from types import SimpleNamespace

    from stochastics_plugin.actions.export_event import _row_index, _Study
    from stochastics_plugin.runtime import run_event_numbers
    from stochastics_plugin.validation import apply_defaults, load_schema

    planned = apply_defaults({}, load_schema("sample-events"))
    assembled = apply_defaults({"realization_count": 1, "events_per_realization": 3},
                               load_schema("assemble-frequency"))
    assert planned["first_event_number"] == assembled["first_event_number"] == 1
    assert run_event_numbers(assembled) == cc_event_numbers(planned["first_event_number"], 1, 3) == [1, 2, 3]

    exported = apply_defaults({"event_index": 1}, load_schema("export-event"))
    study = _Study.__new__(_Study)
    study.context = SimpleNamespace(attributes=exported)
    study.first_job_number = None
    assert _row_index(exported) == 0
    assert _row_index(exported) + study.event_number_offset() == 1
    with pytest.raises(ConfigurationError, match="precedes first_event_number"):
        _row_index({"event_index": 0})


def test_assemble_frequency_fetches_exactly_the_jobs_of_a_default_numbered_plan(tmp_path) -> None:
    # The three CC event jobs of a plan numbered by sample-events' default write peaks 1, 2 and 3; every one of
    # them is fetched and no job 0 is looked for.
    import json
    from types import SimpleNamespace

    from stochastics_plugin.runtime import ActionSpec, run_action
    from stochastics_plugin.storage import DataSourceResolver, local_store_factory

    store = tmp_path / "stores" / "s"
    for job in (1, 2, 3):
        path = store / "runs" / f"job-{job}" / "peaks.csv"
        path.parent.mkdir(parents=True)
        path.write_text(f"eventNumber,/A/B/C/D/E/F/,\n{job},1.0,\n", encoding="utf-8")
    (store / "recipe").mkdir()
    (store / "recipe" / ".files.json").write_text(json.dumps(
        {"contract": "stochastics.plugin.directory-index", "version": "1.0", "files": []}), encoding="utf-8")
    fetched: list[str] = []

    def stand_in(context) -> None:
        fetched.extend(sorted(p.name for p in context.inputs["event_peaks"]["default"].iterdir()))
        (context.output("frequency_curves") / "x").write_text("x", encoding="utf-8")

    def source(name: str, path: str) -> SimpleNamespace:
        return SimpleNamespace(name=name, store_name="s", paths={"default": path})

    payload = SimpleNamespace(attributes={}, stores=[SimpleNamespace(name="s", store_type="S3", params={"root": ""})],
                              inputs=[source("recipe", "recipe"),
                                      source("event_peaks", "runs/job-{event_number}/peaks.csv")],
                              outputs=[source("frequency_curves", "out/curves")], actions=[])
    action = SimpleNamespace(type="assemble-frequency", name="assemble-frequency",
                             attributes={"realization_count": 1, "events_per_realization": 3},
                             stores=None, inputs=None, outputs=None)
    run_action(ActionSpec("assemble-frequency", "stand-in", stand_in), payload, action,
               DataSourceResolver(payload, action, local_store_factory(tmp_path / "stores")),
               work_root=tmp_path / "work", environment={"NUMBA_NUM_THREADS": "1"}, cgroup_root=tmp_path / "none")
    assert fetched == ["1", "2", "3"]
