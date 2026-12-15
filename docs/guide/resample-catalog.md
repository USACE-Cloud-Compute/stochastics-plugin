# Catalog knowledge uncertainty: `resample-catalog`

`resample-catalog` draws catalog knowledge-uncertainty realizations: a year-block bootstrap of the storm catalog
(`stochastics.catalog.bootstrap.StormCatalogSource` through `stochastics.knowledge.outer_loop.draw_knowledge`,
stream `Catalog.Uncertainty`). Each realization resamples the catalog's observation years with replacement and
records, per realization, the multiset of storms it holds, the rate scale of the resampled record and the basin
rate `lambda_basin = p * operative arrival rate * rate scale`. The tables are the recipe's realization and chain
tables, so a consumer can apply them to a recipe's realizations or study the spread of the catalog itself.

`sample-events` with `catalog_uncertainty: year-block-bootstrap` makes the same draws inside a `FullUncertainty`
storm-transposition recipe; this action produces them on their own.

## Inputs

| Data source | Content |
|---|---|
| `catalog` | the catalog blob |

| Attribute | Meaning | Default |
|---|---|---|
| `realization_count` | realizations to draw (required) | |
| `resampling_method` | the scheme | `year-block-bootstrap` |
| `basin_hit_probability` | p of the basin rate | 1 |
| `seed_source`, `master_seed` | every realization from one master seed (`master_seed` required) | `master-seed` |

## Worked payload

`payloads/resample-catalog.payload.json` (abridged):

```json
{
  "inputs": [{"name": "catalog", "paths": {"default": "{ATTR::scenario}/data/catalog/synthetic-six-storm.stormcat"}, "store_name": "FFRD"}],
  "outputs": [{"name": "catalog_realizations", "paths": {"default": "{ATTR::scenario}/{ATTR::output_root}/catalog-realizations"}, "store_name": "FFRD"}],
  "actions": [{"name": "resample-catalog", "type": "resample-catalog",
               "attributes": {"realization_count": "4", "master_seed": "2026"}}]
}
```

## Outputs

`catalog_realizations` (directory): the realization table (rate scale, `lambda_basin`) and the chain table (each
realization's storm multiset), with the `.files.json` index.

## Refusals

- No `master_seed`; the retired `seed_source: seeds-json`: exit 2 (schema). A cloud-compute run draws its catalog
  realizations once, in its planner (`sample-events` with `catalog_uncertainty`), and its event jobs read them from
  the planned recipe.

## Next

The realization tables are read by the post-processor or a consumer that applies catalog variants. In the local
loop `resample-catalog` depends on `prepare` only to keep the manifest in the dependency graph.
