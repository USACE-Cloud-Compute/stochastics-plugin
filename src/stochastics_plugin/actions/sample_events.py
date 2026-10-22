"""``sample-events``: make every sampling decision of a storm-transposition run and write the event recipe.

Engine calls: the binding of ``stochastics_plugin.actions._engine`` (or ``load_prepared`` of the prepare action's
cache over the same binding), ``TranspositionSamplingDesign.from_dict``, ``GridDeclaration``,
``StormCatalogSource`` for the year-block catalog bootstrap, ``stochastics.recipe.sst.generate_sst_fixed_quota``,
``stochastics.recipe.parquet.write_recipe``, and, for the optional event-manifest output,
``stochastics.recipe.views.to_event_manifest`` with ``stochastics.archive.manifest.write_event_manifest``.

Seeds: ``seed_source`` ``master-seed`` runs the engine layouts (``engine-single-pass`` for ``PointEstimate`` and
``Predictive``, ``engine-full-uncertainty`` for ``FullUncertainty``) from the ``master_seed`` attribute.
``seeds-json`` reads this plugin's seeds for the CC event and stops at the documented stub (HYDRO-1334): the
``cc-per-event`` layout has no generator in Stochastics yet, and the plugin never composes streams itself.
The rainfall-frequency (Mode 2) generator exists in the engine (``generate_rainfall_frequency``) but needs a
frequency curve, a magnitude stratification and pattern summaries that the plugin has no input contract for yet
(HYDRO-4004); it is a stub too.
"""

from __future__ import annotations

from typing import Any

from stochastics_plugin.actions._engine import bind_geometry, storm_dates
from stochastics_plugin.errors import ConfigurationError, UnsupportedRequestError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals
from stochastics_plugin.seeds import read_seed_set, require_cc_per_event_generator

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


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse the rainfall-frequency (Mode 2) family before any input is fetched."""
    if attributes["recipe_design_family"] == "rainfall-frequency":
        raise UnsupportedRequestError(
            "sample-events with recipe_design_family 'rainfall-frequency' (Mode 2) needs a frequency curve, a "
            "magnitude stratification and pattern summaries as plugin inputs.",
            issue="HYDRO-4004",
            missing="the plugin input contract for stochastics.recipe.rainfall.generate_rainfall_frequency")


def run(context: ActionContext) -> None:
    """Generate the recipe (and the event-manifest views) of the configured run."""
    a = context.attributes
    precheck(a)
    if a["seed_source"] == "seeds-json":
        seeds_path = context.optional_input("seeds")
        if seeds_path is None:
            raise ConfigurationError("seed_source 'seeds-json' needs the seeds input.", data_source="seeds")
        seeds = read_seed_set(seeds_path, a["seeds_plugin_name"], a["event_number"], a["first_event_number"])
        context.summary["seeds"] = seeds.as_dict()
        require_cc_per_event_generator("sample-events with seed_source 'seeds-json'")

    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.parquet import write_recipe
    from stochastics.recipe.sst import generate_sst_fixed_quota
    from stochastics.transposition.designs import TranspositionSamplingDesign

    binding = bind_geometry(context)
    kernels = _kernels(context, binding)
    with refusals("the transposition design, model grid or run configuration"):
        design = TranspositionSamplingDesign.from_dict(a["transposition_design"])
        grid = GridDeclaration(float(a["time_step_hours"]), int(a["window_steps"]), float(a["critical_duration_hours"]),
                               antecedent_offset_steps=int(a["antecedent_offset_steps"]), unit_system=a["unit_system"])
        options: dict[str, Any] = {}
        if a["catalog_uncertainty"] == "year-block-bootstrap":
            options["catalog_uncertainty"] = StormCatalogSource()
        if "knowledge_group_count" in a:
            options["knowledge_groups"] = int(a["knowledge_group_count"])
        if "realizations_per_chunk" in a:
            options["realizations_per_chunk"] = int(a["realizations_per_chunk"])
        recipe = generate_sst_fixed_quota(
            design, binding.catalog, kernels, grid=grid, events_per_stratum=int(a["events_per_stratum"]),
            master_seed=int(a["master_seed"]), mode=a["uncertainty_mode"], realizations=int(a["realization_count"]),
            minimum_basin_depth=float(a["minimum_basin_depth"]),
            basin_hit_probability=float(a["basin_hit_probability"]), **options)
    with refusals("writing the recipe"):
        manifest = write_recipe(context.output("recipe"), recipe)
    counts = recipe.manifest.counts
    context.summary.update(binding.summary())
    context.summary.update({"recipe_design": recipe.manifest.design, "uncertainty_mode": recipe.manifest.mode,
                            "realizations": counts.realizations,
                            "events_per_realization": counts.events_per_realization,
                            "recipe_fingerprint": manifest.fingerprint})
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


SPEC = ActionSpec("sample-events", "Generate the event recipe of a storm-transposition run.", "HYDRO-4004", run,
                  precheck)
