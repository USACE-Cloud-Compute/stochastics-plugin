"""``assemble-frequency``: the fan-in of a run, frequency curves from its recipe and its routed responses.

The action is a thin layer over ``stochastics.postprocess`` (``docs/design/assemble-frequency-input-contract.md``):

- the events: the run's recipe (``recipe``, ``stochastics.recipe.parquet.read_recipe``), the planner's recipe of a
  cloud-compute run, which decides once and fans out, so every weight is read from it;
- the responses: ``stochastics.responses`` 1.0 Parquet (``responses`` for the whole run, ``event_responses`` per
  event job) or hms-runner's peak table of one exported duration (``peaks`` merged over the run, ``event_peaks`` per
  event job; ``peak_duration_steps``), which ``stochastics_plugin.actions._peaks`` lays over the recipe as
  responses. The per-job inputs are fetched for every job number of the run from a key template
  (``first_event_number`` to ``first_event_number + realization_count x events_per_realization - 1``); a job whose
  object is absent, or whose ``job_statuses`` entry is a failed status (``cc_runs.FAILED_STATUSES``), leaves its
  rows' responses missing, read under ``missing_event_policy`` with their planned weights, for every design, weight
  rule and mode. The optional ``slice_index`` (the plan's ``index.json``) checks the recipe, the numbering and the
  job count against the plan;
- the table: ``stochastics.postprocess.table.EventTable.from_recipe``;
- the IID events (``iid-event`` scope) enter Poisson synthetic years. A recipe generated over synthetic years
  carries them (``year_id``, ``counts.synthetic_years``; Stochastics draws the counts). A recipe of a fixed event
  count carries none: the optional
  ``poisson_year_counts`` input is the explicit override that gives the count of every synthetic year (empty years
  included), the events filling the years in recipe row order as ``stochastics.sampling.annual.accumulate_years``
  lays them; it is refused beside a recipe that carries its years;
- the measure: ``stochastics.postprocess.measures`` (``StratifiedAnnual``, ``AnnualMaximum``, ``PoissonEvents``;
  ``auto`` follows the recipe's weight scope), with the ordinary or self-normalized importance-sampling estimator,
  the plotting positions and the inversion of the annual reads;
- the curves: ``stochastics.postprocess.assemble.assemble``, written in the
  frequency-curve results contract 1.5 (``curves_table``, ``metadata_for``, ``write_frequency_curves``);
- the optional Beta limits at an equivalent record length given as an input
  (``stochastics.postprocess.uncertainty.beta.beta_limits_at_erl``), one artifact per target;
- the optional comparison against a reference run (``reference_curves``, usually the naive Monte Carlo run of the
  same law, compared with this run, usually its importance run): ``stochastics.postprocess.compare.compare_curves``,
  written in the contract ``stochastics.postprocess.curve-comparison`` 1.0 (``<stem>.comparison.parquet`` and CSV),
  its summary in the diagnostics; a FullUncertainty run is refused (it carries no Monte Carlo standard error);
- a diagnostics document: the measure, the Kish effective sample size of every realization's event weights
  (``stochastics.postprocess.errors.kish_effective_sample_size``), the absent and failed jobs, and the Beta inputs
  with their provenance.

Every computation is a Stochastics call; this module reads the inputs and routes them.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import math
from pathlib import Path
from typing import Any

import numpy as np

from stochastics_plugin import __version__
from stochastics_plugin.actions import _peaks
from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, ActionSpec, reading_input, refusals, run_event_numbers

__all__ = ["DIAGNOSTICS_CONTRACT", "ERL_PLACEHOLDER", "MEASURES", "SPEC", "precheck", "run"]

log = logging.getLogger("stochastics_plugin.actions.assemble_frequency")

MEASURES = ("auto", "stratified-annual", "annual-maximum", "poisson-events")
"""The ``measure`` choices; ``auto`` follows the recipe's weight scope (``measures.from_weight_scope``)."""

ERL_PLACEHOLDER: tuple[float, str] = (45.0, "placeholder-2026-12")
"""The equivalent record length and its provenance a ``beta-erl`` request takes when ``erl_years`` is not given:
the program's placeholder input, recorded as such in the curves' metadata and the diagnostics."""

EVENTS_CONTRACT = ("stochastics-plugin.assemble-frequency.events", "1.0")
"""The identifier and version of the events table (``events_table``): the joined event table, one row per event and
target, in the event table's row order, target by target."""

DIAGNOSTICS_CONTRACT = ("stochastics-plugin.assemble-frequency.diagnostics", "2.0")
"""The identifier and version of the diagnostics document (2.0: ``beta_erl`` records ``beta_method`` and no
longer ``hit_fraction`` or the per-target ``n_eff_events`` and ``basin_hit_rate``)."""

_RESPONSE_SOURCES = ("responses", "peaks", "event_responses", "event_peaks")
_PER_JOB = ("event_responses", "event_peaks")


def _peak_durations(context: ActionContext, name: str) -> dict[str, str]:
    """The exported durations of a peak input, in model time steps, to their path keys.

    The ``default`` path is at the one duration ``peak_duration_steps``; otherwise every path key is a duration in
    steps (``{"24": ..., "72": ...}``), and the targets ``B/C@<steps>`` of every duration share one curves artifact.
    """
    keys = list(context.inputs[name])
    given = "peak_duration_steps" in context.attributes
    if keys == ["default"]:
        if not given:
            raise ConfigurationError(f"The default path of {name} needs peak_duration_steps, the duration hms-runner "
                                     "exported it for (or key each path by its duration in steps).", data_source=name)
        return {str(int(context.attributes["peak_duration_steps"])): "default"}
    if "default" in keys:
        raise ConfigurationError(f"{name} mixes the default path with path keys of durations; give one or the other.",
                                 data_source=name)
    if given:
        raise ConfigurationError(f"The path keys of {name} name their durations; peak_duration_steps belongs to the "
                                 "default path only.", data_source=name)
    return {str(int(key)): key for key in keys}


