"""``sample-events``: make every sampling decision of a run and write the event recipe.

The families (``recipe_design_family``), one entry each of ``FAMILIES``:

- ``storm-transposition``: the binding of ``stochastics_plugin.actions._engine`` (or ``load_prepared`` of the prepare
  action's cache over the same binding) and ``GridDeclaration``, then the generator ``transposition_generator``
  selects (``stochastics_plugin.actions._sst_events``, ``docs/design/storm-transposition-input-contract.md``):
  ``fixed-quota`` (the default) runs ``TranspositionSamplingDesign.from_dict`` with ``StormCatalogSource`` for the
  year-block catalog bootstrap through ``stochastics.recipe.sst.generate_sst_fixed_quota``, and ``iid-events``,
  ``annual-maxima`` and ``parent-events`` run the IID event sampler or the parent-strata sampler through
  ``generate_sst_iid``, ``generate_sst_annual_maxima`` and ``generate_sst_parent_events``, and ``parametric``
  resolves a parent (``stochastics.recipe.study.resolve_parent``) and lays the ``ParametricTranspositionDesign`` of it
  over annual strata or Poisson synthetic years (``stochastics_plugin.actions._parametric``); for the optional
  event-manifest output (fixed-quota designs) ``stochastics.recipe.views.to_event_manifest`` with
  ``stochastics.gridded.manifest.write_event_manifest``;
- ``rainfall-frequency`` (Mode 2): ``stochastics_plugin.actions._mode2`` (the Mode 2 input contract,
  ``docs/design/mode2-input-contract.md``) and ``stochastics.recipe.rainfall.generate_rainfall_frequency``;
- ``volume-frequency`` (Mode 1): ``stochastics_plugin.actions._mode1`` (``docs/design/mode1-input-contract.md``) and
  ``stochastics.recipe.volume.generate_volume_frequency``;
- ``chain-continuous`` and ``chain-inflow-events``: ``stochastics_plugin.actions._chains``
  (``docs/design/chain-input-contract.md``) and ``stochastics.recipe.chain_drivers.generate_continuous_met`` or
  ``generate_inflow_record_events`` over the ``record`` input.

Both frequency families take secondary sources (``secondaries``; ``stochastics_plugin.actions._secondaries``,
``docs/design/secondaries-input-contract.md``): their decisions join the primary recipe through
``stochastics.recipe.secondaries.add_secondaries``. A recipe laid over synthetic years takes fragility structures
(``fragility``, the optional ``fragility_curves`` input; ``stochastics_plugin.actions._fragility``): each
structure's per-year capacity uniforms join the recipe through ``stochastics.recipe.fragility.add_fragility``. A
further family is one more ``FAMILIES`` entry with its precheck and generator, and one more value of the schema's
``recipe_design_family``.

The recipe is written with ``stochastics.recipe.parquet.write_recipe``.

One job decides the whole run from ``master_seed`` (layouts ``stochastics-single-pass-v1`` for ``PointEstimate`` and
``Predictive``, ``stochastics-full-uncertainty-v1`` for ``FullUncertainty``), whatever runs it next. A cloud-compute run
decides once and fans out: this action is its planner, and the optional ``recipe_slices`` output cuts the recipe into
per-block slice files (``stochastics.recipe.slices.write_slices``: ``events_per_slice`` rows each, jobs of
``rows_per_job`` rows, job 0 numbered ``first_event_number``), which its ``export-event`` jobs read one at a time;
``assemble-frequency`` joins every job's responses with this recipe. No other job draws, so the run is the whole run
bit for bit. A single-pass plan of more than ``stochastics.recipe.slices.PLANNER_ROW_LIMIT`` rows is written only cut
into whole-strata chunks (``strata_per_chunk``).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from stochastics_plugin.actions import (
    _chains,
    _fragility,
    _mode1,
    _mode2,
    _parametric,
    _secondaries,
    _single_quantile,
    _sst_events,
    _study_recipe,
)
from stochastics_plugin.actions._engine import bind_geometry, design_sub_basins, storm_dates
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

    with refusals("the transposition design", parsing=True):
        return TranspositionSamplingDesign.from_dict(attributes["transposition_design"])


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse, before any input is fetched, what the families cannot serve (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a request the action refuses (exit 2); a stub is an ``UnsupportedRequestError``.
    """
    mode = attributes["uncertainty_mode"]
    if mode != "FullUncertainty" and int(attributes["realization_count"]) != 1:
        raise ConfigurationError(f"A {mode} run holds one realization; realization_count is "
                                 f"{attributes['realization_count']}.")
    if "strata_per_chunk" in attributes and mode == "FullUncertainty":
        raise ConfigurationError("strata_per_chunk cuts a single-pass recipe; a FullUncertainty recipe is cut into "
                                 "whole realizations (realizations_per_chunk).")
    family = attributes["recipe_design_family"]
    owned = _mode2.set_attributes(attributes, tuple(FAMILY_ATTRIBUTES))
    foreign = [name for name in owned if family not in FAMILY_ATTRIBUTES[name]]
    if foreign:
        owners = sorted({f for name in foreign for f in FAMILY_ATTRIBUTES[name]})
        raise ConfigurationError(f"{', '.join(foreign)} belong to {', '.join(owners)}; recipe_design_family is "
                                 f"{family!r}.")
    FAMILIES[family].precheck(attributes)
    _secondaries.precheck(attributes)
    _fragility.precheck(attributes)


