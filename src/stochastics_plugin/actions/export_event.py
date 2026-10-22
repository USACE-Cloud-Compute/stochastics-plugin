"""``export-event``: write the runner inputs of one event (or one realization) of a recipe.

Engine calls: ``stochastics.recipe.parquet.read_recipe``, ``stochastics.catalog.blob.load_blob``,
``stochastics.recipe.views.to_event_manifest`` and ``stochastics.archive.manifest.write_event_manifest`` for the
event-manifest view (contract ``pyhydrologics.forcing.event-manifest`` 1.0) of a realization, or its row for one
event (the row whose ``event_id`` is the event's ``draw_id``; repeated draws share one row).

The December HEC formats are written by Stochastics modules that are being built on other branches. Each is
imported lazily by ``engine_exporter``; an absent module, or one without the entry point ``export_event``, is the
documented stub of its HYDRO issue (exit code 2), checked for every requested format before anything is
computed. The entry point the plugin calls is::

    export_event(*, recipe, event_index, catalog, output_directory, options) -> None

with the in-memory ``stochastics.recipe.Recipe``, the recipe ``event_index``, the loaded
``stochastics.catalog.StormCatalog``, a ``pathlib.Path`` directory to fill, and the format's options mapping.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from typing import Any

from stochastics_plugin.actions._engine import load_catalog, storm_dates
from stochastics_plugin.errors import ConfigurationError, InputError, UnsupportedRequestError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["ENGINE_EXPORTERS", "ENTRY_POINT", "SPEC", "engine_exporter", "precheck", "run"]

ENTRY_POINT = "export_event"
"""The function every Stochastics export module provides for the plugin."""

ENGINE_EXPORTERS: dict[str, tuple[str, str]] = {
    "storms-csv": ("stochastics.exports.storms_csv", "HYDRO-2362"),
    "hms-grid": ("stochastics.exports.hms_grid", "HYDRO-2362"),
    "hms-met": ("stochastics.exports.hms_met", "HYDRO-2363"),
    "dss-precipitation": ("stochastics.exports.dss", "HYDRO-2361"),
    "netcdf": ("stochastics.exports.rainyday", "HYDRO-2364"),
}
"""Export format to (Stochastics module, HYDRO issue)."""


def engine_exporter(export_format: str) -> Callable[..., Any]:
    """Return the engine's export entry point of a format, or raise its stub.

    Raises
    ------
    UnsupportedRequestError
        When the module is absent or has no ``export_event``, naming the HYDRO issue.
    """
    module_name, issue = ENGINE_EXPORTERS[export_format]
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError as error:
        if error.name not in (module_name, "stochastics.exports"):
            raise
        raise UnsupportedRequestError(f"export-event format {export_format!r} is written by {module_name}, which "
                                      "this Stochastics build does not provide.", issue=issue,
                                      missing=module_name) from None
    entry = getattr(module, ENTRY_POINT, None)
    if not callable(entry):
        raise UnsupportedRequestError(f"export-event format {export_format!r}: {module_name} has no "
                                      f"{ENTRY_POINT}(*, recipe, event_index, catalog, output_directory, options).",
                                      issue=issue, missing=f"{module_name}.{ENTRY_POINT}")
    return entry


def _event_row(recipe: Any, event_index: int) -> tuple[int, Any]:
    """Return the realization and the draw identity of one recipe event."""
    import numpy as np

    events = recipe.events()
    indices = np.asarray(events.columns["event_index"])
    found = np.flatnonzero(indices == event_index)
    if found.size == 0:
        raise ConfigurationError(f"The recipe has no event_index {event_index} (it holds {indices.size} events).")
    position = int(found[0])
    return int(events.columns["realization_id"][position]), events.columns["draw_id"][position]


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse an absent engine export module and a per-event format without ``event_index``."""
    formats = list(attributes["export_formats"])
    for export_format in formats:
        if export_format in ENGINE_EXPORTERS:
            engine_exporter(export_format)
    per_event = [f for f in formats if f != "event-manifest"]
    if per_event and "event_index" not in attributes:
        raise ConfigurationError(f"Formats {per_event} export one event; set event_index.")


def run(context: ActionContext) -> None:
    """Write every requested format of the event or realization."""
    a = context.attributes
    precheck(a)
    formats = list(a["export_formats"])
    exporters = {f: engine_exporter(f) for f in formats if f in ENGINE_EXPORTERS}

    from stochastics.recipe.parquet import read_recipe

    with reading_input("recipe"):
        recipe = read_recipe(context.input("recipe"))
    catalog, _, _ = load_catalog(context.input("catalog"))
    recorded = recipe.manifest.inputs.get("catalog_fingerprint")
    if recorded is not None and recorded != catalog.content_fingerprint:
        raise InputError(f"The catalog (content fingerprint {catalog.content_fingerprint}) is not the catalog the "
                         f"recipe was decided on ({recorded}).", data_source="catalog")
    directory = context.output("event_products")
    stem = a["output_stem"]
    dates = storm_dates(catalog)
    written: list[str] = []

    if "event-manifest" in formats or "event-manifest-row" in formats:
        import pyarrow.compute as pc
        from stochastics.archive.manifest import write_event_manifest
        from stochastics.recipe.views import to_event_manifest

        if "event-manifest" in formats:
            with refusals("the event-manifest view"):
                table, metadata = to_event_manifest(recipe, storm_dates=dates, grid_columns=catalog.grid.columns,
                                                    realization=int(a["realization"]))
                paths = write_event_manifest(directory / f"{stem}-realization-{a['realization']}", table, metadata)
            written.extend(p.name for p in paths)
        if "event-manifest-row" in formats:
            realization, draw_id = _event_row(recipe, int(a["event_index"]))
            if draw_id is None:
                raise ConfigurationError(f"Event {a['event_index']} has no draw identity; its design has no "
                                         "event-manifest view.")
            with refusals("the event-manifest view"):
                table, metadata = to_event_manifest(recipe, storm_dates=dates, grid_columns=catalog.grid.columns,
                                                    realization=realization)
                row = table.filter(pc.equal(table["event_id"], draw_id))
                if row.num_rows != 1:
                    raise ConfigurationError(f"The event-manifest view holds {row.num_rows} rows for the draw of "
                                             f"event {a['event_index']}; expected one.")
                paths = write_event_manifest(directory / f"{stem}-event-{a['event_index']}", row, metadata)
            written.extend(p.name for p in paths)

    for export_format, entry in exporters.items():
        target = directory / export_format
        target.mkdir(parents=True, exist_ok=True)
        with refusals(f"the {export_format} export"):
            entry(recipe=recipe, event_index=int(a["event_index"]), catalog=catalog, output_directory=target,
                  options=dict(a["export_options"].get(export_format, {})))
        written.append(f"{export_format}/")
    context.summary.update({"formats": formats, "files": written,
                            "recipe_fingerprint": recipe.manifest.fingerprint})


SPEC = ActionSpec("export-event", "Write the runner inputs of one event of a recipe.", "HYDRO-4005", run, precheck)
