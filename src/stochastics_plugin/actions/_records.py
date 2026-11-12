"""Records and hydrograph patterns read from inputs, as the chain, volume and secondary families take them.

- A record is a CSV table read by ``stochastics.records.read_csv_record``: the table spec (``step_hours``,
  ``units``, ``time_basis``, and optionally ``form``, ``time_column``, ``series_column``, ``value_column``,
  ``series``, ``missing``, ``delimiter``, ``record_id``, ``default_features``) passes through unchanged, so the
  plugin infers nothing about the values. ``chain_record`` turns a record into the
  ``stochastics.chains.ChainRecord`` a seasonal secondary resamples (``RecordSeries.chain_record`` with its
  ``features``, ``feature_weights`` and ``series``).
- A hydrograph patterns document (``stochastics-plugin.hydrograph-patterns`` 1.0, ``HYDROGRAPH_PATTERNS``) lists raw
  inflow hydrographs: direct regular flow series, or date windows over the document's base record. It is prepared
  on the routing grid by ``stochastics.hydrograph_preparation.prepare_hydrograph_patterns`` and bound to the
  primary source by ``HydrographPreparation.to_prepared`` with ``primary_source_units``.

Every computation is a Stochastics call; this module reads the documents and routes them.
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import reading_input, refusals

__all__ = ["HYDROGRAPH_PATTERNS", "RECORD_TABLE_KEYS", "chain_record", "hydrograph_entries", "prepare_document",
           "prepared_hydrographs", "read_record"]

HYDROGRAPH_PATTERNS = ("stochastics-plugin.hydrograph-patterns", "1.0")
"""The identifier and version of the hydrograph patterns document."""

RECORD_TABLE_KEYS = ("step_hours", "units", "time_basis", "form", "time_column", "series_column", "value_column",
                     "series", "missing", "delimiter", "record_id", "default_features")
"""The keys of a record table spec: the arguments of ``read_csv_record``."""

def read_record(path: Path, spec: dict[str, Any], data_source: str) -> Any:
    """Read a record table with ``read_csv_record``.

    Parameters
    ----------
    path : pathlib.Path
        The local copy of the CSV table.
    spec : dict
        The table spec: ``step_hours``, ``units`` and ``time_basis`` required, the other ``RECORD_TABLE_KEYS``
        optional (other keys are ignored here).
    data_source : str
        The input the table came from, named in errors.

    Returns
    -------
    stochastics.records.RecordSeries
        The record on its regular calendar.

    Raises
    ------
    ConfigurationError
        For a spec without its required keys, or a value of the wrong type (exit 2).
    InputError
        For a table ``read_csv_record`` refuses (exit 3).
    """
    from stochastics.records import read_csv_record

    missing = [key for key in ("step_hours", "units", "time_basis") if key not in spec]
    if missing:
        raise ConfigurationError(f"The record table of {data_source} needs {', '.join(missing)} (the step, the unit of "
                                 "every series and the calendar basis are never inferred).", data_source=data_source)
    options = {key: spec[key] for key in RECORD_TABLE_KEYS if key in spec}
    with refusals(f"the record table of {data_source}", parsing=True):
        for key in ("series", "missing", "default_features"):
            if key in options:
                options[key] = list(options[key])
        options["units"] = dict(options["units"])
        options["step_hours"] = float(options["step_hours"])
    with reading_input(data_source):
        return read_csv_record(path, **options)


def chain_record(record: Any, spec: dict[str, Any], data_source: str) -> Any:
    """Return the chain record of a record (``RecordSeries.chain_record``) with the spec's features.

    Parameters
    ----------
    record : stochastics.records.RecordSeries
        The record (``read_record``).
    spec : dict
        The spec: optional ``features`` (the kNN features; the record's defaults when absent), ``feature_weights``
        and ``chain_series`` (the series whose validity governs the chain).
    data_source : str
        The input the record came from, named in errors.

    Returns
    -------
    stochastics.chains.ChainRecord
        The chain record.

    Raises
    ------
    ConfigurationError
        When the engine refuses the features (exit 2).
    """
    options: dict[str, Any] = {}
    if "features" in spec:
        options["features"] = list(spec["features"])
    if "feature_weights" in spec:
        options["feature_weights"] = [float(w) for w in spec["feature_weights"]]
    if "chain_series" in spec:
        options["names"] = list(spec["chain_series"])
    with refusals(f"the chain record of {data_source}"):
        return record.chain_record(**options)


def _ticks(text: Any, label: str) -> int:
    """Return the .NET ticks of a naive ISO 8601 timestamp (``stochastics.identity.dotnet_ticks``)."""
    from stochastics.identity import dotnet_ticks

    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError as error:
        raise ValueError(f"{label} must be an ISO 8601 timestamp; got {text!r}.") from error
    if moment.tzinfo is not None:
        raise ValueError(f"{label} must be a naive timestamp (no UTC offset); got {text!r}.")
    return dotnet_ticks(moment)


def _series(document: Any, label: str) -> Any:
    """Return the ``FlowSeries`` of ``{"start", "step_hours", "values"}``."""
    from stochastics.hydrograph_preparation import FlowSeries

    if not isinstance(document, dict) or set(document) - {"start", "step_hours", "values"}:
        raise ValueError(f"{label} must be an object with start, step_hours and values.")
    values = document["values"]
    if not isinstance(values, list):
        raise ValueError(f"{label}.values must be a list of flows.")
    return FlowSeries.regular(_ticks(document["start"], f"{label}.start"), float(document["step_hours"]),
                              [float(v) for v in values])


def hydrograph_entries(document: Any) -> dict[str, Any]:
    """Return the ``HydrographEntry`` list of a parsed hydrograph patterns document (``HYDROGRAPH_PATTERNS``).

    The document is a JSON object ``{"contract", "version", "patterns": [...], "base_record"?}``. A pattern is
    ``{"name", "series": {"start", "step_hours", "values"}}`` (a direct series) or ``{"name", "window": [start,
    end]}`` (the base record's samples at or after the start and at or before the end), with optional ``weight``
    (default 1) and ``eligible_months`` (twelve flags, January first). Timestamps are naive ISO 8601, the start of
    the first sample; flows are in the grid's flow unit (cfs or cubic metres per second).

    Parameters
    ----------
    document : Any
        The parsed document.

    Returns
    -------
    dict
        ``entries`` (the ``HydrographEntry`` list in pattern order) and ``base`` (the base record or None).

    Raises
    ------
    ValueError
        For a document that is not this contract or that the engine's entries refuse.
    """
    from stochastics.hydrograph_preparation import HydrographEntry

    if not isinstance(document, dict) or (document.get("contract"), document.get("version")) != HYDROGRAPH_PATTERNS:
        raise ValueError(f"the document must be {HYDROGRAPH_PATTERNS[0]} {HYDROGRAPH_PATTERNS[1]}.")
    base = _series(document["base_record"], "base_record") if "base_record" in document else None
    patterns = document.get("patterns")
    if not isinstance(patterns, list) or not patterns:
        raise ValueError("patterns must be a non-empty list.")
    entries = []
    for number, pattern in enumerate(patterns):
        label = f"patterns[{number}]"
        if not isinstance(pattern, dict) or "name" not in pattern:
            raise ValueError(f"{label} must be an object with a name.")
        options: dict[str, Any] = {"weight": float(pattern.get("weight", 1.0))}
        if "eligible_months" in pattern:
            options["eligible_months"] = [bool(m) for m in pattern["eligible_months"]]
        if "series" in pattern:
            options["series"] = _series(pattern["series"], f"{label}.series")
        if "window" in pattern:
            window = pattern["window"]
            if not isinstance(window, list) or len(window) != 2:
                raise ValueError(f"{label}.window must be [start, end].")
            options["window"] = (_ticks(window[0], f"{label}.window start"), _ticks(window[1], f"{label}.window end"))
        entries.append(HydrographEntry(str(pattern["name"]), **options))
    return {"entries": entries, "base": base}


def prepare_document(document: Any, data_source: str, grid: Any, source: str) -> Any:
    """Prepare a parsed hydrograph patterns document on a routing grid for one source.

    Parameters
    ----------
    document : Any
        The parsed document (``hydrograph_entries``).
    data_source : str
        The input it came from, named in errors.
    grid : stochastics.recipe.GridDeclaration
        The routing grid (zero antecedent offset).
    source : str
        The source's name in the model (``primary_source_units``).

    Returns
    -------
    stochastics.hydrograph_preparation.PreparedHydrographPatterns
        The prepared flows; ``summary`` and ``units`` are what the generators take.

    Raises
    ------
    InputError
        For a document the entries or the preparation refuse (exit 3).
    """
    from stochastics.hydrograph_preparation import prepare_hydrograph_patterns, primary_source_units

    with reading_input(data_source):
        read = hydrograph_entries(document)
        preparation = prepare_hydrograph_patterns(read["entries"], time_step_hours=grid.time_step_hours,
                                                  window_steps=grid.window_steps,
                                                  critical_duration_hours=grid.critical_duration_hours,
                                                  default_base=read["base"])
        return preparation.to_prepared(grid, primary_source_units(source))


def prepared_hydrographs(path: Path, data_source: str, grid: Any, primary_source: str) -> Any:
    """Read and prepare a hydrograph patterns document on a routing grid for one primary source.

    Parameters
    ----------
    path : pathlib.Path
        The local copy of the document.
    data_source : str
        The input it came from, named in errors.
    grid : stochastics.recipe.GridDeclaration
        The routing grid (zero antecedent offset).
    primary_source : str
        The primary source's name in the model (``primary_source_units``).

    Returns
    -------
    stochastics.hydrograph_preparation.PreparedHydrographPatterns
        The prepared flows (``prepare_document``).

    Raises
    ------
    InputError
        For an unreadable document, or one the preparation refuses (exit 3).
    """
    with reading_input(data_source):
        document = json.loads(path.read_text(encoding="utf-8"))
    return prepare_document(document, data_source, grid, primary_source)
