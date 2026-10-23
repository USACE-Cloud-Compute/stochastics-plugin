"""``resample-catalog``: draw the catalog knowledge-uncertainty realizations of a storm catalog.

Engine calls: ``stochastics.catalog.blob.load_blob``, ``StormCatalogSource`` in
``KnowledgeConfig.storm_transposition`` (the base rate ``p * lambda`` the generators record) with
``stochastics.knowledge.outer_loop.draw_knowledge`` (stream ``Catalog.Uncertainty`` of the master seed, the
engine's seeding), ``realization_table`` and ``chain_table``, written with ``stochastics.recipe.parquet``'s
``arrow_table`` and ``write_parquet`` (the recipe's ``realizations.parquet`` and ``chains.parquet`` members, the
same tables a ``FullUncertainty`` recipe carries). ``resample.json`` records the method, the seed, the catalog
fingerprint, the replicate rate scales and rates, and the streams drawn.

``seed_source`` ``seeds-json`` draws one realization, the CC event's: ``stochastics.recipe.sst.cc_knowledge_draws``
with the event's seeds (``CloudComputeSeeds.from_seed_set``; every stream from ``realization_seed``) and position
(``realization_index`` of ``realization_count`` from the offset ``event_number - first_event_number`` over
``events_per_realization``), the same draw every event of that realization makes. The realization seed is read, so
seed-generator's realization of the event must be the plugin's (``cc_runs.check_seed_generator_alignment``).
"""

from __future__ import annotations

import json
from typing import Any

from stochastics_plugin.actions._engine import load_catalog
from stochastics_plugin.cc_runs import cc_position, check_run_alignment, read_cc_seeds
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec, refusals

__all__ = ["SPEC", "precheck", "run"]


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse a CC event outside the run, and the per-event attributes without seeds-json (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a request the action refuses (exit 2); a stub is an ``UnsupportedRequestError``.
    """
    if attributes["seed_source"] == "seeds-json":
        if "events_per_realization" not in attributes:
            raise ConfigurationError("seed_source 'seeds-json' needs events_per_realization (the CC events of one "
                                     "realization) to place the event in its realization.")
        cc_position(int(attributes["event_number"]), int(attributes["first_event_number"]),
                    int(attributes["events_per_realization"]), int(attributes["realization_count"]))
        check_run_alignment(int(attributes["event_number"]), int(attributes["first_event_number"]),
                            events_per_realization=int(attributes["events_per_realization"]),
                            seed_generator_events_per_realization=attributes.get(
                                "seed_generator_events_per_realization"))
        return
    stray = [name for name in ("events_per_realization", "seed_generator_events_per_realization")
             if name in attributes]
    if stray:
        raise ConfigurationError(f"{', '.join(stray)} belong to seed_source 'seeds-json'.")


def run(context: ActionContext) -> None:
    """Draw the realizations (or the CC event's one realization) and write their tables.

    Parameters
    ----------
    context : ActionContext
        The ``resample-catalog`` context: the ``catalog`` input (and ``seeds``) and the ``catalog_realizations`` output.
    """
    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.knowledge.outer_loop import KnowledgeConfig, chain_table, draw_knowledge, realization_table
    from stochastics.recipe.parquet import arrow_table, write_parquet
    from stochastics.recipe.sst import cc_knowledge_draws

    a = context.attributes
    precheck(a)
    per_event = a["seed_source"] == "seeds-json"
    catalog, _, _ = load_catalog(context.input("catalog"))
    probability = float(a["basin_hit_probability"])
    count = int(a["realization_count"])
    master_seed = None if per_event else int(a["master_seed"])
    seeds = event = None
    if per_event:
        position = cc_position(int(a["event_number"]), int(a["first_event_number"]),
                               int(a["events_per_realization"]), count)
        seeds, event = read_cc_seeds(context, position, None, realization_seed_used=True)
    with refusals("the catalog bootstrap"):
        config = KnowledgeConfig.storm_transposition(catalog, probability, catalog_uncertainty=StormCatalogSource())
        draws = cc_knowledge_draws(config, seeds, event) if per_event else draw_knowledge(config, count, master_seed)
        realizations = realization_table(draws)
        chains = chain_table(draws)
    seed_text = f"cc-per-event realization_seed {seeds.realization_seed}" if per_event else str(master_seed)
    metadata = {"producer": "stochastics-plugin resample-catalog", "catalog_fingerprint": catalog.content_fingerprint,
                "master_seed": seed_text, "streams": ",".join(draws.streams)}
    directory = context.output("catalog_realizations")
    digests = {
        "realizations.parquet": write_parquet(directory / "realizations.parquet",
                                              arrow_table(realizations, {**metadata, "member": "realizations"})),
        "chains.parquet": write_parquet(directory / "chains.parquet", arrow_table(chains, {**metadata,
                                                                                         "member": "chains"})),
    }
    document = {
        "method": a["resampling_method"], "realization_count": count, "master_seed": master_seed,
        "streams": list(draws.streams), "catalog_content_fingerprint": catalog.content_fingerprint,
        "operative_arrival_rate": float(catalog.operative_arrival_rate), "basin_hit_probability": probability,
        "storm_count": len(catalog.storms), "rate_scale": [float(v) for v in draws.rate_scale],
        "lambda_basin": [float(v) for v in draws.lambda_basin], "members": digests,
    }
    if per_event:
        document.update({"stream_layout": "cc-per-event", "cc_seeds": seeds.to_document(),
                         "cc_event": event.to_document()})
    (directory / "resample.json").write_text(json.dumps(document, indent=2, sort_keys=True) + "\n",
                                             encoding="utf-8", newline="\n")
    context.summary.update({"realization_count": count, "catalog_content_fingerprint": catalog.content_fingerprint})


SPEC = ActionSpec("resample-catalog", "Draw catalog knowledge-uncertainty realizations (year-block bootstrap).",
                  run, precheck)
