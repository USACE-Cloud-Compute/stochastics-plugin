# Changelog

All notable changes to `stochastics-plugin` are recorded here.

## 0.1.0 (unreleased)

### Breaking

- **`dss-precipitation` applies the event's `multiplier`.** A storm-transposition event whose recipe carries a
  `multiplier` other than 1 (parametric and enumerated-depth designs) writes its storm multiplied by it, as
  `stochastics.apply` materializes the event. It was written unscaled before.
- **A `rainfall-single-quantile` recipe is refused on hms-runner's storms-table route**, as a `rainfall-frequency`
  recipe already was (exit 2).
- **Stub messages name the missing Stochastics function only.** `UnsupportedRequestError` no longer takes an
  `issue` argument and has no `issue` attribute; its message ends `Not provided by this Stochastics build: <function
  or module>.` The export tables (`ENGINE_EXPORTERS`, `NORMALIZATION_EXPORTERS`, `GAGE_EXPORTERS`) map each format to
  its module and functions alone.
- **The hms-runner route is qualified `hms-runner-confirmed`.** A run of `storms-csv`, `hms-grid`, `hms-met` and
  `dss-precipitation` under `storm_naming: hms-runner` records `"qualification": "hms-runner-confirmed"`, the route
  a live hms-runner 6ebfd39 run confirmed on the Duwamish model. Every other HEC-HMS export still records
  `provisional-hms-contract` and now lists its formats as `provisional_formats`. A reader that expected
  `provisional-hms-contract` on every HEC-HMS export must accept the new value.
- **`assemble-frequency` curves are results contract 1.5.** The staged Stochastics (`ab5979e`) writes the frequency
  curves in results contract 1.5 (previously 1.3). A reader pinned to an older Stochastics refuses them, because
  `read_frequency_curves` checks the version exactly.
- **`assemble-frequency` Beta limits are annual-scale.** The staged Stochastics reads the Beta limits as one annual
  Beta at the input ERL through each measure's own annual read. `beta_rate`, `beta_hit_fraction` and
  `beta_saturation` are removed from the schema, and a payload that sets them is refused (exit 2). The diagnostics
  document moves to version 2.0: `beta_erl` records `beta_method` and no longer `hit_fraction`, and its targets no
  longer carry `n_eff_events` or `basin_hit_rate`.

- **An absent declared optional input is refused.** A data source the payload declares must exist and read,
  whether the action's schema requires it, requires it conditionally or leaves it optional: an absent object, or a
  directory whose index is malformed or whose files differ from it, is an input error (exit 3). This replaces the
  earlier STD-PLG-006 behaviour, which skipped an absent optional input as if it had not been declared. A payload
  that relied on the skip must stop declaring the input.
- **`first_event_number` defaults to 1 in every action.** `sample-events`, `assemble-frequency` and the row offset
  of `export-event` now share the default of 1 (previously `assemble-frequency` and `export-event` defaulted to 0
  while `sample-events` and the `storms.csv` numbering used 1, so a run numbered by default dropped its last job's
  responses in the fan-in and exported a shifted row). A run whose CC events are numbered from 0 must set
  `first_event_number` 0 in each action. `export-event` with a whole `recipe` input refuses `event_index` 0 without
  `first_event_number` when the payload is validated (exit 2), before any input is fetched.
- **The event window is the engine's period-ending frame.** Index 0 of a `window_steps` window is the start
  instant, so the critical duration must be at most `window_steps - 1` steps and an SST storm's antecedent offset
  plus its steps at most `window_steps - 1`; the engine refuses a grid that does not fit (exit 2). The
  `sample-events` schema's minimum `window_steps` is now 2. The sample payloads and manifests with six-step storms
  use a seven-step window.

### Added

- **A compute manifest for every action, locally and for AWS Batch.** `manifests/compute/run-study.json` completes
  the local set. `manifests/aws-batch/` holds one compute manifest per action for the plugin manifest
  `manifests/plugin/stochastics-plugin.json`, each its local manifest with the AWS plugin definition, two retries
  and the job's vCPU, memory and timeout from the measured resource table. **No AWS run has been made with them:**
  each carries the tag `"verified": "false"`. The plugin manifest's description names all eight actions.
- **The migration guide** (`docs/guide/migration.md`). One section per replaced plugin (the seed generator,
  hms-mutator, SLAM, storm-cloud, the fragility sampler, and the frequency-curve aggregation the chain lacked) maps each input,
  output and attribute to the action and attribute that replace it, with its parity page. It states that fishnets
  need no export and that basin-record-gen stays a prerequisite, and how the kept runners read the plugin's files
  (`numbering: exported`, `storm_naming: hms-runner`).
