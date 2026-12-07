"""Validate an action's payload against its JSON Schema, with field-level errors (exit code 2).

Each action has one schema (``stochastics_plugin/schemas/<action>.schema.json``, JSON Schema 2020-12) describing
an *action document*::

    {"attributes": {...}, "inputs": {"<data source>": {"<path key>": "<path>"}}, "outputs": {...}}

Compute manifests carry every payload attribute as a string (the cloud-compute ``PayloadAttributes`` schema), so
``coerce_attributes`` first parses a string attribute into the type its schema declares (integer, number, boolean,
or a JSON array or object); the parsed document is then validated and every error is reported with its JSON
pointer (cc-standards STD-WIRE-021). Defaults declared in the schema are applied to absent attributes after
validation.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Mapping
from functools import cache
from importlib import resources
from typing import Any

from jsonschema import Draft202012Validator

from stochastics_plugin._earlier_identifiers import current_document
from stochastics_plugin.errors import ConfigurationError

__all__ = ["action_document", "apply_defaults", "coerce_attributes", "load_schema", "validate_document"]

_INTEGER = re.compile(r"[+-]?[0-9]+")
_NUMBER = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
"""A decimal number in ASCII digits. ``float`` alone would also read ``1_000`` and digits of other scripts."""


@cache
def load_schema(action: str) -> dict[str, Any]:
    """Return the JSON Schema of an action (package data ``schemas/<action>.schema.json``)."""
    text = resources.files("stochastics_plugin").joinpath("schemas", f"{action}.schema.json").read_text("utf-8")
    schema = json.loads(text)
    Draft202012Validator.check_schema(schema)
    return schema


def _declared_types(prop: Mapping[str, Any]) -> tuple[str, ...]:
    kind = prop.get("type")
    if isinstance(kind, str):
        return (kind,)
    if isinstance(kind, list):
        return tuple(kind)
    return ()


def _parse(text: str, types: tuple[str, ...]) -> Any:
    """Parse one string attribute into the first declared non-string type it reads as; else return it unchanged."""
    stripped = text.strip()
    for kind in types:
        if kind == "string":
            return text
        if kind == "integer" and _INTEGER.fullmatch(stripped):
            return int(stripped)
        if kind == "number" and _NUMBER.fullmatch(stripped):
            value = float(stripped)
            if math.isfinite(value):
                return int(stripped) if _INTEGER.fullmatch(stripped) else value
        if kind == "boolean" and stripped.lower() in ("true", "false"):
            return stripped.lower() == "true"
        if kind in ("array", "object"):
            try:
                value = json.loads(stripped)
            except json.JSONDecodeError:
                continue
            if (kind == "array") == isinstance(value, list) and (kind == "object") == isinstance(value, dict):
                return value
        if kind == "null" and stripped.lower() in ("", "null"):
            return None
    return text


def coerce_attributes(attributes: Mapping[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    """Parse string attributes into the types the schema declares for them.

    Parameters
    ----------
    attributes : mapping
        The raw attributes.
    schema : mapping
        The action schema.

    Returns
    -------
    dict
        A new dictionary; attributes the schema does not declare are returned unchanged (and refused later by
        ``additionalProperties``).
    """
    properties = schema.get("properties", {}).get("attributes", {}).get("properties", {})
    coerced: dict[str, Any] = {}
    for name, value in attributes.items():
        prop = properties.get(name)
        if prop is not None and isinstance(value, str):
            types = _declared_types(prop)
            if types and "string" not in types:
                value = _parse(value, types)
        coerced[name] = value
    return coerced


def apply_defaults(attributes: Mapping[str, Any], schema: Mapping[str, Any]) -> dict[str, Any]:
    """Return the attributes with every schema default filled in for an absent attribute.

    Parameters
    ----------
    attributes : mapping
        The given attributes.
    schema : mapping
        The action schema.

    Returns
    -------
    dict
        A copy of the attributes with each absent attribute's default (a deep copy).
    """
    properties = schema.get("properties", {}).get("attributes", {}).get("properties", {})
    filled = dict(attributes)
    for name, prop in properties.items():
        if name not in filled and "default" in prop:
            filled[name] = json.loads(json.dumps(prop["default"]))
    return filled


def action_document(attributes: Mapping[str, Any], inputs: Mapping[str, Mapping[str, str]],
                    outputs: Mapping[str, Mapping[str, str]]) -> dict[str, Any]:
    """Assemble the document an action schema validates.

    Parameters
    ----------
    attributes : mapping
        The action's attributes.
    inputs, outputs : mapping
        Data source name to path key to data-source path.

    Returns
    -------
    dict
        ``{"attributes": ..., "inputs": ..., "outputs": ...}``.
    """
    return {"attributes": dict(attributes), "inputs": {k: dict(v) for k, v in inputs.items()},
            "outputs": {k: dict(v) for k, v in outputs.items()}}


def _pointer(path: Any) -> str:
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in path)


def _message(error: Any) -> str:
    """A violation's message: the property's ``x-format-message`` for a pattern violation, else the validator's."""
    custom = error.schema.get("x-format-message") if isinstance(error.schema, Mapping) else None
    if error.validator == "pattern" and isinstance(custom, str):
        return f"{custom}; got {error.instance!r}"
    return error.message


def validate_document(action: str, document: Mapping[str, Any]) -> dict[str, Any]:
    """Validate an action document and return it with the attribute defaults applied.

    Parameters
    ----------
    action : str
        The action name.
    document : mapping
        From ``action_document``, with coerced attributes.

    Returns
    -------
    dict
        The validated document; ``document["attributes"]`` holds every attribute, defaults included.

    Raises
    ------
    ConfigurationError
        Listing every violation as ``<JSON pointer>: <message>``, sorted by pointer. A property whose schema carries
        ``x-format-message`` reports a ``pattern`` violation with that text and the value given.
    """
    schema = load_schema(action)
    document = current_document(document)
    validator = Draft202012Validator(schema)
    errors = sorted(validator.iter_errors(document), key=lambda e: (_pointer(e.absolute_path), e.message))
    if errors:
        lines = [f"{_pointer(e.absolute_path) or '/'}: {_message(e)}" for e in errors]
        raise ConfigurationError(f"The {action} payload is invalid: " + "; ".join(lines))
    validated = dict(document)
    validated["attributes"] = apply_defaults(document["attributes"], schema)
    return validated
