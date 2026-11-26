"""The ``study-recipe`` generator of ``sample-events``: a finished study arm composed into a routed recipe.

``transposition_generator: study-recipe`` takes the bundle the Stochastics study runner writes (input
``study_bundle``, kind ``study-bundle``: the arm's folder, fetched without its working files) and composes it with
``stochastics.recipe.study.compose_study_recipe``. The arm is SOP v1, SOP v2 or SOP v2+ (a parametric study, its
``parametric.json`` restored by the composer, naive layout only) as the bundle's recipe says, in one of
two layouts over the same law (``study_layout``):

- ``naive``: Monte Carlo over ``synthetic_years`` Poisson years, or ``event_count`` events;
- ``importance``: ``event_count`` draws of the site mixture (``importance_design``, a recorded
  ``SiteMixtureDesign.to_dict`` document, or the package's default mixture), written with its routing view, the
  ``routed_recipe`` output that the holder routes.

For a HEC-HMS model whose starting states are basin files, the input ``basin_file_index`` (the index of
``stochastics.recipe.basin_files``, read by ``read_basin_index_csv``) and ``starting_state`` choose each event's file:

- ``resampled-date``: the composer draws each event's date over ``basin_state_record(index.dates)`` (season window,
  one record water year per synthetic year where the dates cover complete water years);
- ``storm-date``: each event's file is its catalog storm's own date (``basin_day_tolerance`` days around it);
- ``none``: no basin file; with a ``state_record`` input (a state-record CSV,
  ``stochastics.records.states.read_state_record``) the composer still draws its states.

Then ``add_parameter_sets`` gives each event one of the model's calibrated parameter sets, uniformly (stream
``ParameterSet.Event``), the labels in the order the model staged them (``parameter_sets``, or the index's own
``base_order`` where the package records it; the two must agree), and ``add_basin_files``
maps (date, set) to the event's file. Every draw is the package's, from ``master_seed``; this module reads the
attributes and routes them.
"""

from __future__ import annotations

import json
from typing import Any

from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["BUNDLE_INPUT", "INDEX_INPUT", "ROUTED_OUTPUT", "STARTING_STATES", "STATE_INPUT", "STUDY_ATTRIBUTES",
           "STUDY_GENERATOR", "STUDY_LAYOUTS", "generate", "precheck"]

STUDY_GENERATOR = "study-recipe"
"""The ``transposition_generator`` value of this generator."""

STUDY_LAYOUTS = ("naive", "importance")
"""``study_layout``: naive Monte Carlo over synthetic years, or importance sampling under the site mixture."""

STARTING_STATES = ("resampled-date", "storm-date", "none")
"""``starting_state``: how each event's basin file or starting state is chosen."""

STUDY_ATTRIBUTES = ("study_layout", "study_arm", "starting_state", "state_settings", "importance_design",
                    "depth_method", "basin_day_tolerance", "parameter_sets")
"""The attributes that belong to this generator alone."""

BUNDLE_INPUT = "study_bundle"
"""The bundle input (kind ``study-bundle``)."""

INDEX_INPUT = "basin_file_index"
"""The basin-file index input (the CSV ``stochastics.recipe.basin_files.write_basin_index_csv`` writes)."""

STATE_INPUT = "state_record"
"""The optional state-record input (a state-record CSV)."""

ROUTED_OUTPUT = "routed_recipe"
"""The routing view of an importance recipe."""

_FOREIGN = ("transposition_design", "events_per_stratum", "event_sampler", "parametric", "fragility",
            "strata_per_chunk")
"""Attributes of the other generators (or of what this one does not compose) refused beside it, when given."""