- **The FFRD tutorial** (`docs/guide/ffrd-tutorial.md`, `tutorials/ffrd-local/`). It follows cc-home's Trinity
  local chain step for step on the repository's SHG fixture: `prepare`, `sample-events` (the events and the
  fragility capacities), `export-event` from the whole recipe (`storms.csv`, `blocks.json`, `seeds.json`,
  `failure_elevations`) and per event job (the `.grid`, `.met`, `.control` and DSS), then `assemble-frequency`
  after the kept runners. Each step folder holds its cccli compute file, compute manifest and payload; a test runs
  the plugin steps end to end, and a live run on the patched cccli with local Docker and moto is recorded in the guide.
- **The guide index** links both pages, and shows the study-bundle chain (`run-study`, `prepare`,
  `sample-events`, `export-event`) and the FFRD files the kept runners read.
- **The measured resource table** (`docs/runtime-reference.md`): wall time, peak memory, workers and bytes per
  action and size, from the Duwamish SOP v1, v2 and v2+ runs, the kept hms-runner included. Each action's last run
  record now also states the bytes it committed and the process's peak memory.
- **`docs/stubs.md`** lists the Mode 2 gage formats (`hms-gage-dss`, `hms-specified-hyetograph`) and the
  run-wide attributes `storm_naming`, `grid_scope`, `numbering` and `temperature_source`, with the route's
  qualification.
- **`export-event` serves the SOP v2+ arm.** A `sop-v2plus` study recipe is checked against the parametric fit's
  catalog, and `temperature_source: event-lapse` accepts it.
- **`export-event` format `hms-specified-hyetograph`.** The Mode 2 gage delivery with the meteorologic model written
  from the recipe (`hms_met_name`, optional `hms_basin_models`) in place of the `meteorologic_model` input.
- **The release image.** `.github/workflows/image.yml` builds the runtime image for each published release
  (`ghcr.io/usace-cloud-compute/stochastics-plugin:<version>` and `:sha-<commit>`), checks it (`--self-check`, and
  the test suite of the `test` target) and pushes it with the job's own token. The release tag must be
  `v<version>`. The image carries `org.opencontainers.image.version`.
- **`export-event` reads a study bundle.**
  - With the `study_bundle` input, a recipe composed from a study bundle is exported from it. Each event's storm is
    scaled for its own move by the bundle's normalization, with no bias grid. The bundle's source catalog serves
    `dss_grid_source: catalog`, and its geometry gives the placements and storm centres.
  - The bundle must be the one the recipe records. A study recipe without its bundle is refused, as are the
    catalog-binding inputs beside it.
- **`temperature_source: event-lapse`** (SOP v2). Each event's DSS holds its own transposed, lapse-adjusted
  temperature (`EVENT<event_index>`), and the event grid names it. The default `catalog-storm` keeps the storm's
  AORC temperature.
- **`export-event` writes the FFRD files** other cloud-compute plugins read: `ffrd-blocks` (`blocks.json`, read by
  consequences-runner), `ffrd-seeds` (`seeds.json`, attribute `ffrd_plugins`) and `failure-elevations` (the fragility
  sampler's table and per-event `event-data/<n>/system-response/failure_elevations.json`, read by ras-runner and
  ressim-runner; attributes `fragility_locations`, `no_failure`, `no_failure_values`). They come from the Stochastics
  writers, numbered as `numbering` numbers `storms.csv`, over the whole recipe.
- **S3 store operations retry transient failures.** Every `SdkObjectStore` operation retries a failure that
  `classify` finds transient (exit 4): up to `STORE_ATTEMPTS` (4) tries with a jittered exponential backoff from
  `STORE_BACKOFF_SECONDS` (1 s), each retry logged. Other failures are raised at once.
- **Pattern pairing for parametric storm transposition.** The `parametric` block and `event_sampler` take
  `pattern_pairing` (`knn`, the default, or `rank-band`) and `pattern_neighbours` (default 50), passed to the
  Stochastics `ParametricTranspositionDesign` and `create_event_sampler`: under `knn` each magnitude's pattern comes from
  the storms nearest it in critical-duration basin depth. A `transposition_design` dictionary without `pattern_pairing`
  stays `rank-band`. The sample payloads set `pattern_neighbours` 3 for the six-storm fixture.
