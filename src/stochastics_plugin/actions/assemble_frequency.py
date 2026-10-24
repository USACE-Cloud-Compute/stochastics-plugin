"""``assemble-frequency``: the fan-in of a run, frequency curves from its recipe and its routed responses.

The action is a thin layer over ``stochastics.postprocess`` (``docs/design/assemble-frequency-input-contract.md``):

- the events: a whole-run recipe (``recipe``, ``stochastics.recipe.parquet.read_recipe``) or the one-row recipes
  of a ``cc-per-event`` run (``event_recipes``, fetched for every event number of the run from a key template);
- the responses: ``stochastics.responses`` 1.0 Parquet (``responses`` for a whole run, ``event_responses`` per CC
  event) or hms-runner's peak table of one exported duration (``peaks`` merged over the run, ``event_peaks`` per
  CC event; ``peak_duration_steps``), which ``stochastics_plugin.actions._peaks`` lays over the recipe as responses;
- the table: ``stochastics.postprocess.table.EventTable.from_recipe`` for a whole run, and for a CC run
  ``stochastics_plugin.cc_runs.gather_cc_events`` with ``stochastics.postprocess.cc_events`` (failed jobs from the
  optional ``job_statuses``; absent events rebuilt only where the engine can);
- the IID events (``iid-event`` scope) enter Poisson synthetic years. A recipe generated over synthetic years
  carries them (``year_id``, ``counts.synthetic_years``; Stochastics draws the counts), and a cloud-compute run's
  CC events carry their years for the fan-in. A recipe of a fixed event count carries none: the optional
  ``poisson_year_counts`` input is the explicit override that gives the count of every synthetic year (empty years
  included), the events filling the years in recipe row order as ``stochastics.sampling.annual.accumulate_years``
  lays them; it is refused beside a recipe that carries its years;
- the measure: ``stochastics.postprocess.measures`` (``StratifiedAnnual``, ``AnnualMaximum``, ``PoissonEvents``;
  ``auto`` follows the recipe's weight scope), with the ordinary or self-normalized importance-sampling estimator,
  the plotting positions and the inversion of the annual reads;
- the curves: ``stochastics.postprocess.assemble.assemble`` (or ``assemble_cc_events``), written in the
  frequency-curve results contract 1.3 (``curves_table``, ``metadata_for``, ``write_frequency_curves``);
- the optional Beta limits at an equivalent record length given as an input
  (``stochastics.postprocess.uncertainty.beta.beta_limits_at_erl``), one artifact per target;
- a diagnostics document: the measure, the Kish effective sample size of every realization's event weights
  (``stochastics.postprocess.errors.kish_effective_sample_size``), the missing and absent events, and the Beta
  inputs with their provenance.

Every computation is a Stochastics call; this module reads the inputs and routes them.
"""

from __future__ import annotations

import dataclasses
import hashlib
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

DIAGNOSTICS_CONTRACT = ("stochastics-plugin.assemble-frequency.diagnostics", "1.0")
"""The identifier and version of the diagnostics document."""

_WHOLE_RUN = ("recipe",)
_PER_EVENT = ("event_recipes",)
_RESPONSE_SOURCES = ("responses", "peaks", "event_responses", "event_peaks")


def _peak_duration(context: ActionContext) -> str:
    """The exported duration of the peak tables, in model time steps (``peak_duration_steps``)."""
    if "peak_duration_steps" not in context.attributes:
        raise ConfigurationError("A peak table input needs peak_duration_steps, the duration hms-runner exported it "
                                 "for.")
    return str(int(context.attributes["peak_duration_steps"]))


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
        ``erl_years`` without its provenance, or a per-event layout without its counts.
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
    beta = _given(a, ("erl_years", "erl_provenance", "beta_level", "beta_hit_fraction", "beta_rate",
                      "beta_saturation"))
    if a["uncertainty_method"] == "none" and beta:
        raise ConfigurationError(f"{', '.join(beta)} belong to uncertainty_method 'beta-erl'.")
    if "erl_years" in a and "erl_provenance" not in a:
        raise ConfigurationError("erl_years is an input the post-processor never estimates: give erl_provenance, "
                                 "where it came from.")
    if "erl_provenance" in a and "erl_years" not in a:
        raise ConfigurationError("erl_provenance describes an erl_years input; give erl_years.")
    if "events_per_realization" in a or "realization_count" in a:
        run_event_numbers(a)


def _measure(attributes: dict[str, Any], weight_scope: str) -> Any:
    """The measure the attributes and the table's weight scope select."""
    from stochastics.postprocess import measures

    a = attributes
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
                                             is_logarithmic=bool(a["log_levels"]))
        if name == "poisson-events":
            return measures.PoissonEvents(normalization=a["normalization"], is_logarithmic=bool(a["log_levels"]))
        return measures.AnnualMaximum(positions=a.get("plotting_positions", "weibull"),
                                      normalization=a["normalization"],
                                      inversion=a.get("inversion", "plotting-position"))


