"""The versions every run is attributed to (cc-standards STD-DET-007), read without starting .NET.

``engine_identity`` reports the plugin version, the Stochastics distribution version and the Stochastics source
commit the image was built from (the ``STOCHASTICS_COMMIT`` file the staging script writes; hydrostochastics
0.3.0 is not released yet, so the commit is the engine's identity), and the rmc-numerics distribution with the
SHA-256 of the ``Numerics.dll`` it declares. ``numerics_runtime_identity`` loads .NET and Numerics and reports
the assembly actually loaded; only the self-check calls it.
"""

from __future__ import annotations

import hashlib
import json
from functools import cache
from importlib import metadata
from pathlib import Path
from typing import Any

__all__ = ["COMMIT_LOCATIONS", "engine_identity", "identity_digest", "numerics_runtime_identity"]

COMMIT_LOCATIONS: tuple[Path, ...] = (
    Path("/opt/stochastics-plugin/STOCHASTICS_COMMIT"),
    Path(__file__).resolve().parents[2] / "build" / "stochastics-src" / "STOCHASTICS_COMMIT",
)
"""Where the recorded Stochastics source commit is looked for: the image, then a development checkout."""


def _distribution_version(name: str) -> str:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return "not installed"


def _stochastics_commit() -> str:
    for location in COMMIT_LOCATIONS:
        if location.is_file():
            return location.read_text(encoding="ascii").strip()
    return "unrecorded"


@cache
def engine_identity() -> dict[str, Any]:
    """Return the static identity of the plugin and the engine it wraps.

    Returns
    -------
    dict
        ``stochastics_plugin``, ``hydrostochastics``, ``stochastics_commit``, ``rmc_numerics``,
        ``numerics_version``, ``numerics_sha256`` and ``cc_py_sdk``.
    """
    from stochastics_plugin import __version__

    identity: dict[str, Any] = {
        "stochastics_plugin": __version__,
        "hydrostochastics": _distribution_version("hydrostochastics"),
        "stochastics_commit": _stochastics_commit(),
        "rmc_numerics": _distribution_version("rmc-numerics"),
        "cc_py_sdk": _distribution_version("cc_py_sdk"),
    }
    try:
        from rmc_numerics import _version as numerics_version  # static module: no .NET start
        identity["numerics_version"] = numerics_version.NUMERICS_VERSION
        identity["numerics_sha256"] = numerics_version.NUMERICS_SHA256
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
    text = json.dumps(engine_identity(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def numerics_runtime_identity() -> dict[str, Any]:
    """Start .NET, load Numerics, and return the loaded assembly's identity with the DLL's SHA-256.

    Returns
    -------
    dict
        ``assembly_version``, ``informational_version``, ``location``, ``sha256`` (computed from the loaded file)
        and ``matches_declared`` (whether it equals the SHA-256 rmc-numerics declares).
    """
    from stochastics.numerics import numerics_identity

    loaded = numerics_identity()
    sha256 = hashlib.sha256(Path(loaded.location).read_bytes()).hexdigest()
    return {"assembly_version": str(loaded.version), "informational_version": str(loaded.informational_version),
            "location": str(loaded.location), "sha256": sha256,
            "matches_declared": sha256 == engine_identity().get("numerics_sha256")}
