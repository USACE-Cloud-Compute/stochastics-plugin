"""Cloud-compute runs: where one CC event sits in its run, its seeds, and the plugin side of the fan-in.

Under the ``cc-per-event`` layout (Hydrologics split design §9.3; Stochastics contracts revision 37) one CC event is
one recipe row. Its position follows the offset formula of the Mode 2 input contract (``docs/design/
mode2-input-contract.md`` §5.2 and question 8):

- ``offset = event_number - first_event_number``;
- ``realization_index = offset // E`` and ``event_index = offset mod E``, with ``E`` the events of one realization
  (the strata times the per-stratum quota; Mode 2: bins times events per bin);
- the offset must lie in ``[0, R x E)`` for the run's ``R`` realizations.

seed-generator-plugin (bedc5f7, ``internal/compute/seed-generator-model.go:29``) gives an event the realization seed
of ``floor(event_identifier / events_per_realization)``, counted from the CC event number itself. Its realization and
the plugin's agree for every event only when ``first_event_number`` is a multiple of ``E`` lying at realization 0,
that is when the identifiers start at 0; with 1-based numbers the last event of each realization gets the next
realization's seed. Wherever the recipe reads the realization seed (knowledge-uncertainty draws) a misaligned run
is refused (exit 2) for every one of its events, at the precheck (``check_run_alignment``) and again when the seeds
are read (``check_seed_generator_alignment``); elsewhere the alignment is recorded in the summary only.

The supported seed-generator model is its ``RealizationModel`` (the ``realization-seed-generation`` action: one
event's seeds from the CC event identifier, realization ``floor(identifier / events_per_realization)``), which the
check above models. The ``BlockModel`` actions number events from 1 and size each realization by Poisson block
counts, which the fixed ``E`` of the offset formula does not describe; their ``seeds.json`` arrays serve runs that
read no realization seed (``first_event_number`` 1, the schema default, is the event number of the array's first
element).

The seeds come from ``seeds.json`` (``stochastics_plugin.seeds.read_seed_set``) through the engine's
``stochastics.random.CloudComputeSeeds.from_seed_set``; ``run_seed`` (one seed for every event of the run, the
Latin-hypercube design) is a payload attribute. Stochastics composes every stream; the plugin passes the seeds and
the position, nothing more.

The fan-in is the ``assemble-frequency`` action (``stochastics_plugin.actions.assemble_frequency``); this module
provides its enumeration (``gather_cc_events``): every event number of the run, the key of each event's recipe
from a template (no store listing), the failed events from the job statuses, and the refusal of absent events whose
weight the engine's ``event_table_from_cc_events`` cannot rebuild.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals
from stochastics_plugin.seeds import read_seed_set

__all__ = ["CcPosition", "GatheredRun", "cc_event_numbers", "cc_position", "check_run_alignment",
           "check_seed_generator_alignment", "event_key", "gather_cc_events", "read_cc_seeds"]

FAILED_STATUSES = frozenset({"FAILED", "FAILURE", "ERROR", "CANCELLED", "TIMEOUT"})
"""Job statuses that make a CC event failed (case-insensitive): its responses, if any, are ignored."""


@dataclass(frozen=True)
class CcPosition:
    """One CC event's place in its run.

    Parameters
    ----------
    event_number : int
        The CC event number (``CC_EVENT_NUMBER``).
    first_event_number : int
        The run's first event number.
    events_per_realization : int
        ``E``.
    realization_count : int
        ``R``.
    """

    event_number: int
    first_event_number: int
    events_per_realization: int
    realization_count: int

    @property
    def offset(self) -> int:
        """``event_number - first_event_number``."""
        return self.event_number - self.first_event_number

    @property
    def realization_index(self) -> int:
        """``offset // E``."""
        return self.offset // self.events_per_realization

    @property
    def event_index(self) -> int:
        """``offset mod E``: the row within the realization."""
        return self.offset % self.events_per_realization

    def as_dict(self) -> dict[str, int]:
        """Return the position for the job summary.

        Returns
        -------
        dict
            The event number, offset, ``E``, ``R``, realization index and event index.
        """
        return {"event_number": self.event_number, "offset": self.offset,
                "events_per_realization": self.events_per_realization, "realization_count": self.realization_count,
                "realization_index": self.realization_index, "event_index": self.event_index}


