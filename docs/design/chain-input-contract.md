# Date-index chain input contract for `sample-events` and `export-event`

The nonparametric drivers resample an observed record instead of drawing magnitudes from a frequency curve: their
recipes hold **date-index chains**, indices into the record, never values. `sample-events` decides them over a
supplied record (`stochastics_plugin.actions._chains`); `export-event` gathers one row's chain into HEC-DSS gage
series (`stochastics_plugin.actions._chain_export`).

## 1. Families

| `recipe_design_family` | Generator | Recipe |
|---|---|---|
| `chain-continuous` | `stochastics.recipe.chain_drivers.generate_continuous_met` | design `chain-continuous`, column `chain__met`: horizons of `horizon_years` calendar years over a meteorologic record; every series follows one shared chain |
| `chain-inflow-events` | `generate_inflow_record_events` | design `chain-inflow-events`, column `chain__primary`: event windows (`chain_window_steps` record steps opened at the grid's anchor day of each `chain_months` month) or horizons over an inflow record |

Both are whole runs (`seed_source: master-seed`) in any of the three modes; the drivers have no cloud-compute
layout. Each synthetic year is one row of a horizon or one group of event windows, weighted one over the years
(scope `nominal-year`).

## 2. The record

The `record` input is a CSV table read by `stochastics.records.read_csv_record` with the `record_table` spec:
`step_hours`, `units` (`{series: unit}`), `time_basis` (`utc` or `local`), and optionally `form` (`wide` or `long`),
`time_column`, `series_column`, `value_column`, `series`, `missing`, `delimiter`, `record_id` and
`default_features`. Nothing is inferred: timestamps must lie on the step's grid, and every series read needs its
unit.

## 3. Attributes

| Attribute | Content |
|---|---|
| `chain_method` | `block` (`block_steps`), `stationary` (`mean_block_steps`, `circular` for inflow records without season conditioning) or `knn` (`neighbour_count`); required for `chain-inflow-events`, default `knn` for `chain-continuous` |
| `chain_years` (required), `horizon_years`, `horizon_start_month` | The synthetic years per realization (a whole number of horizons), the years of one horizon (required for `chain-continuous`), the month opening every horizon year |
| `chain_structure`, `chain_window_steps`, `chain_months`, `circular` | `chain-inflow-events` only |
| `season_window`, `variant_season_window` | `{"kind": "month", "tolerance": 1}`, `{"kind": "day-of-year", "half_width": 15}` or `{"kind": "none"}` (`stochastics.chains.SeasonWindow`); the drivers' defaults when absent |
| `chain_features`, `chain_feature_weights`, `chain_series` | The kNN features (the record's default features when absent), their weights, the series whose validity governs the chain |
| `record_uncertainty`, `variant_block_steps` | Record knowledge uncertainty (a year-block bootstrap of the record; required by `Predictive`) |
| `uncertainty_mode`, `realization_count`, `master_seed`, `unit_system` | As the other families |
| `time_step_hours`, `window_steps`, `critical_duration_hours`, `anchor_year`, `anchor_day_of_month` | The model grid, all three or none (the record step and the chain length by default); its step must divide the record step and its window equal the chain length in grid steps |

## 4. Refusals (exit 2 unless noted)

- an attribute of another family (the transposition, frequency, volume and secondary
  attributes); an inflow-only attribute on `chain-continuous`; `chain-continuous` without `horizon_years`;
  `chain-inflow-events` without `chain_method`; a partial grid; a malformed season window;
- an input of another family; an `event_manifest` output; the record without `record_table`;
- every refusal of the generator (a record shorter than a block, an empty season pool, a grid that does not fit
  the chain, years that are not whole horizons, Predictive without record uncertainty);
- an unreadable or malformed record table is an input error (exit 3).

## 5. Export of chain-gathered forcing (`export-event`, `chain-gages`)

`export_formats: ["chain-gages"]` (alone) gathers the chain of recipe row `event_index - first_event_number` (of a
planned run read from `recipe_slices`, every chain of the event job, whose jobs hold whole chains;
`stochastics.apply.chains.gather_chain`: every series read at the same composed source indices, so multi-site and
cross-variable dependence are the record's own) and writes the series of `chain_gage_series` as HEC-DSS gages
(`stochastics.exports.dss.write_gage_series` for precipitation and temperature, `write_flow_series` for flow) into
`event_products/chain-gages/<output_stem>-event-<row>.dss`:

| Attribute | Content |
|---|---|
| `chain_gage_series` (required) | `{series: {variable: precipitation \| temperature \| flow, location, column?, data_type?}}`: the DSS B part and gage name of each series, the column of a two-dimensional series, and for a flow series its data type: `PER-AVER` (the default; the record readers return step means, stamped at each step end) or `INST-VAL` (at each step start) |
| `record_table` (required) and the `record` input | The record the recipe was decided on, read as `sample-events` read it; its chain fingerprint must equal the recipe's (exit 3 otherwise) |
| `chain_features`, `chain_series` | The kNN features and validity series the recipe was generated with, when they differ from the recorded ones |
| `gage_output_unit`, `gage_basin_name`, `gage_version` | The precipitation output unit and the A and F parts of the pathnames |
| `gage_modified_time` | The modified time of `<output_stem>-event-<row>.gage`, the HEC-HMS 4.13 gage file of the precipitation and flow series (`stochastics.exports.hms_gage.write_gage_file`, `External DSS`, one variant over each series' window); required with a flow series, optional otherwise (the `.gage` is written when it is given). Temperature series are not listed (the summary names them) |
| `gage_manager_name`, `gage_dss_directory` | The gage manager name (`output_stem` by default) and the DSS directory of each gage's `Filename` (`data` by default) |
| `control_specification` input (optional) | Its start and end rewritten (`stochastics.exports.hms_met.rewrite_control`) to the window every precipitation and flow series covers |

A horizon row exports its whole horizon (the window a model simulates continuously); an event window exports the
window. The precipitation and temperature writer takes intervals of 1 to 12 hours and the unit labels `mm` and `in`
for precipitation and `K` and `DEG C` for temperature; the flow writer takes intervals of one minute to one day and
the flow unit labels of cfs and cubic metres per second (written `CFS`, `M3/S`), so a daily inflow chain exports its flow. A daily precipitation
or temperature series, another unit label, a mismatched pair of units, or a flow series without `gage_modified_time`
is refused (exit 2).
Sub-daily refinement of a daily chain (`gather_chain(fine_record=...)`) is not exposed.

The tests compare every recipe with the generators called directly (`tests/test_chains.py`) and the gage values
with `gather_chain` called directly (`tests/test_chain_export.py`, the flow series in `tests/test_flow_export.py`);
the records are synthetic, and no scientific
validation is claimed.
