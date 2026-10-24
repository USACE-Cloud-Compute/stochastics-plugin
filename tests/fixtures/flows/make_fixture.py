"""Write the flows fixture: the inputs of volume-frequency, secondary-source and date-index chain runs.

Run once from the repository root with the plugin's virtual environment:

    .venv/Scripts/python tests/fixtures/flows/make_fixture.py

Every value is synthetic (seeded ``numpy.random.default_rng`` draws and closed-form shapes); no file describes a real
basin. Deterministic: a rerun writes the same bytes.

- ``flow-curve.json``: a certain average-flow curve, Gumbel(1500, 400) cfs over 48 hours
  (``stochastics.frequency.curve`` 1.0, ``FrequencyCurve.to_json``; the display identity is fixed).
- ``hydrograph-patterns.json``: three daily inflow hydrographs (``stochastics-plugin.hydrograph-patterns`` 1.0): a
  spring flood (March to June), a summer storm (June to September, weight 0.5) and a window over the base record
  eligible in every month.
- ``secondary-patterns.json``: the hydrograph patterns of one copula-linked secondary, keyed by its content token.
- ``tributary.csv``: a daily tributary flow record, 2000 to 2005 (``date,flow``, cfs), the seasonal secondaries'
  record.
- ``met.csv``: a daily meteorologic record, 2000 to 2007 (``date,precip_a,precip_b,temperature``, in and degF).
- ``inflow.csv``: a daily inflow record, 2000 to 2007 (``date,flow``, cfs).
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
TRIBUTARY_TOKEN = "b" * 64 + "#0"
"""The content token of the seasonal secondary (a placeholder element token)."""
COPULA_TOKEN = "a" * 64 + "#0"
"""The content token of the copula-linked secondary."""


def _write_json(name: str, document: object) -> None:
    (HERE / name).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def _days(first: date, last: date) -> list[date]:
    return [first + timedelta(days=k) for k in range((last - first).days + 1)]


def _seasonal(days: list[date], mean: float, amplitude: float, peak_day: int = 105) -> np.ndarray:
    """A smooth annual cycle peaking on day of year ``peak_day`` (mid-April by default)."""
    phase = np.array([(d.timetuple().tm_yday - peak_day) / 365.25 for d in days])
    return mean + amplitude * np.cos(2.0 * np.pi * phase)


def _write_csv(name: str, header: list[str], days: list[date], columns: list[np.ndarray]) -> None:
    lines = [",".join(header)]
    for k, day in enumerate(days):
        lines.append(",".join([day.isoformat()] + [repr(float(round(c[k], 6))) for c in columns]))
    (HERE / name).write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def _patterns() -> dict[str, object]:
    spring = [100.0, 400.0, 900.0, 1300.0, 1100.0, 700.0, 400.0, 250.0, 180.0, 150.0]
    summer = [50.0, 800.0, 1500.0, 900.0, 400.0, 200.0, 120.0, 90.0]
    base = (300.0 + 200.0 * np.sin(np.linspace(0.0, 6.0 * np.pi, 60)) ** 2).round(3).tolist()
    return {"contract": "stochastics-plugin.hydrograph-patterns", "version": "1.0",
            "base_record": {"start": "2001-01-01T00:00:00", "step_hours": 24.0, "values": base},
            "patterns": [
                {"name": "spring_flood", "series": {"start": "2001-03-01T00:00:00", "step_hours": 24.0,
                                                    "values": spring},
                 "eligible_months": [3 <= m <= 6 for m in range(1, 13)]},
                {"name": "summer_storm", "series": {"start": "2001-07-01T00:00:00", "step_hours": 24.0,
                                                    "values": summer},
                 "weight": 0.5, "eligible_months": [6 <= m <= 9 for m in range(1, 13)]},
                {"name": "base_window", "window": ["2001-01-10T00:00:00", "2001-01-22T00:00:00"]},
            ]}


def main() -> int:
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.numerics.distributions import Gumbel

    curve = FrequencyCurve.from_distribution(Gumbel(1500.0, 400.0), "AverageFlow", "USCustomary", 48.0)
    curve.id = "6c1f8a52-3d0e-4b7a-9f21-5e8d2c4b1a90"  # display identity, fixed so the file is byte-stable
    curve.name = "flows fixture average flow"
    (HERE / "flow-curve.json").write_text(curve.to_json(), encoding="utf-8", newline="\n")
    _write_json("hydrograph-patterns.json", _patterns())
    secondary = {"contract": "stochastics-plugin.hydrograph-patterns", "version": "1.0",
                 "patterns": [{"name": "tributary_peak", "series": {"start": "2001-04-01T00:00:00",
                                                                    "step_hours": 24.0,
                                                                    "values": [20.0, 90.0, 180.0, 120.0, 60.0,
                                                                               30.0]}},
                              {"name": "tributary_long", "weight": 2.0,
                               "series": {"start": "2001-05-01T00:00:00", "step_hours": 24.0,
                                          "values": [30.0, 60.0, 100.0, 110.0, 90.0, 70.0, 50.0, 40.0]}}]}
    _write_json("secondary-patterns.json", {COPULA_TOKEN: secondary})
    rng = np.random.default_rng(20261024)
    tributary_days = _days(date(2000, 1, 1), date(2005, 12, 31))
    tributary = _seasonal(tributary_days, 60.0, 30.0) * rng.gamma(4.0, 0.25, len(tributary_days))
    _write_csv("tributary.csv", ["date", "flow"], tributary_days, [tributary])
    days = _days(date(2000, 1, 1), date(2007, 12, 31))
    wet = rng.random(len(days)) < 0.3
    precip_a = np.where(wet, rng.gamma(0.7, 0.5, len(days)), 0.0)
    precip_b = np.where(wet, precip_a * rng.uniform(0.6, 1.4, len(days)), 0.0)
    temperature = _seasonal(days, 52.0, 20.0, 200) + rng.normal(0.0, 4.0, len(days))
    _write_csv("met.csv", ["date", "precip_a", "precip_b", "temperature"], days, [precip_a, precip_b, temperature])
    inflow = _seasonal(days, 800.0, 400.0) * rng.gamma(5.0, 0.2, len(days))
    _write_csv("inflow.csv", ["date", "flow"], days, [inflow])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