def cc_position(event_number: int, first_event_number: int, events_per_realization: int,
                realization_count: int) -> CcPosition:
    """Return a CC event's position, refusing an event outside the run (exit 2).

    Parameters
    ----------
    event_number : int
        The CC event number (``CC_EVENT_NUMBER``).
    first_event_number : int
        The CC event number of offset 0.
    events_per_realization : int
        The events of one realization, ``E``.
    realization_count : int
        The run's realizations, ``R``.

    Returns
    -------
    CcPosition
        The event's offset, realization index and event index.

    Raises
    ------
    ConfigurationError
        If ``E`` or ``R`` is not positive or the offset lies outside ``[0, R x E)``.
    """
    if events_per_realization < 1 or realization_count < 1:
        raise ConfigurationError(f"A run needs positive events per realization and realizations; got "
                                 f"{events_per_realization} and {realization_count}.")
    position = CcPosition(int(event_number), int(first_event_number), int(events_per_realization),
                          int(realization_count))
    total = position.events_per_realization * position.realization_count
    if not 0 <= position.offset < total:
        raise ConfigurationError(f"CC event {event_number} lies outside the run: offset {position.offset} from "
                                 f"first_event_number {first_event_number} must lie in [0, {total}) "
                                 f"({realization_count} realizations of {events_per_realization} events).")
    return position


_ALIGNMENT_ADVICE = ("Number the CC events from 0 (first_event_number 0) with seed-generator's "
                     "events_per_realization equal to the run's.")


def check_run_alignment(event_number: int, first_event_number: int, *, events_per_realization: int | None = None,
                        seed_generator_events_per_realization: int | None = None) -> None:
    """Refuse a run whose events seed-generator's ``RealizationModel`` would seed from the wrong realization.

    ``floor(n / E)`` equals ``(n - first_event_number) // E`` for every event ``n`` of the run only when
    ``first_event_number`` is 0 and seed-generator's ``events_per_realization`` is the run's ``E``. Any other run
    misplaces some of its events, so the refusal is decided from the run's attributes alone and every event of the
    run refuses together (at the precheck, before any input is fetched). ``E`` is compared when both are known.

    Parameters
    ----------
    event_number : int
        The CC event number (named in the refusal).
    first_event_number : int
        The run's first event number.
    events_per_realization, seed_generator_events_per_realization : int, optional
        The run's ``E`` and seed-generator's.

    Raises
    ------
    ConfigurationError
        When the run is misaligned.
    """
    if int(first_event_number) != 0:
        raise ConfigurationError(
            f"seed-generator gave CC event {event_number} the realization seed of floor(event_number / "
            "events_per_realization), counted from 0 (its RealizationModel), but the run's first_event_number is "
            f"{first_event_number}: the events of one realization would draw different knowledge values, so every "
            "event of this run is refused. " + _ALIGNMENT_ADVICE)
    if seed_generator_events_per_realization is not None and int(seed_generator_events_per_realization) < 1:
        raise ConfigurationError("seed_generator_events_per_realization must be positive.")
    if events_per_realization is not None and seed_generator_events_per_realization is not None \
            and int(events_per_realization) != int(seed_generator_events_per_realization):
        raise ConfigurationError(
            f"seed-generator counts {seed_generator_events_per_realization} events per realization and the run "
            f"{events_per_realization}: the events of one realization would draw different knowledge values, so "
            "every event of this run is refused. " + _ALIGNMENT_ADVICE)


def check_seed_generator_alignment(position: CcPosition, seed_generator_events_per_realization: int,
                                   required: bool) -> dict[str, Any]:
    """Compare the plugin's realization with the one seed-generator-plugin gave the event's realization seed.

    seed-generator's ``RealizationModel`` computes ``floor(event_identifier / events_per_realization)`` from the CC
    event number. When ``required`` (the recipe reads the realization seed) a misaligned run is refused for every
    one of its events, not only for the events whose realization differs (``check_run_alignment``).

    Parameters
    ----------
    position : CcPosition
        The event's position in the plugin's numbering.
    seed_generator_events_per_realization : int
        The ``events_per_realization`` of the seed-generator-plugin payload.
    required : bool
        Whether the recipe reads the realization seed.

    Returns
    -------
    dict
        ``seed_generator_realization`` and ``aligned``, for the summary.

    Raises
    ------
    ConfigurationError
        When ``required`` and the run is misaligned.
    """
    if seed_generator_events_per_realization < 1:
        raise ConfigurationError("seed_generator_events_per_realization must be positive.")
    theirs = position.event_number // seed_generator_events_per_realization
    aligned = theirs == position.realization_index and \
        seed_generator_events_per_realization == position.events_per_realization
    if required and not aligned:
        raise ConfigurationError(
            f"seed-generator gave CC event {position.event_number} the realization seed of realization {theirs} "
            f"(floor(event_number / {seed_generator_events_per_realization})), but the event is row "
            f"{position.event_index} of realization {position.realization_index} (offset from first_event_number "
            f"{position.first_event_number}, {position.events_per_realization} events per realization): the "
            "events of one realization would draw different knowledge values, so every event of this run is "
            "refused. " + _ALIGNMENT_ADVICE)
    if required:
        check_run_alignment(position.event_number, position.first_event_number,
                            events_per_realization=position.events_per_realization,
                            seed_generator_events_per_realization=seed_generator_events_per_realization)
    return {"seed_generator_realization": theirs, "aligned": aligned}


