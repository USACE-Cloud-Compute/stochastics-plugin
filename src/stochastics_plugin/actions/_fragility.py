"""Per-year fragility capacities on a recipe laid over synthetic years (``fragility``).

A payload of ``sample-events`` may declare structures that can fail (dams, levees, breach sites) in the optional
``fragility`` attribute. After the family's generator has laid the recipe over its synthetic years, the block is
read into ``stochastics.recipe.fragility.FragilityStructure`` records and joined through
``stochastics.recipe.fragility.add_fragility``, which decides one capacity uniform per structure (or failure mode)
and synthetic year and repeats it on every event of the year:

- ``design``: one of ``stochastics.recipe.fragility.FRAGILITY_DESIGNS`` (``independent`` by default,
  ``competing-risks``, ``segment-pick-one``, ``segment-downscale``);
- ``master_seed``: optional; the recipe's master seed by default;
- ``structures``: each with its content ``token`` (for a reservoir, the reservoir's own content token)
  and its curves, either inline (``curves``: ``stochastics.fragility.response-curve`` 1.0 records, read with
  ``ResponseCurve.from_dict``) or read from a path of the ``fragility_curves`` input (``source``):
  ``format: plugin`` (``stochastics.fragility.readers.read_plugin_curves``: the fragility-curve plugin's model JSON
  or location CSV, the curves of one ``location``), ``format: system-response``
  (``read_system_response``: the mean curves of the named ``modes`` of a System-Response analysis) or
  ``format: response-function-xml`` (``read_response_function_xml``: a ``SystemResponseFunction`` XML element, or an
  element holding one such as a ``ReservoirModel``; ``stochastics_plugin._earlier_identifiers`` reads the format's
  earlier name as this one); optionally ``modes`` (a subset of a location's failure modes),
  ``segment`` and ``sites`` (the segment designs).

The recipe's columns are ``u__Fragility:<token>`` (``u__Fragility:<token>.<mode>`` for competing risks) and
``fragility_location__<segment>`` (``segment-pick-one``), Stochastics contracts Section 30.13. Every refusal of the
block, of a curve reader or of ``add_fragility`` (a recipe without synthetic years among them) is a refusal of the
configuration (exit 2). Every computation is a Stochastics call; this module reads the declarations and routes them.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from typing import Any

from stochastics_plugin._earlier_identifiers import FRAGILITY_FORMATS
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, refusals

__all__ = ["FORMATS", "FRAGILITY_ATTRIBUTE", "FRAGILITY_INPUT", "apply", "precheck"]

FRAGILITY_ATTRIBUTE = "fragility"
"""The attribute that declares the structures."""

FRAGILITY_INPUT = "fragility_curves"
"""The input whose paths hold the curve files the ``source`` entries read (one path key per file)."""

FORMATS = ("plugin", "system-response", "response-function-xml")
"""The curve-file formats a ``source`` entry reads."""

_SOURCE_KEYS = {
    "plugin": ({"format", "path_key", "location", "load_units", "modes"}, ("location", "load_units")),
    "system-response": ({"format", "path_key", "location", "load_units", "modes"}, ("location", "modes")),
    "response-function-xml": ({"format", "path_key", "location", "load_units"}, ("location", "load_units")),
}
"""The keys each format takes, and the keys it requires."""


def _structures(attributes: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the block's structure entries, refusing a block that is not an object with a list of them."""
    block = attributes[FRAGILITY_ATTRIBUTE]
    if not isinstance(block, dict) or not isinstance(block.get("structures"), list) or not block["structures"]:
        raise ConfigurationError("fragility must be an object with a non-empty structures list.")
    return block["structures"]


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a malformed ``fragility`` block before any input is fetched (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a ``fragility`` block outside a single-pass run, a structure with both or neither of ``curves`` and
        ``source``, a ``source`` key its format does not take or a required key it lacks, or an inline curve the
        engine refuses (``ResponseCurve.from_dict``).
    """
    if FRAGILITY_ATTRIBUTE not in attributes:
        return
    if attributes["uncertainty_mode"] == "FullUncertainty":
        raise ConfigurationError("fragility decides one capacity per structure and synthetic year of a single-pass "
                                 "recipe; uncertainty_mode is FullUncertainty.")
    from stochastics.fragility.curves import ResponseCurve

    for number, entry in enumerate(_structures(attributes)):
        label = f"fragility.structures[{number}]"
        if not isinstance(entry, dict):
            raise ConfigurationError(f"{label} must be an object.")
        if ("curves" in entry) == ("source" in entry):
            raise ConfigurationError(f"{label} needs exactly one of curves (inline response-curve records) and "
                                     f"source (a path of the {FRAGILITY_INPUT} input).")
        if "curves" in entry:
            with refusals(f"the inline curves of {label}", parsing=True):
                for curve in entry["curves"]:
                    ResponseCurve.from_dict(curve)
            continue
        source = entry["source"]
        kind = source.get("format") if isinstance(source, dict) else None
        kind = FRAGILITY_FORMATS.get(kind, kind) if isinstance(kind, str) else kind
        if kind not in FORMATS:
            raise ConfigurationError(f"{label}.source.format must be one of {', '.join(FORMATS)}.")
        taken, required = _SOURCE_KEYS[kind]
        stray = sorted(set(source) - taken)
        if stray:
            raise ConfigurationError(f"{label}.source ({kind}) does not take {', '.join(stray)}.")
        missing = [key for key in required if key not in source]
        if missing:
            raise ConfigurationError(f"{label}.source ({kind}) needs {', '.join(missing)}.")


def _selected(curves: list[Any], modes: list[str] | None, label: str) -> list[Any]:
    """Return the curves of the named failure modes, in the order named (every curve when none are named)."""
    if modes is None:
        return curves
    by_mode = {curve.mode: curve for curve in curves}
    absent = [mode for mode in modes if mode not in by_mode]
    if absent:
        raise ConfigurationError(f"{label}: the curve file has no failure mode {absent[0]!r} at this location; it "
                                 f"has {', '.join(str(curve.mode) for curve in curves)}.")
    return [by_mode[mode] for mode in modes]


def _source_curves(context: ActionContext, source: dict[str, Any], label: str) -> list[Any]:
    """Read the curves one ``source`` entry names from its path of the ``fragility_curves`` input."""
    from stochastics.fragility.readers import read_plugin_curves, read_response_function_xml, read_system_response

    path_key = source.get("path_key", "default")
    path = context.optional_input(FRAGILITY_INPUT, path_key)
    if path is None:
        raise ConfigurationError(f"{label}.source reads path {path_key!r} of the {FRAGILITY_INPUT} input; declare "
                                 "it.", data_source=FRAGILITY_INPUT)
    kind, location = FRAGILITY_FORMATS.get(source["format"], source["format"]), source["location"]
    with refusals(f"the {kind} curves of {label}", parsing=True):
        if kind == "plugin":
            curves = [curve for curve in read_plugin_curves(path, load_units=source["load_units"])
                      if curve.structure == location]
            if not curves:
                names = sorted({curve.structure for curve in read_plugin_curves(path,
                                                                                load_units=source["load_units"])})
                raise ConfigurationError(f"{label}: {path_key!r} holds no location {location!r}; it holds "
                                         f"{', '.join(names)}.", data_source=FRAGILITY_INPUT)
            return _selected(curves, source.get("modes"), label)
        if kind == "system-response":
            bands = read_system_response(path, structure=location, load_units=source.get("load_units"))
            absent = [mode for mode in source["modes"] if mode not in bands]
            if absent:
                raise ConfigurationError(f"{label}: {path_key!r} holds no curve {absent[0]!r}; it holds "
                                         f"{', '.join(bands)}.", data_source=FRAGILITY_INPUT)
            return [bands[mode].mean for mode in source["modes"]]
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as error:
            raise ConfigurationError(f"{label}: {path_key!r} is not XML: {error}",
                                     data_source=FRAGILITY_INPUT) from error
        return [read_response_function_xml(root, structure=location, load_units=source["load_units"])]


def apply(context: ActionContext, recipe: Any) -> Any:
    """Return the recipe with the declared structures' per-year capacities, or the recipe itself without any.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: the ``fragility`` attribute and the optional ``fragility_curves`` input.
    recipe : stochastics.recipe.model.Recipe
        The family's recipe, laid over synthetic years.

    Returns
    -------
    stochastics.recipe.model.Recipe
        ``add_fragility``'s recipe; the summary records the design, the structures and the columns added.

    Raises
    ------
    ConfigurationError
        For the ``fragility_curves`` input without the attribute, a path a structure reads that is not declared, a
        location or failure mode the curve file lacks, or a refusal of a reader or of ``add_fragility`` (a recipe
        without synthetic years, a segment that lists the wrong number of sites, a curve without the mode label
        competing risks needs, ...).
    """
    a = context.attributes
    if FRAGILITY_ATTRIBUTE not in a:
        if FRAGILITY_INPUT in context.inputs:
            raise ConfigurationError(f"Input {FRAGILITY_INPUT} holds the curves of the fragility attribute; give it.",
                                     data_source=FRAGILITY_INPUT)
        return recipe
    from stochastics.fragility.curves import ResponseCurve
    from stochastics.recipe.fragility import FragilityStructure, add_fragility

    block = a[FRAGILITY_ATTRIBUTE]
    structures = []
    for number, entry in enumerate(_structures(a)):
        label = f"fragility.structures[{number}]"
        if "curves" in entry:
            with refusals(f"the inline curves of {label}", parsing=True):
                curves = [ResponseCurve.from_dict(curve) for curve in entry["curves"]]
        else:
            curves = _source_curves(context, entry["source"], label)
        with refusals(f"the structure {label}", parsing=True):
            options: dict[str, Any] = {"segment": entry.get("segment")}
            if "sites" in entry:
                options["sites"] = entry["sites"]
            structures.append(FragilityStructure(entry["token"], curves[0] if len(curves) == 1 else curves,
                                                 **options))
    before = set(recipe.events().columns)
    with refusals("the fragility structures"):
        recipe = add_fragility(recipe, structures, design=block.get("design", "independent"),
                               master_seed=block.get("master_seed"))
    context.summary["fragility"] = {"design": block.get("design", "independent"), "structures": len(structures),
                                    "columns": sorted(set(recipe.events().columns) - before)}
    return recipe