def _files_sha256(paths: list[Path]) -> str:
    """The SHA-256 of the responses files' digests in order (one file: its own digest)."""
    from stochastics.results import file_sha256

    digests = [file_sha256(path) for path in paths]
    if len(digests) == 1:
        return digests[0]
    return hashlib.sha256("\n".join(digests).encode("ascii")).hexdigest()


def _files(directory: Path) -> list[Path]:
    """The files of a fetched input directory, in name order."""
    return sorted(path for path in directory.rglob("*") if path.is_file())


def _merged_peaks(context: ActionContext) -> dict[str, Any]:
    """The merged peak table of the ``peaks`` input, by its duration."""
    return {_peak_duration(context): _peaks.read_peak_table(context.input("peaks"), "peaks")}


def _event_numbers_of(recipe: Any, offset: int) -> np.ndarray:
    """The ``storms.csv`` event number of each row of a whole-run recipe: ``event_index + offset``."""
    return np.asarray(recipe.events()["event_index"], dtype=np.int64) + int(offset)


def _converted(recipe: Any, tables: dict[str, Any], numbers: np.ndarray, attributes: dict[str, Any]) -> Any:
    """Lay peak tables over a recipe (``_peaks.responses_from_peak_tables``)."""
    with reading_input("peaks"):
        return _peaks.responses_from_peak_tables(recipe, tables, numbers, units=attributes["peak_units"],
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


def _whole_run(context: ActionContext) -> tuple[Any, list[Path], dict[str, Any]]:
    """The event table of a whole-run recipe and its responses."""
    from stochastics.postprocess.table import EventTable
    from stochastics.recipe.parquet import read_recipe
    from stochastics.responses.parquet import read_responses

    a = context.attributes
    with reading_input("recipe"):
        recipe = read_recipe(context.input("recipe"))
    if "responses" in context.inputs:
        path = context.input("responses")
        files = [path] if path.is_file() else _files(path)
        with reading_input("responses"):
            responses = read_responses([str(p) for p in files])
    else:
        tables = _merged_peaks(context)
        files = [context.input("peaks")]
        numbers = _event_numbers_of(recipe, int(a["event_number_offset"]))
        _check_peak_numbers(tables, set(numbers.tolist()))
        responses = _converted(recipe, tables, numbers, a)
    with reading_input("responses"):
        table = EventTable.from_recipe(recipe, responses, targets=a.get("targets"))
    if table.weight_scope == "iid-event":
        table = _with_poisson_years(context, table)
    return table, files, {"layout": "whole-run", "events": int(len(table.event_index))}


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


def _per_event(context: ActionContext) -> tuple[Any, list[Path], dict[str, Any]]:
    """The event table of a ``cc-per-event`` run (``gather_cc_events``) and its responses."""
    from stochastics.recipe.parquet import read_recipe
    from stochastics.responses.parquet import write_responses

    from stochastics_plugin.cc_runs import gather_cc_events

    a = context.attributes
    if "poisson_year_counts" in context.inputs:
        raise ConfigurationError("A cloud-compute run's CC events carry their own synthetic years; "
                                 "poisson_year_counts overrides only a whole-run recipe of a fixed event count.",
                                 data_source="poisson_year_counts")
    numbers = run_event_numbers(a)
    recipes = context.input("event_recipes")
    converted = context.work_directory / "converted-responses"
    files: list[Path] = []
    merged = _merged_peaks(context) if "peaks" in context.inputs else None
    if merged is not None:
        _check_peak_numbers(merged, set(numbers))
        files.append(context.input("peaks"))

    def recipe_of(number: int) -> Path | None:
        path = recipes / str(number)
        return path if path.is_dir() else None

    def responses_of(number: int) -> Path | None:
        if "event_responses" in context.inputs:
            found = _files(context.inputs["event_responses"]["default"] / str(number))
            files.extend(found)
            return found[0] if found else None
        tables = merged
        if tables is None:
            found = _files(context.input("event_peaks") / str(number))
            if not found:
                return None
            files.extend(found)
            tables = {_peak_duration(context): _peaks.read_peak_table(found[0], "event_peaks")}
        if not any(number in table.rows for table in tables.values()):
            return None
        with reading_input("event_recipes"):
            recipe = read_recipe(recipes / str(number))
        responses = _converted(recipe, tables, np.full(recipe.events().rows, number, dtype=np.int64), a)
        path = converted / f"{number}.responses.parquet"
        path.parent.mkdir(parents=True, exist_ok=True)
        with refusals("writing the converted responses"):
            write_responses(path, responses)
        return path

    for number in numbers:
        path = recipe_of(number)
        if path is None:
            continue
        with reading_input("event_recipes"):
            recipe = read_recipe(path)
        if "cc_event" not in (recipe.manifest.configuration or {}):
            raise ConfigurationError(
                f"CC event {number}'s recipe (design {recipe.manifest.design!r}) carries no position in its run "
                "(configuration.cc_event): generate the event-sampler CC events with synthetic_years, whose recipes "
                "carry it.", data_source="event_recipes")
        break
    gathered = gather_cc_events(numbers, int(a["first_event_number"]), int(a["events_per_realization"]),
                                int(a["realization_count"]), recipe_of, responses_of,
                                job_statuses=_job_statuses(context))
    run = gathered.table(targets=a.get("targets"))
    record = {"layout": "cc-per-event", "events": len(numbers),
              "absent_event_numbers": gathered.absent_event_numbers,
              "missing_response_event_numbers": gathered.missing_response_event_numbers,
              "failed_events": [list(pair) for pair in gathered.failed_events]}
    return run, files, record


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


def run(context: ActionContext) -> None:
    """Assemble the frequency curves of the run and write them with the diagnostics.

    Parameters
    ----------
    context : ActionContext
        The ``assemble-frequency`` context: the events, the responses and the ``frequency_curves`` output.
    """
    from stochastics.postprocess.assemble import assemble
    from stochastics.postprocess.cc_events import CcEventTable, assemble_cc_events
    from stochastics.postprocess.results import curves_table, metadata_for, write_frequency_curves
    from stochastics.postprocess.uncertainty.beta import beta_limits_at_erl

    a = context.attributes
    precheck(a)
    whole = [name for name in _WHOLE_RUN if name in context.inputs]
    per_event = [name for name in _PER_EVENT if name in context.inputs]
    responses = [name for name in _RESPONSE_SOURCES if name in context.inputs]
    if len(whole) + len(per_event) != 1:
        raise ConfigurationError("Give exactly one of the inputs recipe (a whole run) and event_recipes (a "
                                 "cc-per-event run).", data_source="recipe")
    allowed = ("responses", "peaks") if whole else ("event_responses", "event_peaks", "peaks")
    if len(responses) != 1 or responses[0] not in allowed:
        raise ConfigurationError(f"Give exactly one responses input of {', '.join(allowed)}; got "
                                 f"{', '.join(responses) or 'none'}.", data_source=responses[0] if responses else None)
    if whole:
        source, files, record = _whole_run(context)
        table = source
    else:
        source, files, record = _per_event(context)
        table = source.table
        record.update({key: value for key, value in source.provenance.items() if key != "events_fingerprint"})
    measure = _measure(a, table.weight_scope)
    grids = _grids(a)
    targets = list(a["targets"]) if "targets" in a else list(table.targets)

    def curves(selected: list[str] | None = None) -> Any:
        with refusals("the frequency-curve assembly"):
            if isinstance(source, CcEventTable):
                return assemble_cc_events(source, measure, targets=selected, **grids)
            return assemble(table, measure, targets=selected, **grids)

    directory = context.output("frequency_curves")
    stem = a["output_prefix"]
    responses_sha256 = _files_sha256(files) if files else ""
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
    if a["uncertainty_method"] == "beta-erl":
        if table.mode == "FullUncertainty":
            raise ConfigurationError("The Beta limits read the single best-estimate curve of a single pass; a "
                                     "FullUncertainty run carries an ensemble, and products are never stacked.")
        erl, provenance = (float(a["erl_years"]), str(a["erl_provenance"])) if "erl_years" in a else ERL_PLACEHOLDER
        if "erl_years" not in a:
            log.warning("beta-erl without erl_years: the placeholder %s years (%s) is used and recorded", erl,
                        provenance)
        rate = float(a["beta_rate"]) if "beta_rate" in a else math.nan
        products = []
        for index, target in enumerate(targets):
            single = curves([target])
            with refusals("the Beta limits"):
                limits = beta_limits_at_erl(single.realizations[0][0], measure, erl_years=erl,
                                            aeps=np.asarray(single.aeps, dtype=np.float64),
                                            level=float(a["beta_level"]), hit_fraction=float(a["beta_hit_fraction"]),
                                            rate=rate, saturation=float(a["beta_saturation"]),
                                            erl_provenance=provenance)
                write_frequency_curves(directory / f"{stem}.target-{index:03d}.beta-erl",
                                       curves_table(single, limits),
                                       metadata_for(single, table, uncertainty=limits,
                                                    responses_sha256=responses_sha256,
                                                    generator="stochastics-plugin", generator_version=__version__))
            products.append({"target": target, "artifact": f"{stem}.target-{index:03d}.beta-erl.curves.parquet",
                             "statuses": list(limits.statuses), "n_eff_events": float(limits.n_eff_events),
                             "basin_hit_rate": float(limits.basin_hit_rate)})
        diagnostics["beta_erl"] = {"erl_years": erl, "erl_provenance": provenance,
                                   "placeholder": "erl_years" not in a, "level": float(a["beta_level"]),
                                   "hit_fraction": float(a["beta_hit_fraction"]), "targets": products}
    (directory / f"{stem}.diagnostics.json").write_text(
        json.dumps(diagnostics, indent=2, sort_keys=True, allow_nan=False) + "\n", encoding="utf-8", newline="\n")
    context.summary.update({"measure": best.measure, "targets": len(best.targets), "mode": table.mode,
                            "events": record["events"], "uncertainty_method": a["uncertainty_method"]})


SPEC = ActionSpec("assemble-frequency", "Assemble the frequency curves of a run from its recipes and routed "
                  "responses.", run, precheck)
