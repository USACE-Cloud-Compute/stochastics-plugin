"""``sample-events``: make every sampling decision of a run and write the event recipe.

Two families (``recipe_design_family``):

- ``storm-transposition``: the binding of ``stochastics_plugin.actions._engine`` (or ``load_prepared`` of the prepare
  action's cache over the same binding), ``TranspositionSamplingDesign.from_dict``, ``GridDeclaration``,
  ``StormCatalogSource`` for the year-block catalog bootstrap and ``stochastics.recipe.sst.generate_sst_fixed_quota``;
  for the optional event-manifest output ``stochastics.recipe.views.to_event_manifest`` with
  ``stochastics.archive.manifest.write_event_manifest``;
- ``rainfall-frequency`` (Mode 2): ``stochastics_plugin.actions._mode2`` (the Mode 2 input contract,
  ``docs/design/mode2-input-contract.md``) and ``stochastics.recipe.rainfall.generate_rainfall_frequency``.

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

from typing import Any

from stochastics_plugin.actions import _mode2
from stochastics_plugin.actions._engine import bind_geometry, storm_dates
from stochastics_plugin.cc_runs import cc_position, check_run_alignment, read_cc_seeds
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals

__all__ = ["SPEC", "precheck", "run"]


def _kernels(context: ActionContext, binding: Any) -> Any:
    """Restore the prepare action's cache when it is given, else prepare the kernels here."""
    from stochastics.transposition.kernels import ResponseKernels
    from stochastics.transposition.prepared import load_prepared

    prepared = context.optional_input("prepared")
    if prepared is not None:
        with reading_input("prepared"):
            kernels, _ = load_prepared(prepared, binding.catalog, binding.watershed, binding.region)
        return kernels
    with refusals("the kernel preparation"):
        return ResponseKernels(binding.catalog, binding.watershed, binding.region).prepare()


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
    if attributes["recipe_design_family"] == "rainfall-frequency":
        _mode2.precheck(attributes)
        return
    if per_event and _reads_realization_seed(attributes):
        # The stratum count, hence E, is known only once the design is prepared; the run's numbering is not.
        check_run_alignment(int(attributes["event_number"]), int(attributes["first_event_number"]))
    given = _mode2.set_attributes(attributes, _mode2.MODE2_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to the rainfall-frequency family.")
    _design(attributes)


def _storm_transposition(context: ActionContext) -> tuple[Any, Any]:
    """Generate the storm-transposition recipe; return it with the binding."""
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.sst import generate_sst_fixed_quota

    a = context.attributes
    declared = [name for name in _mode2.MODE2_INPUTS if name in context.inputs]
    if declared:
        raise ConfigurationError(f"Inputs {', '.join(declared)} belong to the rainfall-frequency family.",
                                 data_source=declared[0])
    design = _design(a)
    binding = bind_geometry(context)
    kernels = _kernels(context, binding)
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
    with refusals("the transposition design, model grid or run configuration"):
        grid = GridDeclaration(float(a["time_step_hours"]), int(a["window_steps"]), float(a["critical_duration_hours"]),
                               antecedent_offset_steps=int(a["antecedent_offset_steps"]), unit_system=a["unit_system"])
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
    binding = None
    if a["recipe_design_family"] == "rainfall-frequency":
        recipe = _mode2.run(context)
    else:
        recipe, binding = _storm_transposition(context)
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


SPEC = ActionSpec("sample-events", "Generate the event recipe of a storm-transposition or rainfall-frequency run.",
                  run, precheck)
