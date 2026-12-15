# The six-storm fixture

A tiny committed study the action tests and the sample payloads run on.

| File | Content |
|---|---|
| `synthetic-six-storm.stormcat` | The synthetic six-storm catalog blob of the Stochastics test fixtures, copied byte for byte from `tests/fixtures/inputs/catalogs/` of Stochastics `v0.1.0` (0BSD). Content fingerprint `cfe6538a4242462d0b28d73afbda91993cb33d7d49a14790e66fb0d4247b5797`; file SHA-256 `85fdb66216baa05b826c4170fe0d9e684a8cc0ee04f2d46a339964a5ba2542ff`. Grid: 5 rows by 6 columns of 2 by 3 units, origin (-500, 250), CRS token `TEST`. |
| `watershed.geojson` | The watershed polygon in the catalog's `TEST` coordinates: a quarter of cell 14 and all of cell 15, the kernels-fixture watershed of the goldens. |
| `transposition-domain.geojson` | The domain polygon in `TEST` coordinates: rows 0 to 3 whole and 60 % of row 4, the kernels-fixture domain. |
| `fragility-curves.json` | A synthetic fragility-curve plugin model (the `locations` JSON `stochastics.fragility.readers.read_plugin_curves` reads): location `Levee A` with an overtopping and a seepage curve against stage in feet, toe 1000 ft and top 1012 ft. The values are synthetic. |
| `seeds.json` | Two CC events as `seed-generator-plugin` writes its file output (an array of `{"seeds": {plugin: {event_seed, block_seed, realization_seed}}}`); the values are synthetic. |

The payloads set `polygon_coordinate_reference_system` to `TEST`, so no reprojection happens.
