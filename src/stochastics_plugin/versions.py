"""The versions every run is attributed to (cc-standards STD-DET-007), read without starting .NET.

``engine_identity`` reports the plugin version, the hydrostochastics distribution version (a published release
never changes, so the version names its source), and the pynumerics distribution with the SHA-256 of the
``Numerics.dll`` it declares. ``numerics_runtime_identity`` loads .NET and Numerics and reports the assembly actually
loaded; only the self-check calls it.
"""

from __future__ import annotations

import json
from functools import cache
from importlib import metadata
from typing import Any

__all__ = ["engine_identity", "identity_digest", "numerics_runtime_identity"]


def _distribution_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "not installed"


@cache
def engine_identity() -> dict[str, Any]:
    """Return the static identity of the plugin and the engine it wraps.

    Returns
    -------
    dict
        ``stochastics_plugin``, ``hydrostochastics``, ``pynumerics``, ``numerics_version``, ``numerics_sha256``
        and ``cc_py_sdk``.
    """
    from stochastics_plugin import __version__

    identity: dict[str, Any] = {
        "stochastics_plugin": __version__,
        "hydrostochastics": _distribution_version("hydrostochastics"),
        "pynumerics": _distribution_version("pynumerics"),
        "cc_py_sdk": _distribution_version("cc_py_sdk"),
    }
    try:
        from pynumerics import NUMERICS_SHA256, NUMERICS_VERSION  # importing pynumerics starts no .NET
        identity["numerics_version"] = NUMERICS_VERSION
        identity["numerics_sha256"] = NUMERICS_SHA256
    except ImportError:
        identity["numerics_version"] = identity["numerics_sha256"] = "not installed"
    return identity


def identity_digest() -> str:
    """Return the SHA-256 of the canonical JSON of ``engine_identity`` (part of every checkpoint key).

    Returns
    -------
    str
        The lower-case hexadecimal digest.
    """
    from stochastics.identity import sha256_hex

    text = json.dumps(engine_identity(), sort_keys=True, separators=(",", ":"))
    return sha256_hex(text.encode("utf-8"))


def numerics_runtime_identity() -> dict[str, Any]:
    """Start .NET, load Numerics, and return the loaded assembly's identity with the DLL's SHA-256.

    Returns
    -------
    dict
        ``assembly_version``, ``informational_version``, ``location``, ``sha256`` (of the loaded file, from
        ``pynumerics.numerics_identity``) and ``matches_declared`` (``NumericsIdentity.is_packaged``: the SHA-256 and
        assembly version pynumerics declares).
    """
    from pynumerics import numerics_identity

    loaded = numerics_identity()
    return {"assembly_version": str(loaded.version), "informational_version": str(loaded.informational_version),
            "location": str(loaded.location), "sha256": loaded.sha256,
            "matches_declared": loaded.is_packaged}
