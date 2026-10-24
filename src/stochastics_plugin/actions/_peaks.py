"""hms-runner's peak tables as routed responses (contract ``stochastics.responses`` 1.0).

hms-runner (``ComputeSimulationAllPlacementsAction``) writes one CSV per exported duration ``D`` (a number of model
time steps): a header ``eventNumber,<DSS pathname>,...`` and one row per computed event,
``<event number>,<value>,...`` with a trailing comma, the value of each pathname being the largest ``D``-step
moving mean of the event's simulated series (Java ``Double.toString``). An event that failed to compute has no
row. ``read_peak_table`` reads such a file; ``responses_from_peak_tables`` lays the tables of one run (or of one CC
event) over the recipe they were routed from, as ``stochastics.responses.model.RoutedResponses``:

- the target of a pathname ``/A/B/C/D/E/F/`` exported at duration ``D`` is ``B/C@D`` (element ``B``, output type
  ``C@D``), so the durations of one location are distinct targets;
- a recipe row is matched to a peak row by its event number (``storms.csv`` ``event_number``: the row's
  ``event_index`` plus the ``event_number_offset`` of a whole-run recipe, or the CC event number of a one-row
  ``cc-per-event`` recipe);
- a row the recipe does not route is not routed (status 1, NaN); a routed row without a peak row, or with a
  non-finite value, failed (status 2, NaN), which the post-processor reads as a missing event.

Only the bookkeeping lives here; the responses are joined, checked and assembled by ``stochastics``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from stochastics_plugin.errors import InputError

__all__ = ["PeakTable", "peak_target_id", "read_peak_table", "responses_from_peak_tables"]

HEADER_FIRST = "eventNumber"
"""The first header field of an hms-runner peak table."""


@dataclass(frozen=True)
class PeakTable:
    """One hms-runner peak table: the pathnames of its columns and the values of each event number.

    Parameters
    ----------
    pathnames : tuple of str
        The DSS pathnames of the value columns, in header order.
    rows : dict
        Event number to the float64 values of its row.
    """

    pathnames: tuple[str, ...]
    rows: dict[int, np.ndarray]


def peak_target_id(pathname: str, duration: str) -> str:
    """Return the response target of a DSS pathname exported at a duration: ``B/C@D``.

    Parameters
    ----------
    pathname : str
        A DSS pathname ``/A/B/C/D/E/F/``.
    duration : str
        The exported duration, in model time steps (the peak table's path key).

    Returns
    -------
    str
        ``<B part>/<C part>@<duration>``.

    Raises
    ------
    ValueError
        If the pathname is not six slash-delimited parts, or its B or C part is empty.
    """
    parts = pathname.split("/")
    if len(parts) != 8 or parts[0] or parts[-1] or not parts[2] or not parts[3]:
        raise ValueError(f"{pathname!r} is not a DSS pathname /A/B/C/D/E/F/ with B and C parts.")
    return f"{parts[2]}/{parts[3]}@{duration}"


def read_peak_table(path: Path, data_source: str = "peaks") -> PeakTable:
    """Read one hms-runner peak table.

    Parameters
    ----------
    path : pathlib.Path
        The CSV file.
    data_source : str, default 'peaks'
        The data source named in an input error.

    Returns
    -------
    PeakTable
        The pathnames and the rows by event number.

    Raises
    ------
    InputError
        If the file is unreadable, its header does not start with ``eventNumber``, a row has another number of
        fields, an event number is not an integer or repeats, or a value is not a number (exit 3).
    """
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        raise InputError(f"The peak table {path.name} is unreadable: {error}", data_source=data_source) from error
    lines = [line for line in text.replace("\r\n", "\n").split("\n") if line.strip()]
    if not lines:
        raise InputError(f"The peak table {path.name} is empty.", data_source=data_source)
    header = lines[0].rstrip(",").split(",")
    if header[0].strip() != HEADER_FIRST or len(header) < 2:
        raise InputError(f"The peak table {path.name} does not start with the header 'eventNumber,<pathname>,...'.",
                         data_source=data_source)
    pathnames = tuple(name.strip() for name in header[1:])
    rows: dict[int, np.ndarray] = {}
    for number, line in enumerate(lines[1:], start=2):
        fields = line.rstrip(",").split(",")
        if len(fields) != len(header):
            raise InputError(f"Line {number} of {path.name} has {len(fields)} fields; the header has {len(header)}.",
                             data_source=data_source)
        try:
            event = int(fields[0])
            values = np.array([float(value) for value in fields[1:]], dtype=np.float64)
        except ValueError as error:
            raise InputError(f"Line {number} of {path.name} is not an event number and numbers: {error}",
                             data_source=data_source) from error
        if event in rows:
            raise InputError(f"Event {event} appears twice in {path.name}.", data_source=data_source)
        rows[event] = values
    return PeakTable(pathnames, rows)


def responses_from_peak_tables(recipe: Any, tables: Mapping[str, PeakTable], event_numbers: np.ndarray, *,
                               units: str, model_identity: str, generator_version: str) -> Any:
    """Lay hms-runner peak tables over the recipe they were routed from.

    Parameters
    ----------
    recipe : stochastics.recipe.Recipe
        The recipe (a whole run, or one CC event).
    tables : mapping
        Exported duration (the path key) to its peak table.
    event_numbers : numpy.ndarray
        The event number of each recipe row, in row order.
    units : str
        The units of every target (recorded in the responses metadata).
    model_identity : str
        The model build's identity (recorded in the metadata).
    generator_version : str
        This plugin's version.

    Returns
    -------
    stochastics.responses.model.RoutedResponses
        One row per (recipe row, target), keyed to the recipe's fingerprint.

    Raises
    ------
    InputError
        If a pathname is not a DSS pathname, or two columns give one target (exit 3).
    """
    from stochastics.recipe.schema import EventStatus
    from stochastics.responses.model import ResponseMetadata, ResponseStatus, ResponseTable, RoutedResponses

    targets: list[tuple[str, str, int]] = []
    for duration, table in tables.items():
        for column, pathname in enumerate(table.pathnames):
            try:
                targets.append((peak_target_id(pathname, duration), duration, column))
            except ValueError as error:
                raise InputError(f"The peak table of duration {duration}: {error}", data_source="peaks") from error
    names = [name for name, _, _ in targets]
    if len(set(names)) != len(names):
        raise InputError("Two peak columns give the same target (a pathname repeated within one duration).",
                         data_source="peaks")
    events = recipe.events()
    n, k = events.rows, len(targets)
    routed = np.asarray(events["status"]) == EventStatus.ROUTE
    values = np.full((n, k), math.nan)
    status = np.where(routed[:, None], ResponseStatus.FAILED, ResponseStatus.NOT_ROUTED).astype(np.int8)
    status = np.repeat(status, k, axis=1)
    for j, (_, duration, column) in enumerate(targets):
        rows = tables[duration].rows
        for i in np.flatnonzero(routed).tolist():
            row = rows.get(int(event_numbers[i]))
            if row is not None and math.isfinite(float(row[column])):
                values[i, j] = float(row[column])
                status[i, j] = ResponseStatus.ROUTED
    table = ResponseTable({
        "event_index": np.repeat(np.asarray(events["event_index"], dtype=np.int64), k),
        "realization_id": np.repeat(np.asarray(events["realization_id"]), k),
        "target_id": np.array(names * n, dtype=object),
        "value": values.ravel(),
        "status": status.ravel(),
    })
    metadata = ResponseMetadata(
        recipe_fingerprint=recipe.fingerprint, model="hec-hms", model_identity=model_identity,
        targets={name: {"units": units, "harvest": f"max-{duration}-step-mean"} for name, duration, _ in targets},
        generator="stochastics-plugin", generator_version=generator_version)
    return RoutedResponses(metadata, table)
