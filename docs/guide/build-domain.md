# Transposition domain: `build-domain`

`build-domain` builds the transposition-domain artifacts of a watershed. It runs once per study, before the
catalog.

| `domain_method` | Stochastics calls | Produces |
|---|---|---|
| `scan-geometry` (default) | `stochastics gridded geometry`, `stochastics gridded sampling-map` | the AORC scan geometry (`<geometry_name>.geometry`) and its 4-km SHG sampling map (`<geometry_name>.shg4k`), which `build-catalog` extracts storms through |
| `slam` | `stochastics.domain.build_transposition_domains` over the AORC record, `write_domain_geojson` | SLAM transposition domains (format `stochastics.domain.transposition-domain` 1.0) with the run metadata |

A SLAM domain file can then be the `transposition_domain` of a `scan-geometry` run: `transposition_domain_selection`
names the domain to build on (`similarity:mean:2`, `significance:0.05`, ...).

## Inputs

| Data source | Content |
|---|---|
| `watershed` | the watershed polygon, GeoJSON |
| `transposition_domain` | `scan-geometry`: the transposition-domain polygon, GeoJSON, or a SLAM domain file with `transposition_domain_selection` |
| `aorc_cache` | `slam` with `aorc_chunk_source: cache-input` only: a chunk cache holding the search window |

Key attributes (all in `build-domain.schema.json`):

| Attribute | Meaning | Default |
|---|---|---|
| `geometry_name` | artifact name | `domain` |
| `storm_duration_hours` | the sampling map's window (`scan-geometry`) or SLAM's annual-maximum duration | 72 |
| `build_sampling_map` | also build the 4-km sampling map | true |
| `confirm_archive_download` | allow the AORC download the method needs; the budget report is logged either way | false |
| `archive_base_url`, `aorc_source` | the AORC archive root, or a signed credentialed mirror | the public NOAA bucket |
| `record_first_year`, `record_last_year` | `slam`: the AORC record (required) | |
| `domain_mode`, `domain_values`, `domain_composite` | `slam`: `SIM` similarity multiples of the watershed area, `SIG` significance levels, or `none` | `SIM` |
| `compatibility`, `domain_bootstrap_seed` | `slam`: `corrected` (draws the bootstrap from the run-level seed) or `slam-compatible` (reproduces SLAM-SIGSIM, its fixed seed included) | `corrected` |

## Worked payload

`payloads/build-domain.payload.json` (abridged):

```json
{
  "inputs": [
    {"name": "transposition_domain", "paths": {"default": "{ATTR::scenario}/data/geometry/transposition-domain-wgs84.geojson"}, "store_name": "FFRD"},
    {"name": "watershed", "paths": {"default": "{ATTR::scenario}/data/geometry/watershed-wgs84.geojson"}, "store_name": "FFRD"}
  ],
  "outputs": [
    {"name": "domain", "paths": {
      "geometry": "{ATTR::scenario}/{ATTR::output_root}/domain/trinity.geometry",
      "sampling_map": "{ATTR::scenario}/{ATTR::output_root}/domain/trinity.shg4k"}, "store_name": "FFRD"}
  ],
  "actions": [
    {"name": "build-domain", "type": "build-domain",
     "attributes": {"geometry_name": "trinity", "confirm_archive_download": "true", "storm_duration_hours": "72"}}
  ]
}
```

`payloads/build-domain-slam.payload.json` builds SLAM domains, and `payloads/build-domain-from-slam.payload.json`
builds the scan geometry on one of them.

## Outputs

| Output path key | Content |
|---|---|
| `domain/geometry` | the scan geometry directory |
| `domain/sampling_map` | the 4-km SHG sampling map directory |
| `slam`: `domain/transposition_domains`, `domain/run_metadata` | the domains GeoJSON and the run record |

## Refusals

- `confirm_archive_download: false` with a method that must download refuses with exit 2 after logging the
  download budget.
- `slam` without `record_first_year` and `record_last_year`; `aorc_chunk_source: cache-input` with download
  settings: exit 2 (schema).
- Attributes of the other method (for example `domain_mode` with `scan-geometry`); `build_sampling_map` and the
  declared `domain/sampling_map` output disagreeing: exit 2.
- A SLAM domain file as `transposition_domain` without `transposition_domain_selection`, a selection the file does
  not hold or a malformed one, and a selection on a plain GeoJSON polygon: exit 2. A domain file of another
  format version, or a selection that matches more than one domain: exit 3.
- Unreadable inputs: exit 3; store or archive outages: exit 4.

## Next

`build-catalog` reads `domain` (`geometry`, `sampling_map`); `export-event` reads the same `domain` for the DSS
grids and the RainyDay archive.
