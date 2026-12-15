"""Cloud-compute runs: the event numbers of a fanned-out run and the job statuses its fan-in reads.

A cloud-compute run decides once and fans out (Stochastics contracts Section 30.10): ``sample-events`` is its planner
and writes the whole recipe with its slices, every event job reads its rows from one slice, and
``assemble-frequency`` joins every job's responses with the planner's recipe. The jobs are numbered
``first_event_number`` to ``first_event_number + jobs - 1``; this module holds the plugin side of that numbering:
every event number of the run (``cc_event_numbers``), the key of one event's object from a template naming
``{event_number}`` (``event_key``, never a store listing), and the job statuses that make a job's responses failed
(``FAILED_STATUSES``). Positions, realizations and weights are the recipe's, never computed here.
"""

from __future__ import annotations

from stochastics_plugin.errors import ConfigurationError

__all__ = ["FAILED_STATUSES", "cc_event_numbers", "event_key"]

FAILED_STATUSES = frozenset({"FAILED", "FAILURE", "ERROR", "CANCELLED", "TIMEOUT"})
"""Job statuses that make a job failed (case-insensitive): its responses, if any, are ignored and its rows are
missing events with their planned weights."""


def cc_event_numbers(first_event_number: int, realization_count: int, events_per_realization: int) -> list[int]:
    """Return every event number of the run, ``first_event_number`` to ``first_event_number + R x E - 1``.

    Parameters
    ----------
    first_event_number : int
        The number of the run's first event job.
    realization_count : int
        The run's realizations, ``R``.
    events_per_realization : int
        The event jobs of one realization, ``E`` (``R x E`` the slice index's ``jobs``).

    Returns
    -------
    list of int
        The event numbers in order.

    Raises
    ------
    ConfigurationError
        If ``R`` or ``E`` is not positive.
    """
    if realization_count < 1 or events_per_realization < 1:
        raise ConfigurationError("realization_count and events_per_realization must be positive.")
    return list(range(first_event_number, first_event_number + realization_count * events_per_realization))


def event_key(template: str, event_number: int) -> str:
    """Return the key of one event's object from a template naming ``{event_number}`` (a job's responses key).

    Parameters
    ----------
    template : str
        The key template, holding ``{event_number}``.
    event_number : int
        The event job's number.

    Returns
    -------
    str
        The template with the event number substituted.

    Raises
    ------
    ConfigurationError
        If the template does not name ``{event_number}``.
    """
    if "{event_number}" not in template:
        raise ConfigurationError(f"The key template {template!r} must name {{event_number}}.")
    return template.replace("{event_number}", str(int(event_number)))
