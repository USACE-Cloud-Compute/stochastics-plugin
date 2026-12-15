# Placements and weights: `prepare`

`prepare` binds a storm catalog to a watershed and a transposition domain once, so the sampling jobs do not
repeat the work. It rasterizes both polygons on the catalog grid (`stochastics.geometry`), computes the valid
placements (every shift of the watershed that stays inside the domain, under the cover rule), prepares the
response kernels (`stochastics.transposition.kernels.ResponseKernels`) and writes the prepared-kernels cache
(contract `stochastics.transposition.prepared-kernels` 1.2). With an `EnumeratedDepthDesign` it also enumerates
every storm-placement depth and stores the design's strata; for any design the stratum masses are reported.

With a `normal_grid` input the catalog is first normalized by isopercentile ratios (`stochastics.normalization`)
and the kernels are prepared on the normalized catalog; the normalized blob and its record are written for
`sample-events` and `export-event` (see [stubs](../stubs.md), "Isopercentile normalization").

The design mathematics (the nominal storm-placement measure, the strata, the weights) is on the Stochastics
technical reference page "Storm-transposition designs".

## Inputs

| Data source | Content |
|---|---|
| `catalog` | the catalog blob |
| `watershed`, `transposition_domain` | GeoJSON polygons |
| `normal_grid` | optional: the normal grid raster of the isopercentile normalization |
| `study_bundle` | in place of the catalog and polygons: a study arm's folder (kind `study-bundle`), read and verified with `read_study_bundle`; the output is `bundle_receipt`, not a kernel cache |

With `study_bundle`, `prepare` writes `bundle_receipt`: the arm, the rate and how it was set, the storm law, every
bundle file's SHA-256 and the normalization record. A bundle whose catalog Stochastics normalized
(`applied_by: stochastics`) reaches HEC-HMS with no bias grid, because its storms are already scaled.

Key attributes:

| Attribute | Meaning | Default |
|---|---|---|
| `polygon_coordinate_reference_system` | CRS of the GeoJSON positions; reprojected to the catalog grid's CRS | `EPSG:4326` |
| `coverage_tolerance` | cover-rule tolerance of the valid placements | 1e-12 |
| `restrict_domain_to_observed_cells` | drop catalog cells without observations from the domain | true |
| `transposition_design` | a design dictionary (`UniformTranspositionDesign`, `EnumeratedDepthDesign`, `ParametricTranspositionDesign`) | none |
| `include_enumeration` | store the whole-block enumeration without an enumerated-depth design | false |
| `normalization_applied_by`, `normalization_ratio_direction`, `normal_grid_*` | the normalization's settings | |

`sample-events` must bind the same polygons with the same CRS, tolerance and restriction, or it refuses the cache.

## Worked payload

`payloads/prepare.payload.json` (abridged; the fixture's polygons use a test CRS token):

```json
{
  "inputs": [
    {"name": "catalog", "paths": {"default": "{ATTR::scenario}/data/catalog/synthetic-six-storm.stormcat"}, "store_name": "FFRD"},
    {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed.geojson"}, "store_name": "FFRD"},
    {"name": "transposition_domain", "paths": {"default": "{ATTR::scenario}/data/geometry/transposition-domain.geojson"}, "store_name": "FFRD"}
  ],
  "outputs": [
    {"name": "prepared", "paths": {
      "default": "{ATTR::scenario}/{ATTR::output_root}/prepare/six-storm.prepared.npz",
      "summary": "{ATTR::scenario}/{ATTR::output_root}/prepare/prepare-summary.json"}, "store_name": "FFRD"}
  ],
  "actions": [
    {"name": "prepare", "type": "prepare", "attributes": {
      "polygon_coordinate_reference_system": "TEST",
      "transposition_design": "{\"type\": \"UniformTranspositionDesign\", \"strata_count\": 2}"}}
  ]
}
```

`payloads/isopercentile.payload.json` normalizes a catalog in `prepare` and exports its events.

## Outputs

| Output path key | Content |
|---|---|
| `prepared/default` | the prepared-kernels cache `.npz` (with the enumeration and the enumerated-depth design when requested) |
| `prepared/summary` | a JSON summary: placement counts, the design's stratum masses |
| `normalized_catalog/default`, `normalized_catalog/record` | with `normal_grid`: the normalized blob and its record (`stochastics.normalization.isopercentile` 2.0 (1.0 read)) |

## Refusals

- The `normalized_catalog` output without the `normal_grid` input, or the reverse: exit 2.
- Normalizing a catalog that already carries a climatology adjustment: exit 2.
- An invalid design dictionary, polygons that leave no valid placement, a normal grid that does not cover the
  widened catalog grid: exit 2 or 3 as Stochastics classifies the refusal (configuration or input).

## Next

`sample-events` reads `prepared/default` (optional: without it, it prepares the kernels itself) and the same
catalog, or the normalized one.
