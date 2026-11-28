"""Payload values written for earlier versions of the plugin, and the current value each one reads as.

The plugin accepts these values and reads each as its current value before the payload is validated, so a payload
written for an earlier version still runs. This module is the one place in the plugin the earlier values appear
(``tests/test_public_tree.py`` exempts it); the identifiers Stochastics itself wrote earlier live in
``stochastics._earlier_identifiers``.
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

__all__ = ["FRAGILITY_FORMATS", "current_document"]

FRAGILITY_FORMATS: dict[str, str] = {
    "hydrologics-srf": "response-function-xml",
}
"""Each earlier ``fragility`` source format, mapped to the format this version names in its place."""


def current_document(document: Mapping[str, Any]) -> dict[str, Any]:
    """Return a copy of an action document with every earlier value read as its current one.

    Parameters
    ----------
    document : mapping
        From ``stochastics_plugin.validation.action_document``, with coerced attributes.

    Returns
    -------
    dict
        The document, with each ``fragility`` structure's earlier ``source.format`` replaced by its current value.
        Any other value, and a document without a ``fragility`` attribute, is returned unchanged.
    """
    current = copy.deepcopy(dict(document))
    block = current.get("attributes", {}).get("fragility")
    structures = block.get("structures") if isinstance(block, dict) else None
    for entry in structures if isinstance(structures, list) else ():
        source = entry.get("source") if isinstance(entry, dict) else None
        if isinstance(source, dict) and isinstance(source.get("format"), str):
            source["format"] = FRAGILITY_FORMATS.get(source["format"], source["format"])
    return current
