"""The event-sampler generators of the storm-transposition family of ``sample-events``.

``transposition_generator`` selects how a storm-transposition run is sampled:

- ``fixed-quota`` (the default): a fixed-quota design (``transposition_design``) through
  ``stochastics.recipe.sst.generate_sst_fixed_quota`` (``sample_events``);
- ``iid-events``: the IID event sampler (``stochastics.sampling.events.create_event_sampler``) through
  ``generate_sst_iid``: recipe design ``sst-iid``, weight scope ``iid-event``, every row an independent storm
  occurrence with its full event likelihood ratio;
- ``annual-maxima``: direct annual draws of the same sampler with an annual GEV or POT GPD parent through
  ``generate_sst_annual_maxima``: design ``sst-annual-maxima``, scope ``annual-maximum``, one row per synthetic
  year;
- ``parent-events``: the parent-strata sampler (``stochastics.sampling.parent_strata.create_parent_sampler`` over
  the event sampler and a ``MagnitudeStratification``) through ``generate_sst_parent_events``: design
  ``sst-parametric`` under the declared ``weight_scope`` (``iid-event``, ``annual-maximum``,
  ``fixed-quota-event`` or ``fixed-quota-annual``).

The event sampler is described by ``event_sampler`` (``depth_units``, ``band_ends``, an optional ``parent``
``RainfallParentDefinition.to_dict`` record, ``proposal_probabilities`` and ``minimum_pattern_depth``). Its pair
depths are the whole-block basin-average depths without a parent and the peak depths at the parent's critical
duration with one (``create_event_sampler``). The run's size is exactly one of ``event_count``, its number of
events (synthetic years for annual maxima), and ``synthetic_years``, its synthetic years: the IID scopes
(``iid-events``, ``parent-events`` under ``iid-event``) then lay their events over Poisson years that Stochastics
draws (``generate_sst_iid``/``generate_sst_parent_events`` with ``years``; ``poisson_year_counts``), so the recipe
carries ``year_id`` and ``counts.synthetic_years``, and the annual scopes draw one row per year.

Seeds: with ``master-seed`` Stochastics derives the uniforms from the generator's own streams
(``INDEPENDENT_EVENT_STREAMS``, ``ANNUAL_MAXIMA_STREAMS``, ``PARENT_EVENT_STREAMS``; layout ``engine-single-pass``);
with ``seeds-json`` one CC event is one storm occurrence (one synthetic year), its uniforms from the event seed
(layout ``cc-per-event``), its position the offset ``event_number - first_event_number`` in ``[0, event_count)``.
With ``synthetic_years`` a CC event also carries its position (``cc_event``), which the fan-in
(``assemble-frequency``) reads: under an IID scope the run's Poisson years derive from ``run_seed`` (required), the
run has exactly ``poisson_year_counts(sampler, synthetic_years, run_seed=run_seed).sum()`` CC events (an
``event_count`` cannot be given beside it), and the event's row lies in the year that holds it; under an annual
scope the CC event is synthetic year ``offset`` of ``synthetic_years``.
The fixed-quota parent scopes need equal counts per bin, so they run with ``master-seed`` only; one CC event of the
parent strata is a ``ParametricTranspositionDesign`` carrying the stratification under ``fixed-quota``.

The event-sampler generators write ``PointEstimate`` recipes only: their ``FullUncertainty`` and ``Predictive``
forms and their catalog and rate knowledge uncertainty are not in the engine (``UnsupportedRequestError``).

Every computation is a Stochastics call; this module reads the attributes and routes them.
"""

from __future__ import annotations

from typing import Any

from stochastics_plugin.errors import ConfigurationError, UnsupportedRequestError
from stochastics_plugin.runtime import refusals

__all__ = ["EVENT_SAMPLER_GENERATORS", "EVENT_SAMPLER_ONLY", "FIXED_QUOTA", "FIXED_QUOTA_ONLY", "GENERATORS",
           "cc_event_count", "is_event_sampler", "is_poisson_scope", "precheck", "prepared_sampler", "recipe"]

FIXED_QUOTA = "fixed-quota"
"""The ``transposition_generator`` of the fixed-quota designs (``generate_sst_fixed_quota``)."""