def read_cc_seeds(context: ActionContext, position: CcPosition, run_seed: int | None, *,
                  realization_seed_used: bool) -> tuple[Any, Any]:
    """Read the CC event's seeds and build its engine position: ``(CloudComputeSeeds, CloudComputeEvent)``.

    The seeds entry needs ``block_seed`` (the engine records it). The summary receives the seeds, the position and
    the seed-generator alignment.

    Parameters
    ----------
    context : ActionContext
        The action's context: the ``seeds`` input and the seed attributes.
    position : CcPosition
        The event's position (``cc_position``).
    run_seed : int or None
        The run's ``run_seed`` attribute.
    realization_seed_used : bool
        Whether the recipe reads the realization seed (a misaligned realization is then refused).

    Returns
    -------
    tuple
        ``(CloudComputeSeeds, CloudComputeEvent)``, the generator's ``cc_seeds`` and ``cc_event``.

    Raises
    ------
    ConfigurationError
        Without the ``seeds`` input, or a misaligned realization (``check_seed_generator_alignment``).
    InputError
        For an unreadable seeds document or an entry the engine refuses (no ``block_seed``, not 64-bit).
    """
    from stochastics.random import CloudComputeEvent, CloudComputeSeeds

    a = context.attributes
    path = context.optional_input("seeds")
    if path is None:
        raise ConfigurationError("seed_source 'seeds-json' needs the seeds input.", data_source="seeds")
    alignment = check_seed_generator_alignment(
        position, int(a.get("seed_generator_events_per_realization", position.events_per_realization)),
        required=realization_seed_used)
    entry = read_seed_set(path, a["seeds_plugin_name"], position.event_number, position.first_event_number)
    if entry.block_seed is None:
        raise InputError("The seeds entry holds no block_seed; the cc-per-event recipe records it.",
                         data_source="seeds")
    with reading_input("seeds"):
        seeds = CloudComputeSeeds.from_seed_set(entry.as_dict())
    with refusals("the CC event position"):
        event = CloudComputeEvent(position.event_index, position.events_per_realization, position.realization_index,
                                  position.realization_count, run_seed)
    context.summary.update({"seeds": entry.as_dict(), "cc_position": position.as_dict(),
                            "seed_generator_alignment": alignment})
    return seeds, event


# -- the fan-in's plugin side ------------------------------------------------------------------------------------


def cc_event_numbers(first_event_number: int, realization_count: int, events_per_realization: int) -> list[int]:
    """Return every event number of the run, ``first_event_number`` to ``first_event_number + R x E - 1``.

    Parameters
    ----------
    first_event_number : int
        The CC event number of offset 0.
    realization_count : int
        The run's realizations, ``R``.
    events_per_realization : int
        The events of one realization, ``E``.

    Returns
    -------
    list of int
        The event numbers in order.

    Raises
    ------
    ConfigurationError
        If ``R`` or ``E`` is not positive.
    """
    if realization_count < 1 or events_per_realization < 1:
        raise ConfigurationError("realization_count and events_per_realization must be positive.")
    return list(range(first_event_number, first_event_number + realization_count * events_per_realization))


def event_key(template: str, event_number: int) -> str:
    """Return the key of one event's object from a template naming ``{event_number}`` (the per-event recipe key).

    Parameters
    ----------
    template : str
        The key template, holding ``{event_number}``.
    event_number : int
        The CC event number.

    Returns
    -------
    str
        The template with the event number substituted.

    Raises
    ------
    ConfigurationError
        If the template does not name ``{event_number}``.
    """
    if "{event_number}" not in template:
        raise ConfigurationError(f"The key template {template!r} must name {{event_number}}.")
    return template.replace("{event_number}", str(int(event_number)))


