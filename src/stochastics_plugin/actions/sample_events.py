"""``sample-events``: make every sampling decision of a run and write the event recipe.

The families (``recipe_design_family``), one entry each of ``FAMILIES``:

- ``storm-transposition``: the binding of ``stochastics_plugin.actions._engine`` (or ``load_prepared`` of the prepare
  action's cache over the same binding) and ``GridDeclaration``, then the generator ``transposition_generator``
  selects (``stochastics_plugin.actions._sst_events``, ``docs/design/storm-transposition-input-contract.md``):
  ``fixed-quota`` (the default) runs ``TranspositionSamplingDesign.from_dict`` with ``StormCatalogSource`` for the
  year-block catalog bootstrap through ``stochastics.recipe.sst.generate_sst_fixed_quota``, and ``iid-events``,
  ``annual-maxima`` and ``parent-events`` run the IID event sampler or the parent-strata sampler through
  ``generate_sst_iid``, ``generate_sst_annual_maxima`` and ``generate_sst_parent_events``; for the optional
  event-manifest output (fixed-quota designs) ``stochastics.recipe.views.to_event_manifest`` with
  ``stochastics.archive.manifest.write_event_manifest``;
- ``rainfall-frequency`` (Mode 2): ``stochastics_plugin.actions._mode2`` (the Mode 2 input contract,
  ``docs/design/mode2-input-contract.md``) and ``stochastics.recipe.rainfall.generate_rainfall_frequency``;
- ``volume-frequency`` (Mode 1): ``stochastics_plugin.actions._mode1`` (``docs/design/mode1-input-contract.md``) and
  ``stochastics.recipe.volume.generate_volume_frequency``;
- ``chain-continuous`` and ``chain-inflow-events``: ``stochastics_plugin.actions._chains``
  (``docs/design/chain-input-contract.md``) and ``stochastics.recipe.chain_drivers.generate_continuous_met`` or
  ``generate_inflow_record_events`` over the ``record`` input.

Both frequency families take secondary sources (``secondaries``; ``stochastics_plugin.actions._secondaries``,
``docs/design/secondaries-input-contract.md``): their decisions join the primary recipe through
``stochastics.recipe.secondaries.add_secondaries``. A further family is one more ``FAMILIES`` entry with its
precheck and generator, and one more value of the schema's ``recipe_design_family``.

The recipe is written with ``stochastics.recipe.parquet.write_recipe``.

Seeds (``seed_source``):

- ``master-seed``: one job decides the whole run from ``master_seed`` (layouts ``engine-single-pass`` for
  ``PointEstimate`` and ``Predictive``, ``engine-full-uncertainty`` for ``FullUncertainty``);
- ``seeds-json``: one job per CC event decides that event's one recipe row (layout ``cc-per-event``, split design
  §9.3): the event's seeds from ``seeds.json`` (``CloudComputeSeeds.from_seed_set``), its position from the offset
  ``event_number - first_event_number`` (``stochastics_plugin.cc_runs``), the run's ``run_seed`` attribute, and
  the generator's ``cc_seeds``/``cc_event``. ``PointEstimate``, or ``FullUncertainty`` with the event's realization
  of ``realization_count``; ``Predictive`` is whole-run only. The recipe key carries the event number
  (``recipes/<run>/events/{ENV::CC_EVENT_NUMBER}/``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from stochastics_plugin.actions import _chains, _mode1, _mode2, _secondaries, _sst_events
from stochastics_plugin.actions._engine import bind_geometry, design_sub_basins, storm_dates
from stochastics_plugin.cc_runs import cc_position, check_run_alignment, read_cc_seeds
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["FAMILIES", "SPEC", "Family", "precheck", "run"]


def _kernels(context: ActionContext, binding: Any, sub_basins: list[Any] | None = None) -> Any:
    """Restore the prepare action's cache when it is given, else prepare the kernels here (with ``sub_basins``)."""
    from stochastics.transposition.kernels import ResponseKernels
    from stochastics.transposition.prepared import load_prepared

    prepared = context.optional_input("prepared")
    if prepared is not None:
        with reading_input("prepared"):
            kernels, _ = load_prepared(prepared, binding.catalog, binding.watershed, binding.region, sub_basins)
        return kernels
    with refusals("the kernel preparation"):
        return ResponseKernels(binding.catalog, binding.watershed, binding.region, sub_basins).prepare()


