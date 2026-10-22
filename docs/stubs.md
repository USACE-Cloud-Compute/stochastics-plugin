# Stubs: requests the engine cannot serve yet

The plugin computes nothing itself. Where Stochastics lacks the function a request needs, or the plugin has no
input contract yet for an engine function, the action raises `UnsupportedRequestError`: exit code 2
(configuration: unsupported request), a terminal log record naming the missing function and the HYDRO issue that
delivers it. Every stub except the `seeds.json` one is raised while the payload is validated, before any input is
fetched or any action runs; the `seeds.json` stub first reads and checks the seeds, so a malformed `seeds.json` is
still reported as an input error (exit code 3).

| Action | Request | Missing | HYDRO issue | Lights up when |
|---|---|---|---|---|
| `sample-events` | `seed_source: seeds-json` (the `cc-per-event` stream layout, split design §9.3) | A Stochastics generator of `cc-per-event` recipes: the composer of the folded stream names `f"{name}#{high}"` from `split_cc_seed` (the stream registry lists `{name}#{high}` as reserved, "nothing composes the name yet") and generators that accept `cc_seeds` (`generate_sst_fixed_quota` takes a master seed only) | HYDRO-1334 | `stochastics_plugin.seeds.require_cc_per_event_generator` is replaced by the engine call |
| `resample-catalog` | `seed_source: seeds-json` (`realization_seed` for the `Catalog.Uncertainty` draw) | The same composer | HYDRO-1334 | as above |
| `sample-events` | `recipe_design_family: rainfall-frequency` (Mode 2) | Not an engine gap: `stochastics.recipe.rainfall.generate_rainfall_frequency` exists, but it needs a frequency curve, a magnitude stratification and pattern summaries, and the plugin has no input contract (files, schema) for them yet | HYDRO-4004 | the plugin defines those inputs |
| `export-event` | `storms-csv` | `stochastics.exports.storms_csv.export_event` | HYDRO-2362 | the module exists in the installed Stochastics (imported lazily) |
| `export-event` | `hms-grid` | `stochastics.exports.hms_grid.export_event` | HYDRO-2362 | as above |
| `export-event` | `hms-met` (mutated `.met`) | `stochastics.exports.hms_met.export_event` | HYDRO-2363 | as above |
| `export-event` | `dss-precipitation` (DSS precipitation and temperature) | `stochastics.exports.dss.export_event` | HYDRO-2361 | as above |
| `export-event` | `netcdf` | `stochastics.exports.rainyday.export_event` | HYDRO-2364 | as above |
| `build-domain` | `domain_method: slam` | `stochastics.domain` (SLAM-SIGSIM vendored) | HYDRO-2368 | the module exists and the action calls it |

## The export entry point the plugin calls

`export-event` imports each December module lazily and calls one function:

```python
export_event(*, recipe, event_index, catalog, output_directory, options) -> None
```

- `recipe`: the in-memory `stochastics.recipe.Recipe` read from the `sample-events` output;
- `event_index`: the recipe's `event_index` of the CC event;
- `catalog`: the `stochastics.catalog.StormCatalog` loaded from the blob the recipe was decided on (its content
  fingerprint is checked against the recipe's `inputs.catalog_fingerprint` first);
- `output_directory`: a `pathlib.Path` to fill (the plugin publishes everything written there);
- `options`: the format's entry of the `export_options` attribute (a mapping, empty by default).

A module that exists without this function is reported as the same stub, naming the expected signature. This
signature is the plugin's proposal; the authors of the export modules confirm or change it (orchestrator 3).

## Not stubs, but not wired

- Arrival-rate calibration (`stochastics.transposition.rate.ArrivalRateCalibrator`) needs observed annual-maximum
  anchors from the archive products; `prepare` reports the catalog's operative rate and the design's stratum
  masses but does not calibrate. A `calibrate-rate` option needs an input contract first.
- The materialization adapter (`stochastics.forcing.materialized` 1.0, split design §7.6) is planned in
  Stochastics (G5); `export-event` will gain its profiles when it exists.