@dataclass(frozen=True)
class GatheredRun:
    """A run's CC events as the engine's fan-in takes them.

    Parameters
    ----------
    events : list of (Recipe, RoutedResponses or None)
        Every event whose recipe was found.
    failed_events : list of (int, int)
        ``(realization_index, event_index)`` of the events whose job failed.
    absent_event_numbers : list of int
        Event numbers without a recipe.
    missing_response_event_numbers : list of int
        Event numbers with a recipe and no responses (missing events).
    """

    events: list[tuple[Any, Any]]
    failed_events: list[tuple[int, int]]
    absent_event_numbers: list[int]
    missing_response_event_numbers: list[int]

    def table(self, *, targets: Any = None, require_complete: bool = False) -> Any:
        """Return the engine's ``event_table_from_cc_events`` over the gathered events.

        Parameters
        ----------
        targets : optional
            The response targets to keep, passed to the engine (all when omitted).
        require_complete : bool, optional
            Whether the engine refuses a run with missing events.

        Returns
        -------
        stochastics.postprocess.cc_events.CcEventTable
            The run's event table.

        Raises
        ------
        InputError
            When the engine refuses the events (exit 3).
        """
        from stochastics.postprocess.cc_events import event_table_from_cc_events

        with reading_input("recipe"):
            return event_table_from_cc_events(self.events, failed_events=self.failed_events, targets=targets,
                                              require_complete=require_complete)


def gather_cc_events(event_numbers: Iterable[int], first_event_number: int, events_per_realization: int,
                     realization_count: int, read_recipe_of: Callable[[int], Path | None],
                     read_responses_of: Callable[[int], Path | None], *,
                     job_statuses: Mapping[int, str] | None = None) -> GatheredRun:
    """Read every event's recipe (and responses) by event number and prepare the engine's fan-in.

    ``read_recipe_of(n)`` and ``read_responses_of(n)`` return the local path of event ``n``'s recipe directory and
    responses (or None when the object does not exist): the caller resolves the keys from templates
    (``event_key``), never by listing a prefix. ``job_statuses`` maps an event number to its job status; a failed
    job makes the event failed whatever responses it left.

    Absent events (no recipe) are rebuilt by the engine only under ``weight-is-final`` rows of a run assembled
    self-normalized within strata. Otherwise (``importance_weighted`` Mode 2 bins, parent strata) the run cannot be
    assembled: the absent event numbers are listed in an input error (exit 3) and the operator re-runs those
    deterministic ``sample-events`` jobs (contract question 10).

    Parameters
    ----------
    event_numbers : iterable of int
        The run's event numbers (``cc_event_numbers``).
    first_event_number : int
        The CC event number of offset 0.
    events_per_realization : int
        The events of one realization, ``E``.
    realization_count : int
        The run's realizations, ``R``.
    read_recipe_of : callable
        ``read_recipe_of(n)``: the local recipe directory of event ``n``, or None when it does not exist.
    read_responses_of : callable
        ``read_responses_of(n)``: the local responses of event ``n``, or None when they do not exist.
    job_statuses : mapping, optional
        Event number to job status; a failed job makes the event failed.

    Returns
    -------
    GatheredRun
        The events, the failed and absent event numbers, and the engine's fan-in over them (``table``).

    Raises
    ------
    InputError
        For an unreadable recipe or responses object, or absent events whose weight depends on their own draws.
    """
    from stochastics.recipe.parquet import read_recipe
    from stochastics.responses.parquet import read_responses

    statuses = {int(n): str(s).upper() for n, s in (job_statuses or {}).items()}
    events, failed, absent, unanswered = [], [], [], []
    rules = set()
    for number in event_numbers:
        position = cc_position(number, first_event_number, events_per_realization, realization_count)
        if statuses.get(number) in FAILED_STATUSES:
            failed.append((position.realization_index, position.event_index))
        recipe_path = read_recipe_of(number)
        if recipe_path is None:
            absent.append(number)
            continue
        with reading_input("recipe"):
            recipe = read_recipe(recipe_path)
        cc = (recipe.manifest.configuration or {}).get("cc_event") or {}
        rules.add((cc.get("within_stratum_weights"), cc.get("assembled_normalization")))
        responses_path = read_responses_of(number)
        responses = None
        if responses_path is not None:
            with reading_input("responses"):
                responses = read_responses(responses_path)
        else:
            unanswered.append(number)
        events.append((recipe, responses))
    rebuildable = rules <= {("weight-is-final", "self-normalized-within-stratum")}
    if absent and not rebuildable:
        raise InputError(f"{len(absent)} CC events have no recipe and their weights depend on their own draws "
                         f"(rules {sorted(r for r, _ in rules if r)}): re-run sample-events for event numbers "
                         f"{', '.join(str(n) for n in absent)}.", data_source="recipe")
    return GatheredRun(events, failed, absent, unanswered)