_RESAMPLING = ("bootstrap", "jackknife")
"""The experimental uncertainty methods (``experimental: true``): they resample the catalog's years."""


def _catalog_years(context: ActionContext) -> Any:
    """The ``catalog_years`` input of the resampling methods (``CatalogYears.from_storm_years``)."""
    from stochastics.postprocess.table import CatalogYears

    if "catalog_years" not in context.inputs:
        raise ConfigurationError(f"uncertainty_method {context.attributes['uncertainty_method']!r} resamples the "
                                 "catalog's complete years; give the catalog_years input.")
    with reading_input("catalog_years"):
        document = json.loads(context.input("catalog_years").read_text(encoding="utf-8"))
        if not isinstance(document, dict) or not {"complete_years", "storm_years"} <= set(document):
            raise ValueError("catalog_years must be an object with complete_years and storm_years.")
        return CatalogYears.from_storm_years(document["complete_years"], document["storm_years"],
                                             document.get("storm_weights"))


def _write_events(table: Any, directory: Path, stem: str) -> str:
    """Write the joined event table (``events_table``) as Parquet and CSV; return the Parquet file name."""
    import pyarrow as pa
    import pyarrow.csv as pv
    import pyarrow.parquet as pq

    rows, targets = table.rows, list(table.targets)
    repeat = len(targets)

    def tiled(values: Any, dtype: Any) -> np.ndarray:
        return np.tile(np.asarray(values, dtype=dtype), repeat)

    columns = {
        "event_index": tiled(table.event_index, np.int64), "realization_id": tiled(table.realization_id, np.int64),
        "stratum_id": tiled(table.stratum_id, np.int64), "year_id": tiled(table.year_id, np.int64),
        "weight": tiled(table.weight, np.float64),
        "channel": np.asarray(table.channel, dtype=np.int64).T.reshape(-1),
        "target": np.repeat(np.asarray(targets, dtype=object), rows),
        "value": np.asarray(table.values, dtype=np.float64).T.reshape(-1)}
    metadata = {"contract": EVENTS_CONTRACT[0], "version": EVENTS_CONTRACT[1],
                "recipe_fingerprint": table.recipe_fingerprint}
    arrow = pa.table({name: pa.array(values) for name, values in columns.items()}).replace_schema_metadata(metadata)
    pq.write_table(arrow, directory / f"{stem}.events.parquet")
    pv.write_csv(arrow, directory / f"{stem}.events.csv")
    return f"{stem}.events.parquet"


