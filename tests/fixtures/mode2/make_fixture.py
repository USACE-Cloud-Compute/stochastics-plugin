"""Write the mode2 fixture: the persisted inputs of a rainfall-frequency (Mode 2) run, through the Stochastics API.

Run once from the repository root with the plugin's virtual environment:

    .venv/Scripts/python tests/fixtures/mode2/make_fixture.py

Every value is synthetic; every file is written by its Stochastics writer, so the plugin reads them exactly as it
reads a study author's records (``docs/design/mode2-input-contract.md`` §2). Deterministic: a rerun writes the same
bytes.

- ``frequency-curve.json``: a certain point-depth curve (Gumbel(2.2, 0.5) inches, 6 hours), contract
  ``stochastics.frequency.curve`` 1.0 (``FrequencyCurve.to_json``).
- ``stored-point-mean.json``: a stored expected-probability table (``stochastics.recipe.stored-point-mean`` 1.0) at
  eight AEPs of the same Gumbel, naming the curve's content hash as its source (the ensemble digest is a
  placeholder: the table only exercises the record's dispatch and reader).
- ``patterns.stochastics-patterns``: the patterns archive (``stochastics.patterns`` 1.0) of three storm patterns on
  two sub-basins, hourly over a seven-step window: a dry start instant, then six one-hour intervals that the
  six-hour critical duration covers, the last one wet in every pattern, so the recorded peak window (steps 1 to
  6) is the same whether the engine starts its window search at the start instant or after it, and the files
  are byte-identical under either frame (``PatternsArchive.write``).
- ``pattern-summary/`` and ``forcing-units/``: the same patterns as the summary and units documents
  (``stochastics.pattern-summary`` 1.0, ``stochastics.forcing-units`` 1.0).
- ``areal-reduction-uncertainty.json``: an ``ArealReductionSource.to_dict`` object (the epistemic consumer
  ``ArealReduction``), for the knowledge-mode payloads.
- ``seeds.json``: twelve CC events (numbered from 0) in seed-generator-plugin's ``file`` layout, one realization
  seed per four events: synthetic 63-bit seeds from ``numpy.random.default_rng(20261023)``, not seed-generator's own
  sequence (its Go generator is not reproduced here).
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PRODUCER = {"name": "stochastics-plugin tests/fixtures/mode2/make_fixture.py"}
EVENTS, EVENTS_PER_REALIZATION = 12, 4


def _write_json(name: str, document) -> None:
    (HERE / name).write_text(json.dumps(document, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")


def main() -> int:
    from pynumerics.distributions import Gumbel, Normal
    from stochastics.contracts import ForcingUnitsDocument, PatternsArchive, PatternSummaryDocument
    from stochastics.frequency.arf_table import ArealReductionSource
    from stochastics.frequency.curve import FrequencyCurve
    from stochastics.frequency.tabular import UncertainPairedData
    from stochastics.patterns import PreparedStormPatterns
    from stochastics.recipe import ForcingUnitTable, GridDeclaration
    from stochastics.recipe.rainfall import StoredPointMean

    for name in ("pattern-summary", "forcing-units"):
        shutil.rmtree(HERE / name, ignore_errors=True)
    curve = FrequencyCurve.from_distribution(Gumbel(2.2, 0.5), "PrecipitationDepth", "USCustomary", 6.0, "Point")
    curve.id = "2f6b1c1e-6a3b-4d6e-9c55-0d3e6b1a7c20"  # display identity, fixed so the file is byte-stable
    curve.name = "mode2 fixture point depth"
    (HERE / "frequency-curve.json").write_text(curve.to_json(), encoding="utf-8", newline="\n")
    aeps = (0.5, 0.2, 0.1, 0.04, 0.02, 0.01, 0.005, 0.002)
    stored = StoredPointMean(aeps=aeps, values=[float(Gumbel(2.2, 0.5).inverse_cdf(1.0 - p)) for p in aeps],
                             unit_system="USCustomary", duration_hours=6.0, depth_basis="Point",
                             source_content_hash=curve.content_hash(), source_ensemble_sha256="0" * 64)
    _write_json("stored-point-mean.json", stored.to_document())
    grid = GridDeclaration(1.0, 7, 6.0)
    units = ForcingUnitTable({"unit_id": ["upper", "lower"], "name": ["Upper", "Lower"],
                              "kind": ["subbasin", "subbasin"], "area": [30.0, 10.0], "area_fraction": [0.75, 0.25],
                              "geometry": [None, None], "crs": [None, None], "declared_order": [0, 1]})
    winter = [m in (1, 2, 3, 10, 11, 12) for m in range(1, 13)]
    values = [
        [[0.0, 0.5, 1.0, 2.0, 1.0, 0.5, 0.1], [0.0, 0.2, 0.8, 1.5, 0.9, 0.3, 0.1]],
        [[0.0, 0.0, 0.5, 1.0, 3.0, 1.0, 0.5], [0.0, 0.0, 0.2, 1.2, 2.5, 0.8, 0.2]],
        [[0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0], [0.0, 0.8, 0.9, 1.1, 1.0, 1.0, 0.9]],
    ]
    prepared = PreparedStormPatterns(grid, units, values, pattern_keys=["frontal", "convective", "uniform"],
                                     weights=[1.0, 2.0, 1.0],
                                     eligible_months=[winter, [not w for w in winter], [True] * 12])
    PatternsArchive(prepared, PRODUCER).write(HERE / "patterns.stochastics-patterns")
    PatternSummaryDocument.from_prepared(prepared, PRODUCER).write(HERE / "pattern-summary")
    ForcingUnitsDocument(grid, units, PRODUCER).write(HERE / "forcing-units")
    source = ArealReductionSource(UncertainPairedData([6.0, 24.0, 72.0],
                                                      [Normal(m, 0.05 * m) for m in (0.80, 0.88, 0.95)]))
    _write_json("areal-reduction-uncertainty.json", source.to_dict())
    rng = np.random.default_rng(20261023)
    event_seeds = rng.integers(0, 2**63 - 1, size=EVENTS, dtype=np.int64)
    realization_seeds = rng.integers(0, 2**63 - 1, size=EVENTS // EVENTS_PER_REALIZATION, dtype=np.int64)
    block = int(rng.integers(0, 2**63 - 1, dtype=np.int64))
    seeds = [{"seeds": {"stochastics-plugin": {
        "event_seed": int(event_seeds[n]), "block_seed": block,
        "realization_seed": int(realization_seeds[n // EVENTS_PER_REALIZATION])}}} for n in range(EVENTS)]
    (HERE / "seeds.json").write_text(json.dumps(seeds, indent=1) + "\n", encoding="utf-8", newline="\n")
    print(f"curve {curve.content_hash()}; grid {grid.fingerprint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
