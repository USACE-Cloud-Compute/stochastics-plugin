"""``resample-catalog``: draw the catalog knowledge-uncertainty realizations of a storm catalog.

Engine calls: ``stochastics.catalog.blob.load_blob``, ``StormCatalogSource`` with
``stochastics.knowledge.outer_loop.draw_knowledge`` (stream ``Catalog.Uncertainty`` of the master seed, the
engine's seeding), ``realization_table`` and ``chain_table``, written with ``stochastics.recipe.parquet``'s
``arrow_table`` and ``write_parquet`` (the recipe's ``realizations.parquet`` and ``chains.parquet`` members, the
same tables a ``FullUncertainty`` recipe carries). ``resample.json`` records the method, the seed, the catalog
fingerprint, the replicate rate scales and rates, and the streams drawn.
"""

from __future__ import annotations

import json

from stochastics_plugin.actions._engine import load_catalog
from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, ActionSpec, refusals
from stochastics_plugin.seeds import read_seed_set, require_cc_per_event_generator

__all__ = ["SPEC", "run"]


def run(context: ActionContext) -> None:
    """Draw the realizations and write their tables."""
    a = context.attributes
    if a["seed_source"] == "seeds-json":
        seeds_path = context.optional_input("seeds")
        if seeds_path is None:
            raise ConfigurationError("seed_source 'seeds-json' needs the seeds input.", data_source="seeds")
        seeds = read_seed_set(seeds_path, a["seeds_plugin_name"], a["event_number"], a["first_event_number"])
        context.summary["seeds"] = seeds.as_dict()
        require_cc_per_event_generator("resample-catalog with seed_source 'seeds-json'")

    from stochastics.catalog.bootstrap import StormCatalogSource
    from stochastics.knowledge.outer_loop import KnowledgeConfig, chain_table, draw_knowledge, realization_table
    from stochastics.recipe.parquet import arrow_table, write_parquet

    catalog, _, _ = load_catalog(context.input("catalog"))
    probability = float(a["basin_hit_probability"])
    count = int(a["realization_count"])
    master_seed = int(a["master_seed"])
    with refusals("the catalog bootstrap"):
        config = KnowledgeConfig(catalog_uncertainty=StormCatalogSource(), catalog=catalog,
                                 lambda_basin=probability * float(catalog.operative_arrival_rate),
                                 basin_hit_probability=probability)
        draws = draw_knowledge(config, count, master_seed)
        realizations = realization_table(draws)
        chains = chain_table(draws)
    metadata = {"producer": "stochastics-plugin resample-catalog", "catalog_fingerprint": catalog.content_fingerprint,
                "master_seed": str(master_seed), "streams": ",".join(draws.streams)}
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
    (directory / "resample.json").write_text(json.dumps(document, indent=2, sort_keys=True) + "\n",
                                             encoding="utf-8", newline="\n")
    context.summary.update({"realization_count": count, "catalog_content_fingerprint": catalog.content_fingerprint})


SPEC = ActionSpec("resample-catalog", "Draw catalog knowledge-uncertainty realizations (year-block bootstrap).",
                  "HYDRO-4006", run)
