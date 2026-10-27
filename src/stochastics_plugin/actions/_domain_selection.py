"""Choose the SLAM transposition domain a scan-geometry ``build-domain`` builds on.

A SLAM run (``build-domain`` with ``domain_method: slam``) writes one GeoJSON file of format
``stochastics.domain.transposition-domain`` 1.0 holding one feature per drawn domain: a similarity (SIM) domain per
size multiplier (feature property ``area_mult``) or a significance (SIG) domain per level (``GSL``), all drawn from
the composite the run tested (``metadata.composite``). The scan geometry needs one polygon, so a scan-geometry
``build-domain`` whose ``transposition_domain`` input is such a file must name the domain with
``transposition_domain_selection``; there is no default:

    similarity[:<composite>]:<multiplier>      for example  similarity:mean:2   or  similarity:2
    significance[:<composite>]:<level>         for example  significance:mean:0.05   or  significance:0.05

``<composite>`` (``mean`` or ``median``), when given, must be the file's composite; the number must equal the
feature's ``area_mult`` or ``GSL``. A missing, malformed or unknown selection is refused (exit 2) with the list of
the domains the file holds, written in this form. A plain GeoJSON transposition domain takes no selection. A file
whose ``area_mult`` or ``GSL`` is not a number, or that holds two domains of one test and value (a selection could
not tell them apart), is an input error (exit 3).

The chosen feature is written as a one-feature FeatureCollection named after its identity
(``transposition-domain.similarity-mean-2.geojson``), which is the file ``stochastics archive geometry`` reads, so
the scan geometry's own provenance (``geometry.json`` ``domain``: name and SHA-256) and the sampling map's name the
chosen domain; the plugin also records the identity in the summary and in the optional ``domain_selection`` output.
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

from stochastics_plugin.checkpoint import sha256_file
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import reading_input

__all__ = ["DOMAIN_FORMAT", "SELECTION_FORMAT", "SELECTION_PATTERN", "available_selections", "parse_selection",
           "select_domain"]

DOMAIN_FORMAT = ("stochastics.domain.transposition-domain", "1.0")
"""The SLAM domain file's ``format`` and ``format_version``."""

SELECTION_FORMAT = "stochastics.plugin.domain-selection"
"""The ``format`` of the ``domain_selection`` output (version 1.0)."""

SELECTION_PATTERN = r"^(similarity|significance)(:(mean|median))?:[0-9]+(\.[0-9]+)?$"
"""The form of ``transposition_domain_selection`` (also the schema's pattern)."""

_TESTS = {"similarity": ("SIM", "area_mult"), "significance": ("SIG", "GSL")}


def parse_selection(text: str) -> tuple[str, str | None, float]:
    """Split a ``transposition_domain_selection`` into its parts, refusing a malformed one.

    Parameters
    ----------
    text : str
        The selection, ``similarity[:mean|median]:<size multiplier>`` or ``significance[:mean|median]:<level>``.

    Returns
    -------
    tuple
        ``(test, composite or None, value)``.

    Raises
    ------
    ConfigurationError
        If the text does not match ``SELECTION_PATTERN`` (exit 2).
    """
    if not isinstance(text, str) or not re.fullmatch(SELECTION_PATTERN, text):
        raise ConfigurationError(f"transposition_domain_selection {text!r} must read similarity[:mean|median]:<size "
                                 "multiplier> or significance[:mean|median]:<level>, for example similarity:mean:2.")
    parts = text.split(":")
    composite = parts[1] if len(parts) == 3 else None
    return parts[0], composite, float(parts[-1])


def _number(value: float) -> str:
    """A selection's number as written: ``2`` for 2.0, ``0.05`` for 0.05."""
    return str(int(value)) if float(value).is_integer() else repr(float(value))


def _read(path: Path) -> dict[str, Any] | None:
    """The SLAM domain document of a transposition-domain input, or None for a plain GeoJSON polygon."""
    with reading_input("transposition_domain"):
        document = json.loads(path.read_bytes().decode("utf-8"))
    if not isinstance(document, dict) or document.get("format") != DOMAIN_FORMAT[0]:
        return None
    if document.get("format_version") != DOMAIN_FORMAT[1]:
        raise InputError(f"The transposition domain file has format {DOMAIN_FORMAT[0]} version "
                         f"{document.get('format_version')!r}; the plugin reads version {DOMAIN_FORMAT[1]}.",
                         data_source="transposition_domain")
    metadata = document.get("metadata")
    features = document.get("features")
    if metadata is not None and (not isinstance(metadata, dict)
                                 or metadata.get("composite") not in (None, "mean", "median")):
        raise InputError("The SLAM metadata must be an object with composite mean or median.",
                         data_source="transposition_domain")
    if document.get("type") != "FeatureCollection" or not isinstance(features, list) or any(
            not isinstance(feature, dict) or feature.get("type") != "Feature"
            or not isinstance(feature.get("properties"), dict) for feature in features):
        raise InputError("The SLAM domain file must be a FeatureCollection with feature property objects.",
                         data_source="transposition_domain")
    # Validate the original CRS before selecting a feature: the selected RFC 7946
    # document has no legacy CRS member and must never relabel projected coordinates.
    from stochastics.domain import read_watershed

    if features:
        with reading_input("transposition_domain"):
            try:
                read_watershed(document)
            except TypeError as error:
                # Shapely reports malformed nested coordinate values as TypeError.
                # Limit this conversion to parsing the supplied GeoJSON document.
                raise InputError(f"The SLAM domain geometry has invalid coordinate structure: {error}",
                                 data_source="transposition_domain") from error
    return document