- **Parametric storm transposition in `sample-events`.** `transposition_generator: parametric` reads a `parametric`
  block: the parent (`user`: an annual family and its parameters, or a GPD over a threshold at a rate;
  `catalog-pooled-gpd`: `fit_basin_parent` on the catalog's pooled pairs, pooled or seasonal, at a stated or
  score-tested threshold, with optional stated change points; `regional`: a growth curve from stated ratios or the new
  `site_maxima` input, its family stated or chosen by Z, times a stated index or the exact SST curve's), the
  `ParametricTranspositionDesign` and the layout (`annual` strata through `generate_sst_fixed_quota` with
  `fixed-quota-annual`, or `poisson` years through `generate_sst_poisson_years`), with `below_threshold`
  `empirical` by default. Optional outputs `rainfall_curves` (`parametric_rainfall_curves` on the basin and the
  watershed) and `parent_record`. Sample payload `sample-events-parametric` and its compute manifest. Needs the
  Stochastics commit that adds `parent.change_points` to the study options.
- **Fragility capacities in `sample-events`.** The optional `fragility` attribute declares structures that can fail
  (token, inline response curves or a curve file of the new `fragility_curves` input, failure modes, segment and
  sites) and a design; `stochastics.recipe.fragility.add_fragility` then writes one capacity uniform per structure
  (or failure mode) and synthetic year into the recipe (`u__Fragility:<token>`, `fragility_location__<segment>`),
  which the slices carry to every event job. Curve files are read by the Stochastics readers of the fragility-curve
  plugin's files, System-Response analyses and `SystemResponseFunction` XML. `fragility_curves` takes
  one file per path key the payload names. Example: `payloads/sample-events-fragility.payload.json` and
  `manifests/compute/sample-events-fragility.json`.

### Changed

- **The `fragility` source format `response-function-xml`** names the `SystemResponseFunction` XML reader
  (`stochastics.fragility.readers.read_response_function_xml`). The format's earlier name is still accepted and
  read as this one (`stochastics_plugin._earlier_identifiers`).

- **`export-event` re-extracts a storm through an hour without data.** On `dss_grid_source: aorc-cache`, a catalog
  storm longer than `StormExtractor.extract`'s block (which stops at the first hour without data in any cell, as a
  stormhub build does) is read over its own window, the way Stochastics' POT build read it: a fill count is dry. In
  such an hour the cells the storm observes hold 0.0, as the catalog does, and the never-observed cells stay
  undefined. The catalog storm must be dry in each such hour; where it holds rain the cache is not the catalog's and
  the storm is refused (exit 3). Before, the export refused every such storm ("is not catalog storm ..."); the
  Duwamish v2 events 2537 and 2557 (catalog storm 2161, 2024-06-13, which runs into 2024-06-18, an AORC day with no
  data) failed this way. With `temperature_source: event-lapse` they now export; with the AORC temperature
  (`dss_include_temperature`) such a storm is still refused, at Stochastics' temperature grid that holds no data.
- **`assemble-frequency` refuses a routing view as its recipe** (exit 2). An importance run's `routed_recipe` holds
  its events under uniform weights, the view the model routes; read as the recipe, its curves weigh the importance
  run as a uniform one (in a staged smoke run: 70 to 80 % high, |z| up to 28). The message names the recipe to
  give, whose fingerprint the view records.
- The pin moves to Stochastics `cb7109e` (#43): `storm_rate_limits` keeps the AEPs it is given, so the plugin no
  longer replaces them on the storm-rate product; `write_rainfall_event` materializes single-quantile recipes.
- The pin moves to Stochastics `e03c57b2` (#45 to #49): persisted identifiers named `stochastics.*` (earlier names
  still read), recipes that may name their watershed, the study elevation fill and Beta band, and the stratified
  measure's `weighted_errors="self-normalized"` (the linearized ratio error of self-normalized strata).
- The pin moves to Stochastics `16c1afec`: the isopercentile normalization record 2.0, whose normal grid carries a
  `statistic` (`quantile` with its AEP, or `mean-annual-maximum`, the index-flood index, with none). `prepare` takes
  `normal_grid_statistic` (default `quantile`) and requires `normal_grid_annual_exceedance_probability` only for a
  quantile; `export-event` reads the grid with the record's statistic. Version 1.0 records still read. The pinned
  distribution is `hydrostochastics` 0.3.0, the version that commit carries; the FFRD tutorial's recipe fingerprint
  is re-recorded (`2e9441d5`, moved by Stochastics' changes since `e03c57b2`).

- **`export-event` reads a study bundle's catalog on demand.** With a `study_bundle`, the bundle's and the source
  catalog's storms are decoded only when an event places them (the blob loaded `mapped` with its known
  fingerprint), the recipe's catalog carries the fingerprint the recipe records instead of hashing every storm, and
  a process that exports many events of one study keeps the bundle, the recipe's catalog and the kernels between
  events. A SOP v2 Duwamish event took 384 s and up to 28.9 GB; in one process the first now takes 90 s and each
  later one 8 to 9 s, at a peak of 2.2 GB. The outputs are unchanged.
- The image, CI and local environment stage Stochastics commit `e03c57b2c04710adebc0403f99d7beabe9ff682e`
  (previously `c937307`, then `d4473b8`, then `cb7109e`; still `hydrostochastics` 0.2.0 on `pynumerics` 2.3.0 with the same dependencies). It
  brings importance-sampled storm transposition with its within-bin default, credible ranges, tabular curve
  generation, knowledge uncertainty for storm transposition, the six-basin studies, golden replays that no longer
  load the reference engine, the GROW fixes, the annual-scale Beta limits with unresolved rows reported instead of
  refused, the v2 routed-recipe composer, the HEC-HMS legacy files and exports, v1 temperature, the bundle reader's
  choice of lapse estimate, the study's parametric step and the composer's SOP v2+ arm, and the importance layout of
  a study whose sub-basins do not partition its watershed, the Duwamish study's (see the Stochastics changelog).
- The image, CI and local environment stage Stochastics commit `c93730748c885dd82ead8b9f26b0863d30e8f252`
  (previously `0a1244b`). Through `c6a38d3` it brings the engine's period-ending frame (step 0 dry; a critical
  duration and an SST offset plus storm at most `window_steps - 1`), the complete-year catalog bootstrap, the
  cell-local rasterizer and the post-processor fixes for negative responses. `5878542` adds the release close-out:
  the smaller-sample, circular-jackknife and fitted-parent intervals refused unless `experimental=True`, the
  `stratified_in_probability` within-bin rule as the default for new stratifications, the single-quantile rainfall
  design, the record analyses, lapse-rate temperature, regional screening, the study resolvers and fragility
  sampling (see the Stochastics changelog). `c937307` adds parametric storm transposition: the parent resolvers,
  `ParametricTranspositionDesign` with kNN pattern pairing, and `generate_sst_poisson_years`.
