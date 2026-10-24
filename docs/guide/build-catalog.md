# Storm catalog: `build-catalog`

`build-catalog` builds the storm catalog blob (contract `pyhydrologics.forcing.catalog-blob`) that every
storm-transposition step reads.

| `catalog_source` | Stochastics calls | What happens |
|---|---|---|
| `aorc-archive` (default) | `stochastics archive fetch`, `stats`, `rank`, `catalog` | AORC precipitation is read over the scan geometry; every candidate window of `storm_duration_hours` (one start every `check_every_hours`) gets its basin statistics; windows are ranked, separated by the duration plus `ranking_buffer_hours`, and the top `storm_count` are extracted through the sampling map |
| `stormhub-tree` | `stochastics.catalog.readers.read_stormhub_catalog`, `write_catalog_blob` | a stormhub event tree (a zip of its rank directories) becomes a blob |

Forced dates (`forced_dates`, `forced_mode`) put chosen historical storms into the catalog: `enter` adds them and
ranks the rest around them, `replace-candidates` ranks only the windows the forced dates admit. The catalog's
arrival rate follows from `record_years` (the storms per year of the record the storms were identified in), or,
with forced storms, from `forced_arrival_rate`.

The action also publishes the AORC chunk cache once (`catalog/aorc_cache`), with the storms' 2-m temperature
chunks when `include_temperature_chunks` is set, so `export-event` can build DSS grids without re-reading the
archive, and optionally the stormhub-compatible STAC tree (`catalog/stac`).

## Inputs

| Data source | Content |
|---|---|
| `domain` (`geometry`, `sampling_map`) | `aorc-archive`: the `build-domain` outputs |
| `stormhub_events` | `stormhub-tree`: the event tree as a zip |
| `watershed`, `transposition_domain` | longitude-latitude GeoJSON, for the `stac` output |

Key attributes:

| Attribute | Meaning | Default |
|---|---|---|
| `record_years` | record length the storms were identified in, years (required) | |
| `first_window_start`, `last_window_start` | first and last window start, `YYYY-MM-DDTHH` (required for `aorc-archive`) | |
| `storm_count` | top-ranked storms to keep (required for `aorc-archive`) | |
| `storm_duration_hours`, `check_every_hours` | window length and spacing | 72, 24 |
| `ranking_minimum_mean_inches`, `ranking_buffer_hours`, `ranking_profile` | ranking rules; `stormhub-6819c65` reproduces stormhub's ranking and tie order | 1.0, 24, `stormhub-6819c65` |
| `confirm_archive_download` | allow the chunk download (the budget is logged first) | false |
| `aorc_source`, `archive_base_url` | the public NOAA bucket or a signed credentialed mirror | `noaa-anonymous` |
| `stac_created_time` | required with the `stac` output, so the tree is byte-stable | |

## Worked payload

`payloads/build-catalog.payload.json` (abridged): one month of AORC, the top two storms, with the chunk cache.

```json
{
  "inputs": [
    {"name": "domain", "paths": {
      "geometry": "{ATTR::scenario}/{ATTR::output_root}/domain/trinity.geometry",
      "sampling_map": "{ATTR::scenario}/{ATTR::output_root}/domain/trinity.shg4k"}, "store_name": "FFRD"}
  ],
  "outputs": [
    {"name": "catalog", "paths": {
      "default": "{ATTR::scenario}/{ATTR::output_root}/catalog/trinity.catalog",
      "reports": "{ATTR::scenario}/{ATTR::output_root}/catalog/reports",
      "aorc_cache": "{ATTR::scenario}/{ATTR::output_root}/catalog/aorc-cache"}, "store_name": "FFRD"}
  ],
  "actions": [
    {"name": "build-catalog", "type": "build-catalog", "attributes": {
      "catalog_source": "aorc-archive", "catalog_name": "trinity", "record_years": "1",
      "first_window_start": "2022-11-01T00", "last_window_start": "2022-11-28T00", "storm_count": "2",
      "confirm_archive_download": "true", "include_temperature_chunks": "true"}}
  ]
}
```

`payloads/catalog-stac.payload.json` adds the STAC tree.

## Outputs

| Output path key | Content |
|---|---|
| `catalog/default` | the catalog blob `<catalog_name>.catalog` |
| `catalog/reports` | ranking and statistics reports |
| `catalog/aorc_cache` | the AORC chunk cache (directory), published once |
| `catalog/forced_storms` | with `forced_dates`: the forced-storms record |
| `catalog/stac` | with `stac_created_time`: the STAC tree (`catalog.json`, the domain items, the event collections) |

## Refusals

- AORC-only attributes or outputs (`aorc_source`, the windows, `aorc_cache`, `stac`) with `stormhub-tree`;
  `forced_arrival_rate` without `forced_dates` or with `replace-candidates`; the `forced_storms` output without
  `forced_dates`; a missing `domain` or `stormhub_events` input for its source: exit 2.
- `confirm_archive_download: false` when chunks must be downloaded: exit 2.
- A stormhub zip with an unsafe path or no rank directories; a forced-storms record that does not describe the
  blob written: exit 3.

## Next

`prepare`, `sample-events` and `resample-catalog` read `catalog/default`; `export-event` reads the catalog, the
`aorc_cache` and the `stac` tree.
