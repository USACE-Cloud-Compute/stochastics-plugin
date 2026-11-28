# Secondary sources input contract for `sample-events`

A volume-frequency or rainfall-frequency payload may declare secondary inflow sources (a tributary, a regulated
release). Their decisions join the primary recipe through `stochastics.recipe.secondaries.add_secondaries`, after
the family's generator wrote the primary decisions; the plugin builds the declarations and routes them
(`stochastics_plugin.actions._secondaries`).

## 1. Attributes

| Attribute | Content |
|---|---|
| `secondaries` | A non-empty list of declarations, one per secondary element, each with its `option` and `token` (the element's content token `{64 hexadecimal}#{occurrence}`, its seed identity) |
| `secondary_mode` | `default` (the default: the engine's copula-linked draws and one shared seasonal chain, the Stochastics default) or `engine-parity` (the reference engine drivers' draws, one chain per secondary; whole run only) |

### 1.1 Copula-linked (`option: copula-linked`, volume-frequency only)

```json
{"option": "copula-linked", "token": "<64 hex>#0",
 "copula": {"family": "Gumbel", "theta": 1.5},
 "marginal": {"type": "Gumbel", "parameters": [400.0, 80.0]},
 "critical_duration_hours": 48, "basis": "average_flow"}
```

- `copula.family`: `Normal`, `StudentT`, `Clayton`, `Gumbel`, `Frank`, `Joe` or `AMH` (`pynumerics.copulas`),
  `theta` its dependence parameter (the correlation for `Normal` and `StudentT`), `degrees_of_freedom` for
  `StudentT`. The primary is X, the secondary Y.
- `marginal`: the secondary's frequency curve over its own critical duration,
  `pynumerics.distributions.create_distribution(type, parameters)` (Numerics parameter order).
- `basis`: `average_flow` (default) or `volume`.
- Its hydrographs are the entry of its token in the `secondary_patterns` input: a JSON object of token to a
  `stochastics-plugin.hydrograph-patterns` 1.0 document ([Mode 1 contract](mode1-input-contract.md) section 2),
  prepared on the recipe's grid at the secondary's own `critical_duration_hours` (the peak window and
  `peak_value` are over that duration, as the engine prepares a copula-linked secondary's patterns).

### 1.2 Seasonal (`option: seasonal-block` or `seasonal-knn`)

```json
{"option": "seasonal-knn", "token": "<64 hex>#0",
 "record": {"step_hours": 24, "units": {"flow": "cfs"}, "time_basis": "utc", "record_id": "tributary",
            "features": ["flow"]},
 "neighbour_count": 8, "month_tolerance": 1}
```

- `record`: the table spec of the `secondary_record` input (`stochastics.records.read_csv_record`: `step_hours`,
  `units`, `time_basis`, optionally `form`, `time_column`, `series_column`, `value_column`, `series`, `missing`,
  `delimiter`, `record_id`, `default_features`) and the chain record's `features`, `feature_weights` and
  `chain_series` (`RecordSeries.chain_record`). The record step must equal the model step.
- `block_steps` (block, required), `neighbour_count` (kNN), `month_tolerance` (0 to 5), `variant_block_steps`
  (record knowledge uncertainty, Predictive and FullUncertainty only).
- One `secondary_record` table serves every seasonal secondary: the default mode's one shared chain needs one
  record (each model gathers its own series by the shared indices). Engine parity with a different record per
  secondary is not expressible through this input.

## 2. Cloud-compute events

A cloud-compute run decides once (the planner's `recipe_slices`), so its secondaries are the whole run's: every
option and mode, copula-linked secondaries and `engine-parity` included, is planned and sliced like the primary
rows, and each event job gathers its secondary inflows from its own rows.

## 3. Refusals (exit 2)

- `secondary_mode` other than the default without `secondaries`; `secondary_patterns` or `secondary_record`
  without `secondaries`; an unknown option, a key the option does not take, a repeated token, a declaration
  without its record or copula inputs; a copula-linked secondary outside a volume-frequency payload;
- every refusal of the declarations and of `add_secondaries` (an invalid token, copula parameter or marginal, a
  record step other than the model step, record uncertainty in PointEstimate, default-mode secondaries that
  differ in record or settings).

An unreadable patterns document or record is an input error (exit 3).

## 4. Outputs

The recipe gains, per copula-linked secondary, `u2__<token>`, `target__<token>`, `pattern_id__<token>`,
`scale_factor__<token>` and its pattern summaries (`secondary_patterns:<token>` member), and per seasonal
secondary `chain__secondary:<token>` with its chains (and record variants), the streams and
`configuration.secondaries`. The job summary records the mode, the tokens and the streams. The tests compare
every recipe with `add_secondaries` called directly (`tests/test_mode1.py`); no scientific validation is claimed.
