# The flows fixture

The inputs of the volume-frequency, secondary-source and date-index chain payloads
(`payloads/volume-frequency.payload.json`, `payloads/volume-hydrograph.payload.json`,
`payloads/chain-continuous.payload.json`), written by `make_fixture.py`
(deterministic: a rerun writes the same bytes):

```
.venv/Scripts/python tests/fixtures/flows/make_fixture.py
```

Every value is synthetic (seeded `numpy.random.default_rng(20261024)` draws and closed-form shapes); no file
describes a real basin or gauge.

| File | Content |
|---|---|
| `flow-curve.json` | A certain average-flow curve, Gumbel(1500, 400) cfs over 48 hours (`stochastics.frequency.curve` 1.0, `FrequencyCurve.to_json`; the display identity is fixed). |
| `hydrograph-patterns.json` | Three daily inflow hydrographs (`stochastics-plugin.hydrograph-patterns` 1.0): a spring flood (March to June), a summer storm (June to September, weight 0.5) and a window over the document's base record, eligible in every month. |
| `secondary-patterns.json` | The hydrograph patterns of the copula-linked tributary, keyed by its content token (`a` times 64, `#0`). |
| `tributary.csv` | A daily tributary flow record, 2000 to 2005 (`date,flow`, cfs): the seasonal secondary's record. |
| `met.csv` | A daily meteorologic record, 2000 to 2007 (`date,precip_a,precip_b,temperature`; inches and degrees Fahrenheit). |
| `inflow.csv` | A daily inflow record, 2000 to 2007 (`date,flow`, cfs). |

The store keys are below `model-library/flows-fixture/baseline/data/flows/` (`tests/conftest.py`
`seed_flows_store`); the tributary record sits in its `records/` folder.