- An engine `TypeError` is a refusal of the configuration (exit 2) only when an explicit `raise` statement of
  Stochastics, pynumerics or the plugin raised it, decided from the bytecode of the innermost frame of those
  packages; any other `TypeError` inside an engine call is a defect (exit 1). Where the plugin reads a free-form
  attribute object into an engine record, a value of the wrong type (a builtin conversion refusing it included) is
  a configuration error (exit 2).
- A failure of an in-process `stochastics archive` command keeps the class `classify` gives it (an HTTP 403 or a
  location outside Atlas 14 exits 2); only a failure `classify` leaves internal is reported as an input error.
- `--self-check` probes every store the configured payload (`CC_PAYLOAD_ID`) declares, each built as the actions
  build it and probed below its own root; missing credentials are a configuration error (exit 2). The probe only
  reads.
- The error of an S3 403 names each cause S3 does not tell apart: no `s3:ListBucket` (a missing key answered with
  403), invalid or expired credentials, or a KMS key policy or bucket policy that denies the access.

### Fixed

- A string attribute is read as a number only when it is a decimal number in ASCII digits (`0.5`, `5e-1`, `-1E3`).
  `1_000` and digits of other scripts, which Python's `float` accepts, were read as numbers; they are now left as
  text and refused by the schema (exit 2).
- The test image (`--target test`) holds `tutorials/`, `CONTRIBUTING.md` and `CODE_OF_CONDUCT.md`, so the tutorial
  and link tests run in it. The image's test run stopped at collection before, with no test run.
- **`assemble-frequency` reads unequal weights in a stratum with their own standard error.** When a stratum holds
  binned rows of unequal weight, the stratified measure takes `weighted_errors`: `"self-normalized"` (the linearized
  ratio variance) when the rows were self-normalized to the stratum mass, as a site-mixture recipe's importance
  weights and a rainfall- or volume-frequency recipe's `importance_weighted` bins are, the sample-variance form
  otherwise. The binomial form of equal weights it used before reported a naive run's standard errors for such a run
  (a 100-year importance smoke run read SE / AEP 0.29, 0.70 and 0.99 at AEP 0.1, 0.02 and 0.01, the 100-year
  binomial value). The curves' levels and AEPs are unchanged; weights within a relative 1e-12 count as equal, so
  naive runs are unchanged. Needs Stochastics with `weighted_errors="self-normalized"` (USACE-RMC/Stochastics#49).
- **Local store reads wait out a concurrent replacement on Windows.** `LocalDirectoryStore.read_bytes` and
  `download` retry the sharing conflict a publisher's atomic replacement causes for at most 150 ms, as the
  replacement itself already did. An open through the C runtime reports it as errno 13 with no winerror, which
  `os.replace` reports as winerror 5, 32 or 33; both count, on Windows only. A checkpoint validator reading the
  marker while another publisher replaced it failed with `PermissionError`
  (`test_same_run_concurrent_publishers_do_not_share_temporary_objects`, once in about seven runs; two writers
  against two readers failed 22 to 47 reads a run before, none after). An object deleted between the existence check
  and the read is absent (`read_bytes` returns None). Other permission errors and every POSIX error are not
  retried.