def _given(attributes: dict[str, Any], names: tuple[str, ...]) -> list[str]:
    """The attributes among ``names`` that are given and differ from their schema default."""
    from stochastics_plugin.validation import load_schema

    declared = load_schema("assemble-frequency")["properties"]["attributes"]["properties"]
    return [name for name in names if name in attributes
            and ("default" not in declared[name] or attributes[name] != declared[name]["default"])]


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse, before any input is fetched, what the fan-in cannot serve (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For an option of another measure, Beta options without ``uncertainty_method`` ``beta-erl``, an
        ``erl_years`` without its provenance, or per-job inputs without their counts.
    """
    a = attributes
    measure = a["measure"]
    if measure == "stratified-annual" and a["normalization"] != "ordinary":
        raise ConfigurationError("normalization chooses between the importance-sampling estimators of the annual "
                                 "measures; the stratified measure normalizes within its strata.")
    annual_options = [name for name in ("plotting_positions", "inversion") if name in a]
    if annual_options and measure not in ("auto", "annual-maximum"):
        raise ConfigurationError(f"{', '.join(annual_options)} belong to the annual-maximum measure; measure is "
                                 f"{measure!r}.")
    beta = _given(a, ("erl_years", "erl_provenance", "beta_level"))
    if a["uncertainty_method"] == "none" and beta:
        raise ConfigurationError(f"{', '.join(beta)} belong to uncertainty_method 'beta-erl' or 'storm-rate'.")
    rate = _given(a, ("rate_c", "rate_c_provenance"))
    if a["uncertainty_method"] != "storm-rate" and rate:
        raise ConfigurationError(f"{', '.join(rate)} belong to uncertainty_method 'storm-rate'.")
    method = a["uncertainty_method"]
    if method in _RESAMPLING and not a.get("experimental"):
        raise ConfigurationError(f"uncertainty_method {method!r} is experimental (the package labels its limits "
                                 "unqualified, RG-01): set experimental to true to run it.")
    for name, owner in (("bootstrap_seed", "bootstrap"), ("bootstrap_replicates", "bootstrap"),
                        ("jackknife_d", "jackknife")):
        if _given(a, (name,)) and method != owner:
            raise ConfigurationError(f"{name} belongs to uncertainty_method {owner!r}.")
    if method in _RESAMPLING and _given(a, ("erl_years", "erl_provenance")):
        raise ConfigurationError(f"{', '.join(_given(a, ('erl_years', 'erl_provenance')))} belong to "
                                 f"uncertainty_method 'beta-erl' or 'storm-rate'; {method} resamples the catalog's "
                                 "years.")
    if _given(a, ("experimental",)) and method not in _RESAMPLING:
        raise ConfigurationError(f"experimental opts in to uncertainty_method 'bootstrap' or 'jackknife'; "
                                 f"uncertainty_method is {method!r}.")
    if method == "bootstrap" and "bootstrap_seed" not in a:
        raise ConfigurationError("bootstrap needs bootstrap_seed, so a rerun draws the same years.")
    if a["uncertainty_method"] == "storm-rate":
        for name in ("erl_years", "rate_c"):
            if name not in a:
                raise ConfigurationError(f"storm-rate needs {name}, an input of the study (never estimated).")
    if "erl_years" in a and "erl_provenance" not in a:
        raise ConfigurationError("erl_years is an input the post-processor never estimates: give erl_provenance, "
                                 "where it came from.")
    if "erl_provenance" in a and "erl_years" not in a:
        raise ConfigurationError("erl_provenance describes an erl_years input; give erl_years.")
    if "events_per_realization" in a or "realization_count" in a:
        run_event_numbers(a)


def _stratum_error_form(table: Any) -> bool | str:
    """The ``weighted_errors`` of a table's stratified read.

    False (the binomial form) when every stratum of a realization holds binned rows of equal weight (within a
    relative 1e-12); otherwise ``"self-normalized"`` (the linearized ratio variance) for rows self-normalized to their
    stratum mass, as a site-mixture recipe's are, and the sample-variance form (True) for any other weighting. Only
    the rows the kernel bins count: routed, missing and skipped-draw rows in a stratum (``stratum_id >= 0``).
    """
    from stochastics.postprocess import survival

    channel = np.asarray(table.channel)
    channel = channel[:, 0] if channel.ndim == 2 else channel
    stratum = np.asarray(table.stratum_id, dtype=np.int64)
    binned = np.isin(channel, (survival.CHANNEL_ROUTED, survival.CHANNEL_MISSING, survival.CHANNEL_SKIPPED_DRAW))
    binned &= stratum >= 0
    if not bool(binned.any()):
        return False
    weights = np.asarray(table.weight, dtype=np.float64)[binned]
    keys = np.stack([np.asarray(table.realization_id, dtype=np.int64)[binned], stratum[binned]])
    _, group = np.unique(keys, axis=1, return_inverse=True)
    group = group.ravel()
    high = np.full(int(group.max()) + 1, -np.inf)
    low = np.full(high.size, np.inf)
    np.maximum.at(high, group, weights)
    np.minimum.at(low, group, weights)
    if not bool(np.any(high - low > 1e-12 * high)):
        return False
    return "self-normalized" if table.normalization == "self-normalized-within-stratum" else True


def _measure(attributes: dict[str, Any], table: Any) -> Any:
    """The measure the attributes and the table's weight scope select.

    The stratified measure reads the error of unequal row weights in a stratum (``weighted_errors``, chosen by
    ``_stratum_error_form``): a site-mixture recipe's self-normalized importance weights take the linearized ratio
    variance; the binomial form of equal weights would read such a run's standard errors as a naive run's. With
    equal weights in every stratum the binomial form is kept.
    """
    from stochastics.postprocess import measures

    a = attributes
    weight_scope = table.weight_scope
    name = a["measure"]
    if name == "auto":
        name = {"fixed-quota-event": "stratified-annual", "iid-event": "poisson-events"}.get(weight_scope,
                                                                                            "annual-maximum")
    with refusals("the measure"):
        if name == "stratified-annual":
            if a["normalization"] != "ordinary":
                raise ConfigurationError(f"A {weight_scope} table is read by the stratified measure, which takes "
                                         "no normalization; set measure explicitly.")
            return measures.StratifiedAnnual(missing_event_policy=a["missing_event_policy"],
                                             is_logarithmic=bool(a["log_levels"]),
                                             weighted_errors=_stratum_error_form(table))
        if name == "poisson-events":
            return measures.PoissonEvents(normalization=a["normalization"], is_logarithmic=bool(a["log_levels"]))
        return measures.AnnualMaximum(positions=a.get("plotting_positions", "weibull"),
                                      normalization=a["normalization"],
                                      inversion=a.get("inversion", "plotting-position"))


def _files(directory: Path) -> list[Path]:
    """The files of a fetched input directory, in name order."""
    return sorted(path for path in directory.rglob("*") if path.is_file())


def _merged_peaks(context: ActionContext) -> tuple[dict[str, Any], list[Path]]:
    """The merged peak tables of the ``peaks`` input, by duration, and their files."""
    durations = _peak_durations(context, "peaks")
    files = [context.input("peaks", key) for key in durations.values()]
    return {duration: _peaks.read_peak_table(context.input("peaks", key), "peaks")
            for duration, key in durations.items()}, files


def _event_numbers_of(recipe: Any, offset: int) -> np.ndarray:
    """The ``storms.csv`` event number of each row of a whole-run recipe: ``event_index + offset``."""
    return np.asarray(recipe.events()["event_index"], dtype=np.int64) + int(offset)


def _converted(recipe: Any, tables: dict[str, Any], numbers: np.ndarray, attributes: dict[str, Any]) -> Any:
    """Lay peak tables over a recipe (``_peaks.responses_from_peak_tables``), each column in its declared unit."""
    pathnames = [name for table in tables.values() for name in table.pathnames]
    with reading_input("peaks"):
        for name in pathnames:  # a header that is no DSS pathname is a bad table (exit 3), before its unit is sought
            _peaks.peak_target_id(name, "")
    units = _peaks.target_units(pathnames, attributes.get("peak_units"))
    with reading_input("peaks"):
        return _peaks.responses_from_peak_tables(recipe, tables, numbers, units=units,
                                                 model_identity=attributes["model_identity"],
                                                 generator_version=__version__)


def _check_peak_numbers(tables: dict[str, Any], numbers: set[int]) -> None:
    """Refuse peak rows that name no event of the run (another run's table)."""
    for duration, table in tables.items():
        stray = sorted(set(table.rows) - numbers)
        if stray:
            raise InputError(f"The peak table of duration {duration} holds event numbers outside the run: "
                             f"{', '.join(str(n) for n in stray[:10])}.", data_source="peaks")


def _with_poisson_years(context: ActionContext, table: Any) -> Any:
    """Read the IID events of a table over Poisson years: the recipe's own, or the ``poisson_year_counts`` override
    of a recipe that carries none."""
    path = context.optional_input("poisson_year_counts")
    if table.synthetic_years is not None:
        if path is not None:
            raise ConfigurationError(f"The recipe carries its {table.synthetic_years} Poisson synthetic years "
                                     "(Stochastics drew their counts); poisson_year_counts overrides only a recipe "
                                     "of a fixed event count.", data_source="poisson_year_counts")
        return table
    if path is None:
        raise InputError("An iid-event recipe of a fixed event count carries no Poisson years: generate it with "
                         "synthetic_years, or give poisson_year_counts (the event count of every synthetic year, "
                         "empty years included).", data_source="poisson_year_counts")
    with reading_input("poisson_year_counts"):
        counts = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(counts, list) or any(isinstance(c, bool) or not isinstance(c, int) or c < 0
                                               for c in counts):
            raise ValueError("poisson_year_counts must be a JSON array of non-negative integers.")
    if len(table.realizations) != 1:
        raise ConfigurationError("Poisson years are laid over one realization; the table holds "
                                 f"{len(table.realizations)}.")
    if sum(counts) != len(table.event_index):
        raise InputError(f"poisson_year_counts sums to {sum(counts)} events; the recipe holds "
                         f"{len(table.event_index)}.", data_source="poisson_year_counts")
    year_id = np.repeat(np.arange(len(counts), dtype=np.int32), np.asarray(counts, dtype=np.int64))
    return dataclasses.replace(table, year_id=year_id, synthetic_years=len(counts))


def _slice_index(context: ActionContext, recipe: Any) -> Any:
    """The plan's slice index (``slice_index``), checked against the recipe and the job numbering; None without it."""
    path = context.optional_input("slice_index")
    if path is None:
        return None
    from stochastics.recipe.slices import SliceIndex

    a = context.attributes
    with reading_input("slice_index"):
        index = SliceIndex.from_document(json.loads(path.read_text(encoding="utf-8")))
        if index.recipe_fingerprint != recipe.fingerprint:
            raise ValueError("The slice index cuts another recipe (its recipe_fingerprint differs).")
    if int(a["first_event_number"]) != index.first_job_number:
        raise ConfigurationError(f"first_event_number {a['first_event_number']} is not the planned run's "
                                 f"({index.first_job_number}, the slice index's first_job_number).")
    if any(name in context.inputs for name in _PER_JOB) and len(run_event_numbers(a)) != index.jobs:
        raise ConfigurationError(f"realization_count x events_per_realization is {len(run_event_numbers(a))} job "
                                 f"numbers; the planned run has {index.jobs} jobs (the slice index's jobs).")
    if _given(a, ("event_number_offset",)) and int(a["event_number_offset"]) != index.first_job_number:
        raise ConfigurationError(f"event_number_offset {a['event_number_offset']} is not the planned run's peak "
                                 f"numbering ({index.first_job_number}, the slice index's first_job_number).")
    return index


def _failed_numbers(context: ActionContext) -> set[int]:
    """The job numbers whose ``job_statuses`` entry is a failed status."""
    from stochastics_plugin.cc_runs import FAILED_STATUSES

    return {number for number, status in _job_statuses(context).items() if status.upper() in FAILED_STATUSES}


def _job_responses(context: ActionContext, recipe: Any, failed: set[int]) -> tuple[Any, list[Path], dict[str, Any]]:
    """Every event job's responses (``event_responses``) gathered into the run's responses, failed jobs left out."""
    from stochastics.responses.model import ResponseTable, RoutedResponses
    from stochastics.responses.parquet import read_responses

    numbers = run_event_numbers(context.attributes)
    root = context.inputs["event_responses"]["default"]
    files: list[Path] = []
    parts = []
    absent: list[int] = []
    for number in numbers:
        found = _files(root / str(number))
        if not found:
            absent.append(number)
            continue
        files.extend(found)
        if number in failed:
            continue
        with reading_input("event_responses"):
            parts.append(read_responses([str(p) for p in found]))
    if not parts:
        raise InputError("No event job left responses; there is nothing to assemble.", data_source="event_responses")
    with reading_input("event_responses"):
        metadata = parts[0].metadata
        for part in parts[1:]:
            if part.metadata != metadata:
                raise ValueError("The event jobs' responses carry different metadata: they were routed from other "
                                 "recipes or models.")
        columns = {name: np.concatenate([np.asarray(part.table[name]) for part in parts])
                   for name in parts[0].table.names}
        responses = RoutedResponses(metadata, ResponseTable(columns))
    return responses, files, {"jobs": len(numbers), "absent_job_numbers": absent,
                              "failed_job_numbers": sorted(failed & set(numbers))}


def _job_peaks(context: ActionContext, failed: set[int]) -> tuple[dict[str, Any], list[Path], dict[str, Any]]:
    """Every event job's peak table (``event_peaks``) merged into the run's tables, failed jobs left out."""
    numbers = run_event_numbers(context.attributes)
    tables: dict[str, Any] = {}
    files: list[Path] = []
    absent: set[int] = set()
    for duration, key in _peak_durations(context, "event_peaks").items():
        table, found, missing = _duration_job_peaks(context.input("event_peaks", key), numbers, failed, duration)
        tables[duration] = table
        files.extend(found)
        absent.update(missing)
    record = {"jobs": len(numbers), "absent_job_numbers": sorted(absent),
              "failed_job_numbers": sorted(failed & set(numbers))}
    return tables, files, record


def _duration_job_peaks(root: Path, numbers: list[int], failed: set[int], duration: str
                        ) -> tuple[Any, list[Path], list[int]]:
    """The event jobs' peak tables at one duration merged into one table, its files and the absent jobs."""
    files: list[Path] = []
    rows: dict[int, Any] = {}
    pathnames: tuple[str, ...] | None = None
    absent: list[int] = []
    for number in numbers:
        found = _files(root / str(number))
        if not found:
            absent.append(number)
            continue
        files.extend(found)
        table = _peaks.read_peak_table(found[0], "event_peaks")
        if pathnames is None:
            pathnames = table.pathnames
        elif table.pathnames != pathnames:
            raise InputError(f"Event job {number}'s peak table names other pathnames than the run's.",
                             data_source="event_peaks")
        if number in failed:
            continue
        for event, values in table.rows.items():
            if event in rows:
                raise InputError(f"Event number {event} appears in more than one job's peak table.",
                                 data_source="event_peaks")
            rows[event] = values
    if pathnames is None:
        raise InputError(f"No event job left a peak table at duration {duration}; there is nothing to assemble.",
                         data_source="event_peaks")
    return _peaks.PeakTable(pathnames, rows), files, absent


SINGLE_QUANTILE = "rainfall-single-quantile"
"""The recipe design with no frequency curve: its run is summarized as a response distribution."""


def _refuse_routing_view(recipe: Any) -> None:
    """Refuse the routing view of an importance-sampled recipe (exit 2): its weights are not the run's.

    ``stochastics.recipe.importance.routing_recipe`` writes the view the model routes: the recipe's events under the
    uniform design's weights (an ``sst-site-mixture`` recipe's view is ``sst-uniform``), or a cell-laid parametric
    recipe's events one a year. Its manifest names the source under ``configuration.importance``. Curves read from it
    would weigh the importance run's events as a uniform run's; the source recipe is the input, its responses joined
    by ``event_index`` as the view's are.
    """
    from stochastics.recipe.importance import IMPORTANCE

    source = (recipe.manifest.configuration or {}).get(IMPORTANCE)
    if not source:
        return
    design = source.get("design") if isinstance(source, dict) else None
    name = design.get("type", design) if isinstance(design, dict) else design
    source_design, reason = SOURCE_DESIGNS.get(name, (str(name), "its weights or years are not the run's"))
    raise ConfigurationError(
        f"The recipe input is the routing view (design {recipe.manifest.design}) of the {source_design} recipe "
        f"{source.get('recipe_fingerprint')}: {reason}. Give that recipe (sample-events' recipe output, beside the "
        "routed_recipe the model ran) as the recipe input; the routed responses join it by event_index.",
        data_source="recipe")


SOURCE_DESIGNS = {
    "SiteMixtureDesign": ("sst-site-mixture", "it carries the routed events under uniform weights, not their "
                                              "importance ratios, so its curves would weigh the importance run as a "
                                              "uniform one"),
    "ParametricTranspositionDesign": ("sst-parametric", "it keeps the events' weights but lays them one a year "
                                                        "(year_id the row's position), not on the recipe's "
                                                        "water-year cells, so its curves would read other years"),
}
"""A routing view's recorded source design type: the source recipe's design and why the view is not the run."""


def _run_responses(context: ActionContext) -> tuple[Any, Any, list[Path], dict[str, Any], Any]:
    """The run's recipe and its responses (whole, or gathered over the event jobs), their files, the events record
    and the slice index (or None)."""
    from stochastics.recipe.parquet import read_recipe
    from stochastics.responses.parquet import read_responses

    a = context.attributes
    with reading_input("recipe"):
        recipe = read_recipe(context.input("recipe"))
    _refuse_routing_view(recipe)
    design = recipe.manifest.design
    if design in ("rainfall-frequency", SINGLE_QUANTILE) and not ("responses" in context.inputs
                                                                  or "event_responses" in context.inputs):
        raise ConfigurationError(f"A {design} recipe is not assembled from hms-runner's storms-table peak "
                                 "tables: that route carries storm-transposition events only, which the live hms-runner"
                                 " run confirmed, not rainfall-frequency events. Give the responses of the model "
                                 "that routed the recipe as stochastics.responses 1.0 (responses or "
                                 "event_responses).", data_source=next(
                                     name for name in ("peaks", "event_peaks") if name in context.inputs))
    index = _slice_index(context, recipe)
    offset = int(a["event_number_offset"]) if index is None else index.first_job_number
    failed = _failed_numbers(context)
    record: dict[str, Any] = {"layout": "whole-run" if index is None else "planned"}
    if "responses" in context.inputs:
        path = context.input("responses")
        files = [path] if path.is_file() else _files(path)
        with reading_input("responses"):
            responses = read_responses([str(p) for p in files])
    elif "event_responses" in context.inputs:
        responses, files, gathered = _job_responses(context, recipe, failed)
        record.update(gathered)
    else:
        if "peaks" in context.inputs:
            tables, files = _merged_peaks(context)
        else:
            tables, files, gathered = _job_peaks(context, failed)
            record.update(gathered)
        numbers = _event_numbers_of(recipe, offset)
        _check_peak_numbers(tables, set(numbers.tolist()))
        responses = _converted(recipe, tables, numbers, a)
    return recipe, responses, files, record, index


def _event_table(context: ActionContext, recipe: Any, responses: Any, record: dict[str, Any], index: Any) -> Any:
    """The event table of the run's recipe and its responses; completes the events record."""
    from stochastics.postprocess.table import EventTable

    a = context.attributes
    with reading_input("responses"):
        table = EventTable.from_recipe(recipe, responses, targets=a.get("targets"))
    if table.weight_scope == "iid-event":
        table = _with_poisson_years(context, table)
    from stochastics.postprocess.table import CHANNEL_MISSING

    record.update({"events": int(len(table.event_index)),
                   "missing_events": int(np.count_nonzero(np.any(np.asarray(table.channel) == CHANNEL_MISSING,
                                                                 axis=1)))})
    if index is not None:
        record.update({"recipe_slices": {"jobs": index.jobs, "rows_per_job": index.rows_per_job,
                                         "first_job_number": index.first_job_number,
                                         "index_fingerprint": index.fingerprint}})
    return table


def _single_quantile_run(context: ActionContext, recipe: Any, responses: Any, files: list[Path],
                         record: dict[str, Any]) -> None:
    """Summarize a single-quantile run as its response distribution (it has no frequency curve)."""
    from stochastics.postprocess.distribution import DEFAULT_PERCENTILES, summarize_single_quantile
    from stochastics.results import files_sha256

    a = context.attributes
    refused = [name for name in ("realization_curves", "events_table") if a.get(name)]
    refused += [name for name in ("band_percentiles", "targets", "levels", "aeps") if name in a]
    refused += _given(a, _COMPARISON_SETTINGS) + (["uncertainty_method"] if a["uncertainty_method"] != "none" else [])
    refused += [name for name in ("reference_curves", "poisson_year_counts", "catalog_years") if name in context.inputs]
    if refused:
        raise ConfigurationError(f"A {SINGLE_QUANTILE} recipe has no frequency curve: it is summarized as a response "
                                 f"distribution, so {', '.join(refused)} do not apply.")
    percentiles = [float(k) for k in a.get("distribution_percentiles", DEFAULT_PERCENTILES)]
    with refusals("the response distribution"):
        summary = summarize_single_quantile(recipe, responses, percentiles=percentiles)
    directory = context.output("frequency_curves")
    stem = a["output_prefix"]
    (directory / f"{stem}.distribution.json").write_text(
        json.dumps({name: item.to_dict() for name, item in summary.items()}, indent=2, allow_nan=False) + "\n",
        encoding="utf-8", newline="\n")
    record["events"] = int(recipe.events().rows)
    diagnostics = {"contract": DIAGNOSTICS_CONTRACT[0], "version": DIAGNOSTICS_CONTRACT[1], "design": SINGLE_QUANTILE,
                   "mode": recipe.manifest.mode, "distribution": f"{stem}.distribution.json",
                   "percentiles": percentiles, "responses_sha256": files_sha256(files) if files else "",
                   "events": record}
    (directory / f"{stem}.diagnostics.json").write_text(
        json.dumps(diagnostics, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    context.summary.update({"design": SINGLE_QUANTILE, "events": record["events"],
                            "distribution": f"{stem}.distribution.json"})


def _job_statuses(context: ActionContext) -> dict[int, str]:
    """The ``job_statuses`` document: event number to job status (empty when not given)."""
    path = context.optional_input("job_statuses")
    if path is None:
        return {}
    with reading_input("job_statuses"):
        document = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(document, dict):
            raise ValueError("job_statuses must be a JSON object of event number to status.")
        return {int(number): str(status) for number, status in document.items()}


def _kish(table: Any) -> list[float]:
    """The Kish effective sample size of each realization's event weights (log weights for IID events)."""
    from stochastics.postprocess.errors import kish_effective_sample_size

    sizes = []
    for r in range(len(table.realizations)):
        rows = np.flatnonzero(np.asarray(table.realization_id) == r)
        with refusals("the effective sample size"):
            if table.weight_scope == "iid-event":
                sizes.append(float(kish_effective_sample_size(log_weights=np.asarray(table.log_weight)[rows])))
            else:
                sizes.append(float(kish_effective_sample_size(np.asarray(table.weight)[rows])))
    return sizes


def _grids(attributes: dict[str, Any]) -> dict[str, Any]:
    """The grid options of ``assemble``."""
    a = attributes
    options: dict[str, Any] = {"level_nodes": int(a["level_nodes"]), "aep_nodes": int(a["aep_nodes"]),
                               "missing_event_policy": a["missing_event_policy"]}
    if "levels" in a:
        options["levels"] = a["levels"]
    if "aeps" in a:
        options["aeps"] = a["aeps"]
    return options


_COMPARISON_SETTINGS = ("comparison_reference_relative_error_limit", "comparison_z_limit")
"""The comparison's settings (``compare_curves``' ``max_reference_relative_se`` and ``z_limit``)."""


def _finite_or_none(value: Any) -> Any:
    """A summary number for the JSON diagnostics: NaN becomes null."""
    return value if not isinstance(value, float) or math.isfinite(value) else None


def _comparison(context: ActionContext, best: Any, directory: Path, stem: str, mode: str) -> dict[str, Any]:
    """Compare this run's curves with the reference run's and write the comparison (``compare_curves``)."""
    from stochastics.postprocess.compare import compare_curves, write_curve_comparison
    from stochastics.postprocess.results import read_frequency_curves

    a = context.attributes
    if mode == "FullUncertainty":
        raise ConfigurationError("The comparison against a reference run reads Monte Carlo standard errors; a "
                                 "FullUncertainty run carries none (compare single-pass runs).",
                                 data_source="reference_curves")
    path = context.input("reference_curves")
    with reading_input("reference_curves"):
        read_frequency_curves(path)  # a file that is no curves artifact is an input error (exit 3)
    settings = {"max_reference_relative_se": float(a.get("comparison_reference_relative_error_limit", 0.5)),
                "z_limit": float(a.get("comparison_z_limit", 3.0))}
    with refusals("the comparison against the reference run"):
        comparison = compare_curves(best, path, **settings)
        write_curve_comparison(directory / stem, comparison)
    summary = {target: {key: _finite_or_none(value) for key, value in row.items()}
               for target, row in comparison.summary().items()}
    return {"artifact": f"{stem}.comparison.parquet", "reference": Path(path).name, **settings,
            "targets": list(comparison.targets), "summary": summary}


def run(context: ActionContext) -> None:
    """Assemble the frequency curves of the run and write them with the diagnostics.

    Parameters
    ----------
    context : ActionContext
        The ``assemble-frequency`` context: the events, the responses and the ``frequency_curves`` output.
    """
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.results import curves_table, metadata_for, write_frequency_curves
    from stochastics.postprocess.uncertainty.beta import beta_limits_at_erl
    from stochastics.results import files_sha256

    a = context.attributes
    precheck(a)
    responses = [name for name in _RESPONSE_SOURCES if name in context.inputs]
    if len(responses) != 1:
        raise ConfigurationError(f"Give exactly one responses input of {', '.join(_RESPONSE_SOURCES)}; got "
                                 f"{', '.join(responses) or 'none'}.", data_source=responses[0] if responses else None)
    if "job_statuses" in context.inputs and responses[0] not in _PER_JOB:
        raise ConfigurationError("job_statuses names failed event jobs; it belongs to event_responses and "
                                 "event_peaks.", data_source="job_statuses")
    recipe, responses, files, record, index = _run_responses(context)
    if recipe.manifest.design == SINGLE_QUANTILE:
        _single_quantile_run(context, recipe, responses, files, record)
        return
    if "distribution_percentiles" in a:
        raise ConfigurationError(f"distribution_percentiles summarize a {SINGLE_QUANTILE} run; this recipe is "
                                 f"{recipe.manifest.design}, read as frequency curves.")
    table = _event_table(context, recipe, responses, record, index)
    measure = _measure(a, table)
    grids = _grids(a)
    targets = list(a["targets"]) if "targets" in a else list(table.targets)

    traced = bool(a.get("realization_curves")) or "band_percentiles" in a
    if traced and table.mode != "FullUncertainty":
        raise ConfigurationError("realization_curves and band_percentiles summarize the realizations of a "
                                 f"FullUncertainty run; this run is {table.mode} (a single pass has one curve).")
    if "band_percentiles" in a and not a.get("realization_curves"):
        raise ConfigurationError("band_percentiles are the bands of the realization curves; set realization_curves "
                                 "to true (the curves file keeps its fixed percentiles).")
    if "catalog_years" in context.inputs and a["uncertainty_method"] not in _RESAMPLING:
        raise ConfigurationError("catalog_years is read by uncertainty_method 'bootstrap' or 'jackknife'; "
                                 f"uncertainty_method is {a['uncertainty_method']!r}.", data_source="catalog_years")
    if "band_percentiles" in a:
        grids["band_percentiles"] = [float(k) for k in a["band_percentiles"]]

    def curves(selected: list[str] | None = None) -> Any:
        with refusals("the frequency-curve assembly"):
            return assemble(table, measure, targets=selected, **grids)

    directory = context.output("frequency_curves")
    stem = a["output_prefix"]
    responses_sha256 = files_sha256(files) if files else ""
    best = curves()
    with refusals("writing the frequency curves"):
        write_frequency_curves(directory / stem, curves_table(best),
                               metadata_for(best, table, responses_sha256=responses_sha256,
                                            generator="stochastics-plugin", generator_version=__version__))
    diagnostics: dict[str, Any] = {
        "contract": DIAGNOSTICS_CONTRACT[0], "version": DIAGNOSTICS_CONTRACT[1], "measure": best.measure,
        "normalization": best.provenance.get("normalization", table.normalization), "mode": table.mode,
        "design": table.design, "weight_scope": table.weight_scope, "targets": list(best.targets),
        "kish_effective_sample_size": _kish(table), "minimum_ess_event": [
            float(np.nanmin(row)) if bool(np.any(np.isfinite(row))) else None for row in best.ess_event],
        "events": record}
    uncertainty = a["uncertainty_method"]
    if uncertainty in ("beta-erl", "storm-rate", *_RESAMPLING):
        if table.mode == "FullUncertainty":
            raise ConfigurationError(f"The {uncertainty} limits read the single best-estimate curve of a single pass; "
                                     "a FullUncertainty run carries an ensemble, and products are never stacked.")
        erl, provenance = (float(a["erl_years"]), str(a["erl_provenance"])) if "erl_years" in a else ERL_PLACEHOLDER
        if uncertainty == "beta-erl" and "erl_years" not in a:
            log.warning("beta-erl without erl_years: the placeholder %s years (%s) is used and recorded", erl,
                        provenance)

        years = _catalog_years(context) if uncertainty in _RESAMPLING else None

        def limits_of(single: Any) -> Any:
            aeps = np.asarray(single.aeps, dtype=np.float64)
            level = float(a["beta_level"])
            target = single.targets[0]
            if uncertainty == "bootstrap":
                from stochastics.postprocess.uncertainty.bootstrap import year_block_bootstrap

                return year_block_bootstrap(table, measure, years, levels=single.levels[0], aeps=aeps,
                                            seed=int(a["bootstrap_seed"]), n_replicates=int(a["bootstrap_replicates"]),
                                            target=target, level=level)
            if uncertainty == "jackknife":
                from stochastics.postprocess.uncertainty.jackknife import circular_jackknife

                # The jackknife reads its AEPs common to rare, whatever the order of the curves' grid (the product's
                # rows are matched to the grid by value).
                return circular_jackknife(table, measure, years, aeps=np.sort(aeps)[::-1].copy(),
                                          d=int(a["jackknife_d"]), level=level, target=target, experimental=True)
            if uncertainty == "storm-rate":
                from stochastics.postprocess.uncertainty.rate import storm_rate_limits

                return storm_rate_limits(single.realizations[0][0], measure, erl_years=erl,
                                         rate_c=float(a["rate_c"]), aeps=aeps, level=float(a["beta_level"]),
                                         erl_provenance=provenance, rate_c_provenance=str(a["rate_c_provenance"]))
            return beta_limits_at_erl(single.realizations[0][0], measure, erl_years=erl, aeps=aeps,
                                      level=float(a["beta_level"]), erl_provenance=provenance)

        products = []
        method = None
        for index, target in enumerate(targets):
            single = curves([target])
            with refusals(f"the {uncertainty} limits"):
                limits = limits_of(single)
                write_frequency_curves(directory / f"{stem}.target-{index:03d}.{uncertainty}",
                                       curves_table(single, limits),
                                       metadata_for(single, table, uncertainty=limits,
                                                    responses_sha256=responses_sha256,
                                                    generator="stochastics-plugin", generator_version=__version__))
            products.append({"target": target, "artifact": f"{stem}.target-{index:03d}.{uncertainty}.curves.parquet",
                             "statuses": list(getattr(limits, "statuses", ()))})
            method = limits.provenance.get("beta_method")
        if uncertainty == "beta-erl":
            diagnostics["beta_erl"] = {"erl_years": erl, "erl_provenance": provenance,
                                       "placeholder": "erl_years" not in a, "level": float(a["beta_level"]),
                                       "beta_method": None if method is None else str(method), "targets": products}
        elif uncertainty in _RESAMPLING:
            settings = ({"seed": int(a["bootstrap_seed"]), "replicates": int(a["bootstrap_replicates"])}
                        if uncertainty == "bootstrap" else {"d": int(a["jackknife_d"])})
            diagnostics[uncertainty] = {"experimental": True, "level": float(a["beta_level"]), **settings,
                                        "targets": products}
        else:
            from stochastics.postprocess.uncertainty.rate import RATE_QUALIFICATION_STATUS

            diagnostics["storm_rate"] = {"erl_years": erl, "erl_provenance": provenance, "rate_c": float(a["rate_c"]),
                                         "rate_c_provenance": str(a["rate_c_provenance"]),
                                         "level": float(a["beta_level"]), "qualification": RATE_QUALIFICATION_STATUS,
                                         "targets": products}
    if a.get("realization_curves"):
        from stochastics.postprocess.traces import write_realization_curves

        with refusals("writing the realization curves"):
            write_realization_curves(directory / stem, best)
        diagnostics["realization_curves"] = {"artifact": f"{stem}.realizations.parquet",
                                             "band_percentiles": list(grids.get("band_percentiles", []))}
    if a.get("events_table"):
        diagnostics["events_table"] = _write_events(table, directory, stem)
    if "reference_curves" in context.inputs:
        diagnostics["comparison"] = _comparison(context, best, directory, stem, table.mode)
    elif _given(a, _COMPARISON_SETTINGS):
        raise ConfigurationError(f"{', '.join(_given(a, _COMPARISON_SETTINGS))} set the comparison against a "
                                 "reference run; give the reference_curves input.")
    (directory / f"{stem}.diagnostics.json").write_text(
        json.dumps(diagnostics, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    context.summary.update({"measure": best.measure, "targets": len(best.targets), "mode": table.mode,
                            "events": record["events"], "uncertainty_method": a["uncertainty_method"]})


SPEC = ActionSpec("assemble-frequency", "Assemble the frequency curves of a run from its recipes and routed "
                  "responses.", run, precheck)