def _design(attributes: dict[str, Any]) -> Any:
    from stochastics.transposition.designs import TranspositionSamplingDesign

    with refusals("the transposition design"):
        return TranspositionSamplingDesign.from_dict(attributes["transposition_design"])


def _reads_realization_seed(attributes: dict[str, Any]) -> bool:
    """Whether a storm-transposition CC event draws from its realization seed: a FullUncertainty run with a
    knowledge-uncertainty source (the year-block catalog bootstrap). Without one the realizations differ only in
    their aleatory draws, which come from the event seed."""
    return attributes["uncertainty_mode"] == "FullUncertainty" and attributes["catalog_uncertainty"] != "none"


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse, before any input is fetched, what the families and seed sources cannot serve (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a request the action refuses (exit 2); a stub is an ``UnsupportedRequestError``.
    """
    mode, per_event = attributes["uncertainty_mode"], attributes["seed_source"] == "seeds-json"
    if per_event and mode == "Predictive":
        raise ConfigurationError("uncertainty_mode 'Predictive' draws one knowledge value per event of one whole-run "
                                 "recipe; it runs with seed_source 'master-seed' only.")
    if mode != "FullUncertainty" and int(attributes["realization_count"]) != 1:
        raise ConfigurationError(f"A {mode} run holds one realization; realization_count is "
                                 f"{attributes['realization_count']}.")
    if not per_event:
        stray = [name for name in ("run_seed", "seed_generator_events_per_realization") if name in attributes]
        if stray:
            raise ConfigurationError(f"{', '.join(stray)} belong to seed_source 'seeds-json'.")
    family = attributes["recipe_design_family"]
    owned = _mode2.set_attributes(attributes, tuple(FAMILY_ATTRIBUTES))
    foreign = [name for name in owned if family not in FAMILY_ATTRIBUTES[name]]
    if foreign:
        owners = sorted({f for name in foreign for f in FAMILY_ATTRIBUTES[name]})
        raise ConfigurationError(f"{', '.join(foreign)} belong to {', '.join(owners)}; recipe_design_family is "
                                 f"{family!r}.")
    FAMILIES[family].precheck(attributes)
    _secondaries.precheck(attributes)


def _precheck_storm_transposition(attributes: dict[str, Any]) -> None:
    """The storm-transposition rows of the precheck: the family's own attributes, then the generator's."""
    given = _mode2.set_attributes(attributes, _mode2.MODE2_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to the rainfall-frequency family.")
    _sst_events.precheck(attributes)
    if _sst_events.is_event_sampler(attributes):
        return
    if attributes["seed_source"] == "seeds-json" and _reads_realization_seed(attributes):
        # The stratum count, hence E, is known only once the design is prepared; the run's numbering is not.
        check_run_alignment(int(attributes["event_number"]), int(attributes["first_event_number"]))
    _design(attributes)


def _grid(attributes: dict[str, Any]) -> Any:
    """The model grid of a storm-transposition run (``GridDeclaration``)."""
    from stochastics.recipe import GridDeclaration

    a = attributes
    with refusals("the model grid"):
        return GridDeclaration(float(a["time_step_hours"]), int(a["window_steps"]), float(a["critical_duration_hours"]),
                               antecedent_offset_steps=int(a["antecedent_offset_steps"]), unit_system=a["unit_system"])


def _storm_transposition(context: ActionContext) -> tuple[Any, Any]:
    """Generate the storm-transposition recipe of the selected generator; return it with the binding."""
    declared = [name for name in _mode2.MODE2_INPUTS if name in context.inputs]
    if declared:
        raise ConfigurationError(f"Inputs {', '.join(declared)} belong to the rainfall-frequency family.",
                                 data_source=declared[0])
    if _sst_events.is_event_sampler(context.attributes):
        return _event_sampler(context)
    return _fixed_quota(context)


def _event_sampler(context: ActionContext) -> tuple[Any, Any]:
    """Generate the recipe of an event-sampler generator (``_sst_events.recipe``); return it with the binding."""
    a = context.attributes
    if context.has_output("event_manifest"):
        raise ConfigurationError(f"transposition_generator {a['transposition_generator']!r} has no event-manifest "
                                 "view: the view is the event list of the fixed-quota designs, and the recipe is "
                                 "the event record.", data_source="event_manifest")
    binding = bind_geometry(context)
    kernels = _kernels(context, binding)
    sampler = _sst_events.prepared_sampler(a, kernels)
    if a["seed_source"] == "seeds-json":
        position = cc_position(int(a["event_number"]), int(a["first_event_number"]),
                               _sst_events.cc_event_count(a, sampler), 1)
        seeds, event = read_cc_seeds(context, position, a.get("run_seed"), realization_seed_used=False)
        options: dict[str, Any] = {"cc_seeds": seeds}
        if "synthetic_years" in a:
            # The CC event's place in its run of synthetic years, which the fan-in reads.
            options["cc_event"] = event
    else:
        options = {"master_seed": int(a["master_seed"])}
    return _sst_events.recipe(a, sampler, _grid(a), options), binding


def _fixed_quota(context: ActionContext) -> tuple[Any, Any]:
    """Generate the recipe of a fixed-quota design (``generate_sst_fixed_quota``); return it with the binding."""
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.recipe.sst import generate_sst_fixed_quota

    a = context.attributes
    design = _design(a)
    binding = bind_geometry(context)
    kernels = _kernels(context, binding, design_sub_basins(binding, design))
    options: dict[str, Any] = {}
    if a["seed_source"] == "seeds-json":
        from stochastics.recipe.sst import fixed_quota_events_per_realization

        # The prepared design's strata times the quota, as the generator prepares its own copy.
        with refusals("the transposition design"):
            events = fixed_quota_events_per_realization(design, binding.catalog, kernels,
                                                        int(a["events_per_stratum"]))
        position = cc_position(int(a["event_number"]), int(a["first_event_number"]), events,
                               int(a["realization_count"]))
        seeds, event = read_cc_seeds(context, position, a.get("run_seed"),
                                     realization_seed_used=_reads_realization_seed(a))
        options.update({"cc_seeds": seeds, "cc_event": event, "realizations": 1})
    else:
        options.update({"master_seed": int(a["master_seed"]), "realizations": int(a["realization_count"])})
    grid = _grid(a)
    with refusals("the transposition design or run configuration"):
        if a["catalog_uncertainty"] == "year-block-bootstrap":
            options["catalog_uncertainty"] = StormCatalogSource()
        if "knowledge_group_count" in a:
            options["knowledge_groups"] = int(a["knowledge_group_count"])
        if "realizations_per_chunk" in a:
            options["realizations_per_chunk"] = int(a["realizations_per_chunk"])
        recipe = generate_sst_fixed_quota(
            design, binding.catalog, kernels, grid=grid, events_per_stratum=int(a["events_per_stratum"]),
            mode=a["uncertainty_mode"], minimum_basin_depth=float(a["minimum_basin_depth"]),
            basin_hit_probability=float(a["basin_hit_probability"]), **options)
    return recipe, binding


def _check_inputs(context: ActionContext) -> None:
    """Refuse an input of another family among the inputs the newer families introduced."""
    family = context.attributes["recipe_design_family"]
    foreign = [name for name, owners in FAMILY_INPUTS.items() if name in context.inputs and family not in owners]
    if foreign:
        owners = sorted({f for name in foreign for f in FAMILY_INPUTS[name]})
        raise ConfigurationError(f"Inputs {', '.join(foreign)} belong to {', '.join(owners)}; recipe_design_family "
                                 f"is {family!r}.", data_source=foreign[0])


def run(context: ActionContext) -> None:
    """Generate the recipe (and the event-manifest views) of the configured run or CC event.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: the family's inputs and the ``recipe`` output.
    """
    from stochastics.recipe.parquet import write_recipe

    a = context.attributes
    precheck(a)
    _check_inputs(context)
    recipe, binding = FAMILIES[a["recipe_design_family"]].generate(context)
    if a["recipe_design_family"] in _FREQUENCY_FAMILIES:
        recipe = _secondaries.apply(context, recipe)
    with refusals("writing the recipe"):
        manifest = write_recipe(context.output("recipe"), recipe)
    counts = recipe.manifest.counts
    if binding is not None:
        context.summary.update(binding.summary())
    context.summary.update({"recipe_design": recipe.manifest.design, "uncertainty_mode": recipe.manifest.mode,
                            "stream_layout": recipe.manifest.seeds.stream_layout,
                            "realizations": counts.realizations,
                            "events_per_realization": counts.events_per_realization,
                            "recipe_fingerprint": manifest.fingerprint})
    cc = recipe.manifest.configuration.get("cc_event")
    if cc is not None:
        context.summary["cc_event"] = {key: cc.get(key) for key in (
            "event_index", "event_count", "realization_index", "realization_count", "run_seed", "stratum",
            "strata", "within_stratum_weights", "assembled_normalization")}
    if context.has_output("event_manifest"):
        from stochastics.archive.manifest import write_event_manifest
        from stochastics.recipe.views import to_event_manifest

        directory = context.output("event_manifest")
        dates = storm_dates(binding.catalog)
        with refusals("the event-manifest view"):
            for realization in range(counts.realizations):
                table, metadata = to_event_manifest(recipe, storm_dates=dates,
                                                    grid_columns=binding.catalog.grid.columns,
                                                    realization=realization)
                write_event_manifest(directory / f"realization-{realization}", table, metadata)


def _rainfall_frequency(context: ActionContext) -> tuple[Any, None]:
    """Generate the Mode 2 recipe (``_mode2.run``); a rainfall-frequency run binds no catalog."""
    return _mode2.run(context), None


def _volume_frequency(context: ActionContext) -> tuple[Any, None]:
    """Generate the Mode 1 recipe (``_mode1.run``); a volume-frequency run binds no catalog."""
    return _mode1.run(context), None


def _chain(context: ActionContext) -> tuple[Any, None]:
    """Generate a chain recipe (``_chains.run``); a chain run binds no catalog."""
    return _chains.run(context), None


@dataclass(frozen=True)
class Family:
    """One ``recipe_design_family`` of ``sample-events``.

    Parameters
    ----------
    precheck : callable
        ``precheck(attributes)``: the family's refusals before any input is fetched (exit 2).
    generate : callable
        ``generate(context) -> (recipe, binding or None)``: the recipe of the run or of the CC event, with the
        catalog binding whose identity the summary records.
    """

    precheck: Callable[[dict[str, Any]], None]
    generate: Callable[[ActionContext], tuple[Any, Any]]


FAMILIES: dict[str, Family] = {
    "storm-transposition": Family(_precheck_storm_transposition, _storm_transposition),
    "rainfall-frequency": Family(_mode2.precheck, _rainfall_frequency),
    "volume-frequency": Family(_mode1.precheck, _volume_frequency),
    "chain-continuous": Family(_chains.precheck, _chain),
    "chain-inflow-events": Family(_chains.precheck, _chain),
}
"""Every ``recipe_design_family``: its precheck and its generator (the schema's enum lists the same names)."""

_FREQUENCY_FAMILIES = ("rainfall-frequency", "volume-frequency")
"""The families whose recipes take secondary sources."""

FAMILY_ATTRIBUTES: dict[str, tuple[str, ...]] = {
    **{name: _chains.CHAIN_FAMILIES for name in _chains.CHAIN_ATTRIBUTES},
    "primary_source": ("volume-frequency",),
    **{name: _FREQUENCY_FAMILIES for name in _secondaries.SECONDARY_ATTRIBUTES},
}
"""The attributes of the volume-frequency, chain and secondary contracts, with the families that take them (the
older families refuse their own foreign attributes in their prechecks)."""

FAMILY_INPUTS: dict[str, tuple[str, ...]] = {
    "hydrograph_patterns": ("volume-frequency",),
    "record": _chains.CHAIN_FAMILIES,
    **{name: _FREQUENCY_FAMILIES for name in _secondaries.SECONDARY_INPUTS},
}
"""The inputs of the volume-frequency, chain and secondary contracts, with the families that take them."""


SPEC = ActionSpec("sample-events", "Generate the event recipe of a storm-transposition, rainfall-frequency, "
                  "volume-frequency or date-index chain run.", run, precheck)