def _value(properties: dict[str, Any], key: str) -> float:
    """A feature's ``area_mult`` or ``GSL`` as a number, or an input error (exit 3) naming the value."""
    value = properties.get(key)
    try:
        if isinstance(value, bool):
            raise TypeError("a boolean")
        number = float(value)
        if not math.isfinite(number):
            raise ValueError("nonfinite")
    except (TypeError, ValueError):
        raise InputError(f"A {properties.get('mode')} domain of the transposition domain file has {key} {value!r}, "
                         "not a number.", data_source="transposition_domain") from None
    return number


def available_selections(document: dict[str, Any]) -> list[str]:
    """Return every domain of a SLAM domain file, as the selection that names it (``similarity:mean:2``).

    Parameters
    ----------
    document : dict
        The parsed SLAM domain file (format ``stochastics.domain.transposition-domain`` 1.0).

    Returns
    -------
    list of str
        One full selection (test, composite and value) per feature, in file order.
    """
    composite = (document.get("metadata") or {}).get("composite")
    names = []
    for feature in document.get("features", []):
        properties = feature.get("properties") or {}
        for test, (mode, key) in _TESTS.items():
            if properties.get("mode") == mode and key in properties:
                middle = f":{composite}" if composite else ""
                names.append(f"{test}{middle}:{_number(_value(properties, key))}")
    return names


def select_domain(path: Path, selection: str | None, work_directory: Path) -> tuple[Path, dict[str, Any] | None]:
    """Return the file the scan geometry reads, and the selection record.

    Parameters
    ----------
    path : pathlib.Path
        The ``transposition_domain`` input: a plain GeoJSON polygon or a SLAM domain file.
    selection : str or None
        The ``transposition_domain_selection`` attribute.
    work_directory : pathlib.Path
        Where the chosen feature is written as a one-feature FeatureCollection.

    Returns
    -------
    tuple
        ``(path, record)``: the GeoJSON the scan geometry reads (the input itself for a plain GeoJSON) and the
        selection record (format ``stochastics.plugin.domain-selection`` 1.0), or None for a plain GeoJSON.

    Raises
    ------
    ConfigurationError
        A selection with a plain GeoJSON, or a missing, malformed or unknown selection with a SLAM file (the message
        lists the available domains).
    InputError
        A SLAM file with another version, malformed metadata, feature collection,
        selection values, geometry or CRS, or more than one matching domain.
    """
    document = _read(path)
    if document is None:
        if selection is not None:
            raise ConfigurationError("transposition_domain_selection names a domain of a SLAM transposition-domain "
                                     "file; this transposition_domain input is a plain GeoJSON polygon.",
                                     data_source="transposition_domain")
        return path, None
    available = available_selections(document)
    listing = ", ".join(available) if available else "none (the SLAM run drew no domain)"
    if selection is None:
        raise ConfigurationError("The transposition_domain input is a SLAM domain file "
                                 f"({len(available)} domains); choose one with transposition_domain_selection. "
                                 f"Available: {listing}.", data_source="transposition_domain")
    test, composite, value = parse_selection(selection)
    mode, key = _TESTS[test]
    file_composite = (document.get("metadata") or {}).get("composite")
    matches = [feature for feature in document.get("features", [])
               if (feature.get("properties") or {}).get("mode") == mode and key in (feature.get("properties") or {})
               and _value(feature["properties"], key) == value]
    if not matches or (composite is not None and composite != file_composite):
        raise ConfigurationError(f"transposition_domain_selection {selection!r} names no domain of the SLAM file. "
                                 f"Available: {listing}.", data_source="transposition_domain")
    if len(matches) > 1:
        raise InputError(f"The SLAM file holds {len(matches)} domains for transposition_domain_selection "
                         f"{selection!r}; a selection must name one domain.", data_source="transposition_domain")
    identity = f"{test}:{file_composite}:{_number(value)}" if file_composite else f"{test}:{_number(value)}"
    target = work_directory / f"transposition-domain.{identity.replace(':', '-')}.geojson"
    chosen = {"type": "FeatureCollection", "features": [matches[0]]}
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(chosen, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    record = {"format": SELECTION_FORMAT, "format_version": "1.0", "selection": selection, "identity": identity,
              "test": test, "composite": file_composite, "value": value, "properties": matches[0].get("properties"),
              "source_file_sha256": sha256_file(path), "source_format": list(DOMAIN_FORMAT),
              "source_metadata": document.get("metadata"), "domain_file": target.name,
              "domain_file_sha256": sha256_file(target)}
    return target, record
