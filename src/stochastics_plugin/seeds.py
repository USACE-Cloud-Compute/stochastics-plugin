"""Read the seeds ``seed-generator-plugin`` writes (``seeds.json``) and hand them to the engine.

``seed-generator-plugin`` writes one event configuration per CC event, ``{"seeds": {"<plugin>": {"event_seed",
"block_seed", "realization_seed"}}}``, either as one object (an event-store read of one event) or as a JSON array
over the events in order (its ``file`` output, the first element being event ``first_event_number``, 1 by
default). ``read_seed_set`` returns this plugin's entry for one event, the 64-bit seeds unchanged.

Under the split design's ``cc-per-event`` stream layout (Hydrologics split design §9.3) the knowledge-uncertainty
draws of a realization come from ``realization_seed`` and the aleatory draws of the event from ``event_seed``, each
split by ``stochastics.random.split_cc_seed`` into a 31-bit master and its high bits, the high bits folded into the
stream name (``f"{name}#{high}"``). Stochastics is the seed authority: the plugin never composes a stream itself,
and no Stochastics function composes the folded streams or generates a ``cc-per-event`` recipe yet (the stream
registry lists ``{name}#{high}`` as reserved, "nothing composes the name yet"). ``require_cc_per_event_generator``
therefore raises the documented stub (HYDRO-1334) until the engine provides it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import InputError, UnsupportedRequestError

__all__ = ["SeedSet", "read_seed_set", "require_cc_per_event_generator"]

_INT64_MIN, _INT64_MAX = -(2**63), 2**63 - 1


@dataclass(frozen=True)
class SeedSet:
    """One plugin's seeds for one CC event.

    Parameters
    ----------
    event_seed : int
        The aleatory seed of the event.
    realization_seed : int
        The knowledge-uncertainty seed, constant within a realization.
    block_seed : int or None
        The block seed, when the generator wrote one.
    """

    event_seed: int
    realization_seed: int
    block_seed: int | None = None

    def as_dict(self) -> dict[str, int | None]:
        """Return the seeds as a dictionary."""
        return {"event_seed": self.event_seed, "realization_seed": self.realization_seed,
                "block_seed": self.block_seed}


def _seed(entry: Mapping[str, Any], name: str, where: str, required: bool = True) -> int | None:
    value = entry.get(name)
    if value is None and not required:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not _INT64_MIN <= value <= _INT64_MAX:
        raise InputError(f"{where}: {name} must be a 64-bit integer; got {value!r}.", data_source="seeds")
    return value


def read_seed_set(path: Path, plugin_name: str, event_number: int, first_event_number: int = 1) -> SeedSet:
    """Return one plugin's seeds for one event from a ``seeds.json`` file.

    Parameters
    ----------
    path : pathlib.Path
        The local copy of the seeds document.
    plugin_name : str
        The plugin name the seed generator was configured with.
    event_number : int
        The CC event number (used only when the document is an array).
    first_event_number : int, default 1
        The event number of the array's first element.

    Returns
    -------
    SeedSet
        The seeds.

    Raises
    ------
    InputError
        If the document is not JSON of either form, the event is outside the array, or the plugin has no seeds.
    """
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
        raise InputError(f"The seeds document cannot be read: {error}", data_source="seeds") from error
    if isinstance(document, list):
        position = event_number - first_event_number
        if not 0 <= position < len(document):
            raise InputError(f"Event {event_number} is outside the seeds array (events {first_event_number} to "
                             f"{first_event_number + len(document) - 1}).", data_source="seeds")
        document = document[position]
        where = f"seeds[{position}]"
    else:
        where = "seeds"
    if not isinstance(document, dict) or not isinstance(document.get("seeds"), dict):
        raise InputError(f"{where} is not an event configuration with a 'seeds' object.", data_source="seeds")
    entry = document["seeds"].get(plugin_name)
    if not isinstance(entry, dict):
        names = ", ".join(sorted(document["seeds"])) or "none"
        raise InputError(f"{where} holds no seeds for plugin {plugin_name!r} (plugins: {names}).",
                         data_source="seeds")
    where = f"{where}.seeds[{plugin_name!r}]"
    return SeedSet(_seed(entry, "event_seed", where), _seed(entry, "realization_seed", where),
                   _seed(entry, "block_seed", where, required=False))


def require_cc_per_event_generator(what: str) -> None:
    """Raise the ``cc-per-event`` stub: Stochastics composes no folded stream and no ``cc-per-event`` recipe yet.

    Parameters
    ----------
    what : str
        The request, for example ``"sample-events with seed_source 'seeds-json'"``.

    Raises
    ------
    UnsupportedRequestError
        Always, naming HYDRO-1334 (the cross-repository seed registry and random-slot authority).
    """
    raise UnsupportedRequestError(
        f"{what} needs the cc-per-event stream layout (split design §9.3): seeds.json was read, but Stochastics "
        "has no function that derives the folded '{name}#{high}' streams from a CC seed or generates a "
        "cc-per-event recipe, and the plugin does not compose seeds itself. Use seed_source 'master-seed' for now.",
        issue="HYDRO-1334",
        missing="a Stochastics cc-per-event recipe generator (split_cc_seed fold composer, stochastics.random)",
    )
