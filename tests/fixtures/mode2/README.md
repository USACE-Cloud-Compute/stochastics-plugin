# The mode2 fixture

The persisted inputs of a rainfall-frequency (Mode 2) run, each written by its Stochastics writer
(`make_fixture.py`, deterministic: a rerun writes the same bytes):

```
.venv/Scripts/python tests/fixtures/mode2/make_fixture.py
```

| File | Content |
|---|---|
| `frequency-curve.json` | A certain point-depth curve, Gumbel(2.2, 0.5) inches over 6 hours (`hydroforcing.frequency.curve` 1.0, `FrequencyCurve.to_json`; the display id is fixed). |
| `stored-point-mean.json` | A stored expected-probability table of the same Gumbel at eight AEPs (`stochastics.recipe.stored-point-mean` 1.0); its ensemble digest is a placeholder: it exercises the record's dispatch and reader. |
| `patterns.stochastics-patterns` | Three storm patterns (frontal, convective, uniform; weights 1, 2, 1; winter, summer and all months) on two sub-basins (30 and 10 area units), hourly over six steps (`stochastics.patterns` 1.0). |
| `pattern-summary/`, `forcing-units/` | The same patterns as the summary and units documents (`stochastics.pattern-summary` 1.0, `stochastics.forcing-units` 1.0). |
| `areal-reduction-uncertainty.json` | `ArealReductionSource.to_dict`: Normal factors 0.80, 0.88, 0.95 (5 % spread) at 6, 24 and 72 hours. |
| `seeds.json` | Twelve CC events numbered from 0 in seed-generator-plugin's `file` layout, one realization seed per four events, one block seed: synthetic 63-bit seeds (`numpy.random.default_rng(20261023)`), not seed-generator's own sequence. |