GENERATORS: dict[str, str] = {
    FIXED_QUOTA: "stochastics.recipe.sst.generate_sst_fixed_quota",
    "iid-events": "stochastics.recipe.sst.generate_sst_iid",
    "annual-maxima": "stochastics.recipe.sst.generate_sst_annual_maxima",
    "parent-events": "stochastics.recipe.sst.generate_sst_parent_events",
}
"""Every ``transposition_generator`` and the Stochastics generator it runs."""

EVENT_SAMPLER_GENERATORS: tuple[str, ...] = ("iid-events", "annual-maxima", "parent-events")
"""The generators that run the IID event sampler or the parent-strata sampler."""

EVENT_SAMPLER_ONLY: tuple[str, ...] = ("event_sampler", "event_count", "synthetic_years", "below_threshold",
                                       "parent_strata")
"""Attributes of the event-sampler generators; a fixed-quota or rainfall-frequency payload must not set them."""

FIXED_QUOTA_ONLY: tuple[str, ...] = ("transposition_design", "events_per_stratum", "knowledge_group_count",
                                     "realizations_per_chunk", "minimum_basin_depth", "basin_hit_probability")
"""Fixed-quota attributes an event-sampler payload must not set: the samplers draw a fixed number of events, carry
their own rate and never skip shallow draws."""

PARENT_FIXED_QUOTA_SCOPES: tuple[str, ...] = ("fixed-quota-event", "fixed-quota-annual")
"""The parent-strata weight scopes that need equal counts per bin (whole run only)."""

_STUB_ISSUE = "HYDRO-2311"
"""The issue that delivers the knowledge-uncertainty modes of the event-sampler generators."""


def is_event_sampler(attributes: dict[str, Any]) -> bool:
    """Return whether a storm-transposition payload runs an event-sampler generator.

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Returns
    -------
    bool
        True for ``iid-events``, ``annual-maxima`` and ``parent-events``.
    """
    return attributes["transposition_generator"] in EVENT_SAMPLER_GENERATORS


def is_poisson_scope(attributes: dict[str, Any]) -> bool:
    """Return whether an event-sampler payload draws IID events, whose synthetic years are Poisson.

    The IID scopes are ``iid-events`` and ``parent-events`` under the ``iid-event`` weight scope.

    Parameters
    ----------
    attributes : dict
        The validated attributes of an event-sampler generator.

    Returns
    -------
    bool
        True for the IID scopes.
    """
    generator = attributes["transposition_generator"]
    return generator == "iid-events" or (generator == "parent-events"
                                         and attributes["parent_strata"]["weight_scope"] == "iid-event")


