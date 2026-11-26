"""hms-runner's peak tables as routed responses (contract ``stochastics.responses`` 1.0).

hms-runner (``ComputeSimulationAllPlacementsAction``) writes one CSV per exported duration ``D`` (a number of model
time steps): a header ``eventNumber,<DSS pathname>,...`` and one row per computed event,
``<event number>,<value>,...`` with a trailing comma, the value of each pathname being the largest ``D``-step
moving mean of the event's simulated series (Java ``Double.toString``). An event that failed to compute has no
row. ``read_peak_table`` reads such a file; ``responses_from_peak_tables`` lays the tables of one run (merged, or
gathered over its event jobs) over the recipe they were routed from, as ``stochastics.responses.model.RoutedResponses``:

- the target of a pathname ``/A/B/C/D/E/F/`` exported at duration ``D`` is ``B/C@D`` (element ``B``, output type
  ``C@D``), so the durations of one location are distinct targets;
- a recipe row is matched to a peak row by its event number (``storms.csv`` ``event_number``: the row's
  ``event_index`` plus the ``event_number_offset``, the planned run's first job number);
- a row the recipe does not route is not routed (status 1, NaN); a routed row without a peak row, or with a
  non-finite value, failed (status 2, NaN), which the post-processor reads as a missing event;
- each column takes its own unit (``target_units``): the table carries none, and one table can mix them (on the
  Duwamish model one sub-basin's PRECIP-INC is in MM and the others in IN), so no unit is assumed for a table.

Only the bookkeeping lives here; the responses are joined, checked and assembled by ``stochastics``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from stochastics_plugin.errors import ConfigurationError, InputError

__all__ = ["PeakTable", "peak_target_id", "read_peak_table", "responses_from_peak_tables", "target_units"]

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


def _location(pathname: str) -> str:
    """Return the ``B/C`` part of a DSS pathname (its location and parameter), or the pathname when it has none."""
    parts = pathname.split("/")
    return f"{parts[2]}/{parts[3]}" if len(parts) == 8 else pathname


def target_units(pathnames: Any, peak_units: Any) -> dict[str, str]:
    """Return the unit of every peak column, from the payload's per-column ``peak_units``.

    hms-runner's peak table names each column by its DSS pathname and carries no units, and one table can mix units
    (on the Duwamish model one sub-basin's PRECIP-INC is in MM and the others in IN). So each column's unit is
    declared, never assumed for the table.

    Parameters
    ----------
    pathnames : iterable of str
        The DSS pathnames of the columns (of every table of the run).
    peak_units : mapping
        A column's full pathname, or its ``B/C`` part (location and parameter, which then covers every column of that
        location and parameter), to its unit: a nonempty string. Keys and units are stripped of surrounding spaces.

    Returns
    -------
    dict
        Pathname to unit, for every column.

    Raises
    ------
    ConfigurationError
        If ``peak_units`` is not a mapping (a single unit for the whole table is refused), a unit is not a nonempty
        string, a key names no column, a column has no unit, or a column's pathname and ``B/C`` entries disagree
        (exit 2).
    """
    if not isinstance(peak_units, Mapping):
        raise ConfigurationError("peak_units must map each peak column (its DSS pathname, or its B/C part) to its "
                                 "unit: the peak table carries no units and one table can mix them, so none is "
                                 f"assumed for a whole table; got {peak_units!r}.")
    for key, unit in peak_units.items():
        if not isinstance(unit, str) or not unit.strip():
            raise ConfigurationError(f"peak_units[{key!r}] must be a nonempty unit; got {unit!r}.")
    peak_units = {str(key).strip(): unit for key, unit in peak_units.items()}
    names = list(dict.fromkeys(pathnames))
    known = set(names) | {_location(name) for name in names}
    unknown = sorted(key for key in peak_units if key not in known)
    if unknown:
        raise ConfigurationError(f"peak_units names no peak column: {unknown}.")
    units: dict[str, str] = {}
    missing = []
    for name in names:
        exact, location = peak_units.get(name), peak_units.get(_location(name))
        if exact is not None and location is not None and exact.strip() != location.strip():
            raise ConfigurationError(f"peak_units gives {name} the unit {exact!r} and its location "
                                     f"{_location(name)} the unit {location!r}.")
        unit = exact if exact is not None else location
        if unit is None:
            missing.append(name)
        else:
            units[name] = unit.strip()
    if missing:
        raise ConfigurationError(f"peak_units has no unit for the peak columns {missing}: declare each column's unit "
                                 "(its pathname or its B/C part).")
    return units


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
                               units: Mapping[str, str], model_identity: str, generator_version: str) -> Any:
    """Lay hms-runner peak tables over the recipe they were routed from.

    Parameters
    ----------
    recipe : stochastics.recipe.Recipe
        The recipe (a whole run, or one CC event).
    tables : mapping
        Exported duration (the path key) to its peak table.
    event_numbers : numpy.ndarray
        The event number of each recipe row, in row order.
    units : mapping
        Each column's pathname to its unit (``target_units``), recorded per target in the responses metadata.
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
    ConfigurationError
        If a column has no unit in ``units`` (exit 2).
    """
    from stochastics.recipe.schema import EventStatus
    from stochastics.responses.model import ResponseMetadata, ResponseStatus, ResponseTable, RoutedResponses

    targets: list[tuple[str, str, int, str]] = []
    for duration, table in tables.items():
        for column, pathname in enumerate(table.pathnames):
            if not isinstance(units, Mapping) or not isinstance(units.get(pathname), str) or not units[pathname]:
                raise ConfigurationError(f"The peak column {pathname} has no unit (target_units gives each column's).")
            try:
                targets.append((peak_target_id(pathname, duration), duration, column, units[pathname]))
            except ValueError as error:
                raise InputError(f"The peak table of duration {duration}: {error}", data_source="peaks") from error
    names = [name for name, _, _, _ in targets]
    if len(set(names)) != len(names):
        raise InputError("Two peak columns give the same target (a pathname repeated within one duration).",
                         data_source="peaks")
    events = recipe.events()
    n, k = events.rows, len(targets)
    routed = np.asarray(events["status"]) == EventStatus.ROUTE
    values = np.full((n, k), math.nan)
    status = np.where(routed[:, None], ResponseStatus.FAILED, ResponseStatus.NOT_ROUTED).astype(np.int8)
    status = np.repeat(status, k, axis=1)
    for j, (_, duration, column, _) in enumerate(targets):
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
        targets={name: {"units": unit, "harvest": f"max-{duration}-step-mean"} for name, duration, _, unit in targets},
        generator="stochastics-plugin", generator_version=generator_version)
    return RoutedResponses(metadata, table)