def _precheck_storm_transposition(attributes: dict[str, Any]) -> None:
    """The storm-transposition rows of the precheck: the family's own attributes, then the generator's."""
    given = _mode2.set_attributes(attributes, _mode2.MODE2_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to the rainfall-frequency family.")
    generator = attributes["transposition_generator"]
    study = generator == _study_recipe.STUDY_GENERATOR
    given = [name for name in _study_recipe.STUDY_ATTRIBUTES
             if name in _mode2.set_attributes(attributes, _study_recipe.STUDY_ATTRIBUTES)]
    if not study and given:
        raise ConfigurationError(f"{', '.join(given)} belong to transposition_generator "
                                 f"{_study_recipe.STUDY_GENERATOR!r}; transposition_generator is {generator!r}.")
    if study:
        _study_recipe.precheck(attributes)
        return
    parametric = generator == _parametric.PARAMETRIC_GENERATOR
    if not parametric and _parametric.PARAMETRIC_ATTRIBUTE in attributes:
        raise ConfigurationError(f"{_parametric.PARAMETRIC_ATTRIBUTE} belongs to transposition_generator "
                                 f"{_parametric.PARAMETRIC_GENERATOR!r}; transposition_generator is "
                                 f"{attributes['transposition_generator']!r}.")
    if parametric:
        _parametric.precheck(attributes)
        return
    _sst_events.precheck(attributes)
    if _sst_events.is_event_sampler(attributes):
        return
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
    study_io = [name for name in (_study_recipe.BUNDLE_INPUT, _study_recipe.INDEX_INPUT, _study_recipe.STATE_INPUT)
                if name in context.inputs]
    study_io += [name for name in (_study_recipe.ROUTED_OUTPUT,) if context.has_output(name)]
    if context.attributes["transposition_generator"] == _study_recipe.STUDY_GENERATOR:
        return _study_recipe.generate(context)
    if study_io:
        raise ConfigurationError(f"{', '.join(study_io)} belong to transposition_generator "
                                 f"{_study_recipe.STUDY_GENERATOR!r}.", data_source=study_io[0])
    if context.attributes["transposition_generator"] == _parametric.PARAMETRIC_GENERATOR:
        return _parametric_run(context)
    foreign = [name for name in (_parametric.SITE_MAXIMA_INPUT,) if name in context.inputs]
    foreign += [name for name in (_parametric.CURVES_OUTPUT, _parametric.PARENT_OUTPUT) if context.has_output(name)]
    if foreign:
        raise ConfigurationError(f"{', '.join(foreign)} belong to transposition_generator "
                                 f"{_parametric.PARAMETRIC_GENERATOR!r}.", data_source=foreign[0])
    if _sst_events.is_event_sampler(context.attributes):
        return _event_sampler(context)
    return _fixed_quota(context)


def _parametric_run(context: ActionContext) -> tuple[Any, Any]:
    """Generate the recipe of the parametric generator (``_parametric.generate``); return it with the binding."""
    binding = bind_geometry(context)
    kernels = _kernels(context, binding, [binding.watershed])
    return _parametric.generate(context, binding, kernels, _grid(context.attributes)), binding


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
    return _sst_events.recipe(a, sampler, _grid(a), int(a["master_seed"])), binding


def _fixed_quota(context: ActionContext) -> tuple[Any, Any]:
    """Generate the recipe of a fixed-quota design (``generate_sst_fixed_quota``); return it with the binding."""
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.recipe.sst import generate_sst_fixed_quota

    a = context.attributes
    design = _design(a)
    binding = bind_geometry(context)
    kernels = _kernels(context, binding, design_sub_basins(binding, design))
    options: dict[str, Any] = {"master_seed": int(a["master_seed"]), "realizations": int(a["realization_count"])}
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


def _check_plan(attributes: dict[str, Any], recipe: Any) -> Any:
    """Cut a single-pass recipe into whole-strata chunks when asked, and refuse an oversized single chunk."""
    from stochastics.recipe.slices import check_plan_size

    with refusals("the recipe chunking"):
        if "strata_per_chunk" in attributes:
            recipe = recipe.rechunk(strata_per_chunk=int(attributes["strata_per_chunk"]))
        counts = recipe.manifest.counts
        check_plan_size(counts.realizations * counts.events_per_realization, recipe.manifest.mode,
                        chunked=len(recipe.chunks) > 1)
    return recipe


def _write_slices(context: ActionContext, recipe: Any) -> None:
    """Write the ``recipe_slices`` output and record its job layout in the summary."""
    from stochastics.recipe.slices import write_slices

    a = context.attributes
    options: dict[str, Any] = {"first_job_number": int(a["first_event_number"])}
    if "events_per_slice" in a:
        options["events_per_slice"] = int(a["events_per_slice"])
    if "rows_per_job" in a:
        options["rows_per_job"] = int(a["rows_per_job"])
    with refusals("the recipe slices"):
        index = write_slices(recipe, context.output("recipe_slices"), **options)
    context.summary["recipe_slices"] = {
        "jobs": index.jobs, "rows_per_job": index.rows_per_job, "events_per_slice": index.events_per_slice,
        "slices": len(index.slices), "first_job_number": index.first_job_number, "routed": index.routed,
        "index_fingerprint": index.fingerprint}
    if context.has_output("seeds_json"):
        from stochastics.sampling.jobs import JobAssignments

        with refusals("the fixed-plan job assignments"):
            jobs = JobAssignments.from_recipe(recipe, index)
            jobs.write(context.output("seeds_json"))
        context.summary["job_assignments_identity"] = jobs.identity


def run(context: ActionContext) -> None:
    """Generate the recipe (and the event-manifest views and the slices) of the configured run.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: the family's inputs, the ``recipe`` output and the optional
        ``event_manifest`` and ``recipe_slices`` outputs.
    """
    from stochastics.recipe.parquet import write_recipe

    a = context.attributes
    precheck(a)
    _check_inputs(context)
    if context.has_output("seeds_json") and not context.has_output("recipe_slices"):
        raise ConfigurationError("seeds_json requires recipe_slices and a fixed sampling plan.")
    slicing = [name for name in ("events_per_slice", "rows_per_job") if name in a]
    if slicing and not context.has_output("recipe_slices"):
        raise ConfigurationError(f"{', '.join(slicing)} lay out the recipe_slices output; declare it.")
    recipe, binding = FAMILIES[a["recipe_design_family"]].generate(context)
    if a["recipe_design_family"] in _FREQUENCY_FAMILIES:
        recipe = _secondaries.apply(context, recipe)
    recipe = _fragility.apply(context, recipe)
    recipe = _check_plan(a, recipe)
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
    if context.has_output("recipe_slices"):
        _write_slices(context, recipe)
    if context.has_output("event_manifest"):
        from stochastics.gridded.manifest import write_event_manifest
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


def _rainfall_single_quantile(context: ActionContext) -> tuple[Any, None]:
    """Generate the single-quantile recipe (``_single_quantile.run``); it binds no catalog."""
    return _single_quantile.run(context), None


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
        ``generate(context) -> (recipe, binding or None)``: the recipe of the run, with the catalog binding whose
        identity the summary records.
    """

    precheck: Callable[[dict[str, Any]], None]
    generate: Callable[[ActionContext], tuple[Any, Any]]


FAMILIES: dict[str, Family] = {
    "storm-transposition": Family(_precheck_storm_transposition, _storm_transposition),
    "rainfall-frequency": Family(_mode2.precheck, _rainfall_frequency),
    _single_quantile.FAMILY: Family(_single_quantile.precheck, _rainfall_single_quantile),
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
    **{name: (_single_quantile.FAMILY,) for name in _single_quantile.SINGLE_QUANTILE_ATTRIBUTES},
    _parametric.PARAMETRIC_ATTRIBUTE: ("storm-transposition",),
    **{name: ("storm-transposition",) for name in _study_recipe.STUDY_ATTRIBUTES},
    **{name: _FREQUENCY_FAMILIES for name in _secondaries.SECONDARY_ATTRIBUTES},
}
"""The attributes of the volume-frequency, chain, parametric and secondary contracts, with the families that take them
(the older families refuse their own foreign attributes in their prechecks)."""

FAMILY_INPUTS: dict[str, tuple[str, ...]] = {
    "hydrograph_patterns": ("volume-frequency",),
    "record": _chains.CHAIN_FAMILIES,
    _parametric.SITE_MAXIMA_INPUT: ("storm-transposition",),
    **{name: ("storm-transposition",) for name in (_study_recipe.BUNDLE_INPUT, _study_recipe.INDEX_INPUT,
                                                   _study_recipe.STATE_INPUT)},
    **{name: _FREQUENCY_FAMILIES for name in _secondaries.SECONDARY_INPUTS},
}
"""The inputs of the volume-frequency, chain, parametric and secondary contracts, with the families that take them."""


SPEC = ActionSpec("sample-events", "Generate the event recipe of a storm-transposition, rainfall-frequency, "
                  "volume-frequency or date-index chain run.", run, precheck)
