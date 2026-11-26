# SLAM parity

This page covers what `slam-plugin` (with its SLAM-SIGSIM submodule) does, and where Stochastics and this plugin
stand against each item. `build-domain` with `domain_method: slam` (P `src/stochastics_plugin/actions/_slam.py`)
replaces its six actions with one: it routes the AORC record and the watershed into `stochastics.domain`, a port of
SLAM-SIGSIM and slam-plugin (both MIT; their licence texts ship in `stochastics/domain/LICENSES/`).

## Sources

| Key | Repository | Commit |
|---|---|---|
| SL | `slam-plugin` (Python, `src/plugin.py`; submodule `lib/slam-sigsim`, SLAM-SIGSIM) | acb2edd |
| S | Stochastics (`src/stochastics`, `docs/reference/domain.md`) | 47d70825 |
| P | this plugin | this page's commit |

The checks are recorded with the same terms as the [seed-generator page](seed-generator-parity.md): read from
source, layout-verified, confirmed live. Here **layout-verified** means a test compares the result with the outputs of
SLAM-SIGSIM's own scripts.

## Actions

| # | slam-plugin action (evidence) | Stochastics / plugin | Status | Checked |
|---|---|---|---|---|
| L1 | `aorc_to_daily_nc`: AORC Zarr from S3 through `s3fs` and `xarray`, clipped to the `search_filter` GeoJSON, one NetCDF per day (SL `src/plugin.py:245-372`, `398-491`) | the AORC record comes through the plugin's existing routes, either the published chunk cache (`aorc_chunk_source: cache-input`) or the archive (`archive`, the public bucket or a signed mirror). It is written as a RainyDay archive in the work directory (`export_rainyday_archive`) and read back one day at a time (P `_slam.py` steps 2 to 4) | equal | layout-verified (P `tests/test_slam_domain.py` `test_the_archive_routes_give_the_published_cache_routes_file`) |
| L2 | `geojson_to_shp`: the watershed GeoJSON to a shapefile for SLAM's scripts (SL `src/plugin.py:374-395`, `492-522`) | not needed: `stochastics.domain.read_watershed` reads the GeoJSON | exceeds | read from source |
| L3 | `pp2wap`: SLAM's `1.PP2WAP.py` per year, after an in-domain NaN gap fill (SL `src/plugin.py:523-672`) | stage 1 of `build_transposition_domains`, the gap fill included (S `domain/pipeline.py`) | equal | layout-verified (S `tests/domain/test_slam_parity.py` against outputs of SLAM-SIGSIM's own scripts, bit for bit) |
| L4 | `amc`: `2.AMC.py`, the annual maximum `duration_hours` total of each anchor within the season (SL `src/plugin.py:673-724`) | stage 2. `compatibility: corrected` (the default) also forms the first window and voids only the windows that hold a missing stamp; `slam-compatible` keeps SLAM's arithmetic (S `docs/reference/domain.md`, "Corrected and SLAM-compatible behaviour") | equal (`slam-compatible`); exceeds (`corrected`) | layout-verified |
| L5 | `lmc`: `3.LMC.py`, the L-moments of the composite annual-maximum field under each placement, and the watershed bootstrap from `RandomState(42)` (SL `src/plugin.py:725-881`) | stage 3. The corrected bootstrap draws from `domain_bootstrap_seed` on the stream `TranspositionDomain:Bootstrap`; `slam-compatible` keeps the fixed seed 42 (P `tests/test_slam_domain.py` `test_slam_compatible_reproduces_slams_fixed_seed`) | equal / exceeds | layout-verified |
| L6 | `clmpv`: `4.CLMPV.py`, the p-values and the SIM (area multiples) and SIG (Benjamini-Hochberg levels) domains, written as shapefiles (SL `src/plugin.py:882-968`) | stage 4. The domains are written as GeoJSON (`write_domain_geojson`, format `stochastics.domain.transposition-domain` 1.0, with the run metadata) (P `tests/test_slam_domain.py` `test_slam_domains_are_the_engines`, `test_significance_and_p_values_only`) | equal; GeoJSON in place of shapefiles | layout-verified |
| L7 | Intermediate NetCDF files passed between stages (WAP, annual maxima, `LMCol`, `LMs`, `WSAM`, `CLMPVResult`, `TestResult`, `AnchorPoints`) and the HTCondor and DAGMan driver | replaced by in-memory results; one action runs every stage | n/a (not reproduced) | read from source |
| L8 | Resolution: the AORC grid as read | `coarsening_factor` (P `tests/test_slam_domain.py` `test_coarsening_reaches_the_target_resolution`) | exceeds | layout-verified |
| L9 | Store access through `cc-py-sdk` 1.1.0 action stores, with `_connect_action_stores` working round the SDK's unconnected action stores (SL `src/plugin.py:30-83`) | the plugin's `DataSourceResolver` and `SdkObjectStore`, with retries of transient failures | exceeds | read from source |

No live cloud run of `build-domain` is recorded yet.