def _given(attributes: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    """The attributes among ``names`` the payload set to a value other than the schema default."""
    from stochastics_plugin.actions._mode2 import set_attributes

    return set_attributes(attributes, names)


def _parent(attributes: dict[str, Any]) -> Any:
    """Return the ``RainfallParentDefinition`` of ``event_sampler.parent``, or None without one."""
    from stochastics.sampling.parent import RainfallParentDefinition

    record = attributes["event_sampler"].get("parent")
    if record is None:
        return None
    with refusals("event_sampler.parent"):
        return RainfallParentDefinition.from_dict(dict(record))


def _magnitude(attributes: dict[str, Any]) -> Any:
    """Return the ``MagnitudeStratification`` of ``parent_strata.magnitude``."""
    from stochastics.sampling.stratify import MagnitudeStratification

    with refusals("parent_strata.magnitude"):
        return MagnitudeStratification.from_dict(dict(attributes["parent_strata"]["magnitude"]))


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse, before any input is fetched, what the storm-transposition generators cannot serve (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated storm-transposition attributes, defaults included.

    Raises
    ------
    UnsupportedRequestError
        For an event-sampler generator in ``FullUncertainty`` or ``Predictive`` or with ``catalog_uncertainty``.
    ConfigurationError
        For attributes of another generator, a parent the generator needs and lacks, an attribute that does not
        apply, a fixed-quota parent scope with ``seeds-json``, a record ``from_dict`` refuses, or a CC event
        outside the run.
    """
    generator = attributes["transposition_generator"]
    if generator == FIXED_QUOTA:
        given = _given(attributes, EVENT_SAMPLER_ONLY)
        if given:
            raise ConfigurationError(f"{', '.join(given)} belong to the event-sampler generators "
                                     f"({', '.join(EVENT_SAMPLER_GENERATORS)}); transposition_generator is "
                                     f"{FIXED_QUOTA!r}.")
        return
    mode = attributes["uncertainty_mode"]
    if mode != "PointEstimate" or attributes["catalog_uncertainty"] != "none":
        raise UnsupportedRequestError(
            f"transposition_generator {generator!r} writes PointEstimate recipes without catalog uncertainty; got "
            f"uncertainty_mode {mode!r} and catalog_uncertainty {attributes['catalog_uncertainty']!r}.",
            issue=_STUB_ISSUE, missing=f"the knowledge-uncertainty modes of {GENERATORS[generator]}")
    given = _given(attributes, FIXED_QUOTA_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to transposition_generator {FIXED_QUOTA!r}; "
                                 f"transposition_generator is {generator!r}.")
    if "below_threshold" in attributes and generator == "iid-events":
        raise ConfigurationError("below_threshold is the annual lower-tail policy of annual-maxima and "
                                 "parent-events; transposition_generator is 'iid-events'.")
    if "parent_strata" in attributes and generator != "parent-events":
        raise ConfigurationError(f"parent_strata belongs to transposition_generator 'parent-events'; "
                                 f"transposition_generator is {generator!r}.")
    parent = _parent(attributes)
    if parent is None and generator != "iid-events":
        raise ConfigurationError(f"transposition_generator {generator!r} draws parent magnitudes: event_sampler "
                                 "needs a parent (a RainfallParentDefinition record).")
    if generator == "parent-events":
        _magnitude(attributes)
        strata = attributes["parent_strata"]
        if strata["weight_scope"] in PARENT_FIXED_QUOTA_SCOPES and "proposal_probabilities" in strata:
            raise ConfigurationError("parent_strata.proposal_probabilities are IID parent-bin proposals; a "
                                     f"fixed-quota scope ({strata['weight_scope']}) takes none.")
    sized = [name for name in ("event_count", "synthetic_years") if name in attributes]
    if len(sized) != 1:
        raise ConfigurationError(f"transposition_generator {generator!r} takes exactly one of event_count and "
                                 f"synthetic_years; got {', '.join(sized) or 'neither'}.")
    years = "synthetic_years" in attributes
    if years and generator == "parent-events" and attributes["parent_strata"]["weight_scope"] in \
            PARENT_FIXED_QUOTA_SCOPES:
        raise ConfigurationError(f"parent_strata.weight_scope {attributes['parent_strata']['weight_scope']!r} draws "
                                 "equal counts per bin: give event_count, a multiple of the bin count.")
    if attributes["seed_source"] == "seeds-json":
        from stochastics_plugin.cc_runs import cc_position

        if is_poisson_scope(attributes) and years:
            if "run_seed" not in attributes:
                raise ConfigurationError("The Poisson years of a cloud-compute run of IID events derive from run_seed, "
                                         "one seed shared by every CC event of the run; give run_seed.")
        elif "run_seed" in attributes:
            raise ConfigurationError("run_seed draws the Poisson years of a cloud-compute run of IID events "
                                     "(synthetic_years); transposition_generator "
                                     f"{generator!r} with {sized[0]} has none.")
        if generator == "parent-events" and attributes["parent_strata"]["weight_scope"] in PARENT_FIXED_QUOTA_SCOPES:
            raise ConfigurationError(
                f"parent_strata.weight_scope {attributes['parent_strata']['weight_scope']!r} needs equal counts per "
                "bin, so it runs with seed_source 'master-seed' only; one CC event of the parent strata is a "
                "ParametricTranspositionDesign carrying the magnitude stratification under transposition_generator "
                f"{FIXED_QUOTA!r}.")
        if not (years and is_poisson_scope(attributes)):
            # The Poisson total of an IID run is known once the sampler is prepared (cc_event_count).
            cc_position(int(attributes["event_number"]), int(attributes["first_event_number"]),
                        int(attributes["event_count" if not years else "synthetic_years"]), 1)


def _sampler(attributes: dict[str, Any], kernels: Any) -> Any:
    """Prepare the IID event sampler ``event_sampler`` describes (``create_event_sampler``)."""
    from stochastics.sampling.events import create_event_sampler

    spec = attributes["event_sampler"]
    parent = _parent(attributes)
    proposal = spec.get("proposal_probabilities")
    with refusals("the event sampler"):
        return create_event_sampler(
            kernels, depth_units=spec["depth_units"],
            critical_duration_hours=None if parent is None else parent.critical_duration_hours,
            band_probability_ends=[float(x) for x in spec["band_ends"]], parent=parent,
            proposal_probabilities=None if proposal is None else [float(p) for p in proposal],
            minimum_pattern_depth=float(spec.get("minimum_pattern_depth", 0.0)))


def prepared_sampler(attributes: dict[str, Any], kernels: Any) -> Any:
    """Prepare the sampler the generator runs: the IID event sampler, or the parent-strata sampler over it.

    Parameters
    ----------
    attributes : dict
        The validated attributes (``event_sampler`` and, for ``parent-events``, ``parent_strata``).
    kernels : stochastics.transposition.kernels.ResponseKernels
        The prepared kernels of the binding.

    Returns
    -------
    stochastics.sampling.events.SstEventSampler or stochastics.sampling.parent_strata.SstParentSampler
        The sampler.

    Raises
    ------
    ConfigurationError
        When the engine refuses the sampler, the parent or the stratification (exit 2).
    """
    sampler = _sampler(attributes, kernels)
    if attributes["transposition_generator"] != "parent-events":
        return sampler
    from stochastics.sampling.parent_strata import create_parent_sampler

    strata = attributes["parent_strata"]
    with refusals("the parent-strata sampler"):
        return create_parent_sampler(sampler, _magnitude(attributes),
                                     pattern_depth_exponent=float(strata.get("pattern_depth_exponent", 0.0)))


def cc_event_count(attributes: dict[str, Any], sampler: Any) -> int:
    """Return the CC events of an event-sampler run: its event count, or the Poisson total of its synthetic years.

    Parameters
    ----------
    attributes : dict
        The validated attributes.
    sampler : Any
        The prepared sampler (``prepared_sampler``).

    Returns
    -------
    int
        ``event_count``; ``synthetic_years`` for an annual scope; for an IID scope with ``synthetic_years``
        ``poisson_year_counts(sampler, synthetic_years, run_seed=run_seed).sum()``.

    Raises
    ------
    ConfigurationError
        When the engine refuses the year counts (exit 2).
    """
    if "event_count" in attributes:
        return int(attributes["event_count"])
    years = int(attributes["synthetic_years"])
    if not is_poisson_scope(attributes):
        return years
    from stochastics.recipe.sst import poisson_year_counts

    with refusals("the Poisson year counts"):
        return int(poisson_year_counts(sampler, years, run_seed=int(attributes["run_seed"])).sum())


def recipe(attributes: dict[str, Any], sampler: Any, grid: Any, seeds: dict[str, Any]) -> Any:
    """Generate the recipe of an event-sampler generator.

    Parameters
    ----------
    attributes : dict
        The validated attributes (``transposition_generator``, ``event_sampler``, ``event_count`` or
        ``synthetic_years``, ``below_threshold``, ``parent_strata``).
    sampler : Any
        The prepared sampler (``prepared_sampler``).
    grid : stochastics.recipe.GridDeclaration
        The model grid.
    seeds : dict
        ``{"master_seed": int}`` for the whole run, or ``{"cc_seeds": CloudComputeSeeds}`` (with ``"cc_event"``
        under ``synthetic_years``) for one CC event.

    Returns
    -------
    stochastics.recipe.model.Recipe
        The ``PointEstimate`` recipe of the run or of the CC event.

    Raises
    ------
    ConfigurationError
        When the engine refuses the sampler, the parent, the stratification or the generation (exit 2).
    """
    from stochastics.recipe import sst

    generator = attributes["transposition_generator"]
    poisson = is_poisson_scope(attributes)
    count: dict[str, int] = {}
    if "synthetic_years" in attributes and poisson:
        count = {"years": int(attributes["synthetic_years"])}
    elif "cc_seeds" not in seeds:
        size = int(attributes["event_count" if "event_count" in attributes else "synthetic_years"])
        count = {"events" if poisson or generator == "parent-events" else "years": size}
    with refusals(f"the {generator} generation"):
        if generator == "iid-events":
            return sst.generate_sst_iid(sampler, grid=grid, **seeds, **count)
        if generator == "annual-maxima":
            return sst.generate_sst_annual_maxima(sampler, below_threshold=attributes["below_threshold"], grid=grid,
                                                  **seeds, **count)
        strata = attributes["parent_strata"]
        proposal = strata.get("proposal_probabilities")
        return sst.generate_sst_parent_events(
            sampler, weight_scope=strata["weight_scope"], grid=grid,
            proposal_probabilities=None if proposal is None else [float(p) for p in proposal],
            below_threshold=attributes.get("below_threshold", "zero-event"), **seeds, **count)