def _json(attributes: dict[str, Any], name: str) -> Any:
    """Return a JSON attribute, decoded."""
    value = attributes[name]
    if isinstance(value, str):
        with refusals(name, parsing=True):
            return json.loads(value)
    return value


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse, before any input is fetched, a study-recipe request that cannot run (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        If the layout is missing, the counts do not fit it, a setting belongs to another starting state or generator,
        or the run is not a single-pass point estimate.
    """
    a = attributes
    if "study_layout" not in a:
        raise ConfigurationError(f"transposition_generator {STUDY_GENERATOR!r} needs study_layout "
                                 f"({' or '.join(STUDY_LAYOUTS)}).")
    layout = a["study_layout"]
    foreign = [name for name in _FOREIGN if name in a]
    if a.get("catalog_uncertainty", "none") != "none":
        foreign.append("catalog_uncertainty")
    if foreign:
        raise ConfigurationError(f"{', '.join(foreign)} do not belong to transposition_generator {STUDY_GENERATOR!r}: "
                                 "the study's own options decide the design.")
    if a["uncertainty_mode"] != "PointEstimate":
        raise ConfigurationError(f"transposition_generator {STUDY_GENERATOR!r} composes a PointEstimate recipe; "
                                 f"uncertainty_mode is {a['uncertainty_mode']!r}.")
    if layout == "naive":
        if "synthetic_years" in a and "event_count" in a:
            raise ConfigurationError("Give the naive layout synthetic_years or event_count, not both.")
        if "importance_design" in a or a.get("depth_method", "fft") != "fft":
            raise ConfigurationError("importance_design and depth_method belong to study_layout 'importance'.")
    elif "synthetic_years" in a:
        raise ConfigurationError("synthetic_years belongs to study_layout 'naive'; the importance layout counts "
                                 "event_count.")
    state = a["starting_state"]
    if state != "storm-date" and "basin_day_tolerance" in a:
        raise ConfigurationError("basin_day_tolerance belongs to starting_state 'storm-date'.")
    if "parameter_sets" in a:
        labels = _json(a, "parameter_sets")
        if (not isinstance(labels, list) or not labels or not all(isinstance(x, str) and x for x in labels)
                or len(set(labels)) != len(labels)):
            raise ConfigurationError("parameter_sets must be a JSON list of distinct non-empty labels, in the order "
                                     "the model staged them.")
        if state == "none":
            raise ConfigurationError("parameter_sets name the bases of the basin-file index; starting_state is "
                                     "'none'.")
    if "state_settings" in a and not isinstance(_json(a, "state_settings"), dict):
        raise ConfigurationError("state_settings must be a JSON object of add_initial_conditions settings.")
    if "importance_design" in a and not isinstance(_json(a, "importance_design"), dict):
        raise ConfigurationError("importance_design must be a SiteMixtureDesign.to_dict JSON document.")


def _check_io(context: ActionContext) -> None:
    """Refuse inputs and outputs that do not fit the layout and the starting state."""
    a = context.attributes
    importance = a["study_layout"] == "importance"
    if importance != context.has_output(ROUTED_OUTPUT):
        raise ConfigurationError(f"{ROUTED_OUTPUT} is the importance layout's routing view: declare it with "
                                 "study_layout 'importance' and only then.", data_source=ROUTED_OUTPUT)
    index = INDEX_INPUT in context.inputs
    state = a["starting_state"]
    if state != "none" and not index:
        raise ConfigurationError(f"starting_state {state!r} reads the {INDEX_INPUT} input; give it, or set "
                                 "starting_state 'none'.", data_source=INDEX_INPUT)
    if state == "none" and index:
        raise ConfigurationError(f"{INDEX_INPUT} chooses basin files; starting_state is 'none'.",
                                 data_source=INDEX_INPUT)
    if STATE_INPUT in context.inputs and state != "none":
        raise ConfigurationError(f"{STATE_INPUT} draws each event's states itself; starting_state {state!r} takes them "
                                 "from the basin files. Give one or the other (starting_state 'none' with a state "
                                 "record).", data_source=STATE_INPUT)
    binding = [name for name in ("catalog", "watershed", "transposition_domain", "prepared") if name in context.inputs]
    if binding:
        raise ConfigurationError(f"{', '.join(binding)} belong to a catalog binding; transposition_generator "
                                 f"{STUDY_GENERATOR!r} binds the {BUNDLE_INPUT} alone.", data_source=binding[0])
    for name in ("event_manifest",):
        if context.has_output(name):
            raise ConfigurationError(f"transposition_generator {STUDY_GENERATOR!r} has no event-manifest view.",
                                     data_source=name)


def generate(context: ActionContext) -> tuple[Any, None]:
    """Compose the study recipe (and write the routing view of an importance recipe).

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context with ``transposition_generator: study-recipe``.

    Returns
    -------
    tuple
        ``(recipe, None)``: the recipe ``sample-events`` writes as ``recipe``; no binding (the bundle binds itself).
    """
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.basin_files import add_basin_files, read_basin_index_csv
    from stochastics.recipe.importance import routing_recipe
    from stochastics.recipe.initial_conditions import basin_state_record
    from stochastics.recipe.parameter_sets import add_parameter_sets
    from stochastics.recipe.parquet import write_recipe
    from stochastics.recipe.study import compose_study_recipe, read_study_bundle
    from stochastics.records.states import read_state_record

    a = context.attributes
    precheck(a)
    _check_io(context)
    with reading_input(BUNDLE_INPUT), refusals("the study bundle"):
        bundle = read_study_bundle(context.input(BUNDLE_INPUT))
    index = None
    if INDEX_INPUT in context.inputs:
        with reading_input(INDEX_INPUT), refusals("the basin-file index"):
            index = read_basin_index_csv(context.input(INDEX_INPUT))
    state = a["starting_state"]
    record = None
    if state == "resampled-date":
        with refusals("the basin-file dates"):
            record = basin_state_record(index.dates, unit_system=a["unit_system"])
    elif STATE_INPUT in context.inputs:
        with reading_input(STATE_INPUT):
            record = read_state_record(str(context.input(STATE_INPUT)))
    with refusals("the model grid"):
        grid = GridDeclaration(float(a["time_step_hours"]), int(a["window_steps"]), float(a["critical_duration_hours"]),
                               antecedent_offset_steps=int(a["antecedent_offset_steps"]), unit_system=a["unit_system"])
    options: dict[str, Any] = {"layout": a["study_layout"], "grid": grid, "master_seed": int(a["master_seed"]),
                               "depth_method": a["depth_method"]}
    for name, key in (("synthetic_years", "years"), ("event_count", "events")):
        if name in a:
            options[key] = int(a[name])
    if "study_arm" in a:
        options["arm"] = a["study_arm"]
    if "state_settings" in a:
        options["state_settings"] = _json(a, "state_settings")
    if "importance_design" in a:
        options["importance_design"] = _json(a, "importance_design")
    if "model_configuration_hash" in a:
        options["model_configuration_hash"] = a["model_configuration_hash"]
    with refusals("the study recipe"):
        composed = compose_study_recipe(bundle, state_record=record, **options)
    recipe = composed.recipe
    if index is not None:
        with refusals("the parameter sets and basin files"):
            staged = index.base_order  # the index's own staged order, None when the files give none
            labels = _json(a, "parameter_sets") if "parameter_sets" in a else staged
            if labels is not None:
                if staged is not None and list(labels) != list(staged):
                    raise ConfigurationError(f"parameter_sets {list(labels)} are not the index's staged order "
                                             f"{list(staged)}.")
                if set(labels) != set(index.bases):
                    raise ConfigurationError(f"parameter_sets {list(labels)} are not the index's bases "
                                             f"{list(index.bases)}.")
                recipe = add_parameter_sets(recipe, list(labels), master_seed=int(a["master_seed"]))
            extra: dict[str, Any] = {}
            if state == "storm-date":
                extra = {"storm_dates": [storm.storm_date for storm in bundle.catalog.storms],
                         "day_tolerance": int(a.get("basin_day_tolerance", 0))}
            recipe = add_basin_files(recipe, index, date_source=state, **extra)
    if a["study_layout"] == "importance":
        with refusals("the routing view"):
            write_recipe(context.output(ROUTED_OUTPUT), routing_recipe(recipe))
    context.summary["study_recipe"] = {key: composed.record[key] for key in
                                       ("arm", "layout", "arrival_rate", "arrival_rate_kind", "storm_law",
                                        "synthetic_years", "events", "normalization", "starting_states")}
    if "parametric" in composed.record:  # SOP v2+: the generator, the parent's rate the events were drawn at, masks
        context.summary["study_recipe"]["parametric"] = composed.record["parametric"]
    context.summary["study_bundle_files"] = dict(bundle.files)
    return recipe, None
