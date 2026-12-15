"""The parametric generator of ``sample-events`` against the engine's own calls.

Each recipe the plugin writes is compared with the Stochastics calls made directly on the same binding: the parent
resolved by ``stochastics.recipe.study.resolve_parent``, the ``ParametricTranspositionDesign`` of it, and
``generate_sst_fixed_quota(..., weight_scope="fixed-quota-annual")`` or ``generate_sst_poisson_years``. The stated
parents run on the committed six-storm fixture; the pooled catalog parent, which needs ten storms above its threshold,
runs on a sixty-storm synthetic catalog written by the test. The refusals of the block exit 2 before any recipe is
written.
"""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from stochastics_plugin import cli
from stochastics_plugin.errors import ConfigurationError
from tests.conftest import DATA, FIXTURE, OUTPUT, payload_document, seed_store, write_payload

pytestmark = pytest.mark.engine

GRID = (1.0, 5, 1.0)
"""The six-storm grid: one-hour steps, a five-step window and a one-hour critical duration."""

MAGNITUDE = {"type": "MagnitudeStratification", "min_aep": 1e-4, "max_aep": 0.99, "number_of_bins": 4,
             "scale": "normal", "rule": "uniform_in_probability", "skip_event_aep": None}
"""Four annual strata."""

ANNUAL_GEV = {"kind": "user", "user": {"form": "annual", "family": "GeneralizedExtremeValue",
                                       "parameters": [6.0, 2.0, -0.1]}}
"""A stated annual GEV of the basin-average depth, in mm."""

POT_GPD = {"kind": "user", "user": {"form": "pot-gpd", "threshold": 2.0, "scale": 3.0, "shape": 0.1, "rate": 1.5}}
"""A stated GPD over 2 mm at 1.5 exceedances a year."""

REGIONAL = {"kind": "regional", "regional_family": "GEV", "regional_ratios": {"l_cv": 0.2, "t3": 0.15, "t4": 0.12},
            "basin_index": 5.0, "experimental": True}
"""A stated regional growth curve times a stated index (an experimental parent)."""


NEIGHBOURS = 3
"""``pattern_neighbours`` of the tests' kNN designs: the six-storm fixture holds fewer than the default 50 storms."""


def _block(parent: dict[str, Any], scope: str = "annual", **extra: Any) -> dict[str, Any]:
    block: dict[str, Any] = {"parent": parent, "scope": scope, "depth_units": "mm", "band_ends": [0.5, 1.0],
                             "pattern_neighbours": NEIGHBOURS, **extra}
    if scope == "annual":
        block.setdefault("magnitude", MAGNITUDE)
        block.setdefault("events_per_stratum", 3)
    else:
        block.setdefault("synthetic_years", 40)
    return block


def _output(name: str, key: str) -> dict[str, Any]:
    return {"name": name, "paths": {"default": f"{{ATTR::scenario}}/{{ATTR::output_root}}/parametric/{key}"},
            "data_paths": {}, "store_name": "FFRD"}


def _payload(block: dict[str, Any], *, outputs: tuple[str, ...] = (), **attributes: Any) -> dict[str, Any]:
    """The six-storm sample-events payload with the parametric generator, the recipe at ``parametric/recipe``."""
    document = payload_document("sample-events-plan")
    action = document["actions"][0]
    base = {key: action["attributes"][key] for key in ("time_step_hours", "window_steps", "critical_duration_hours",
                                                       "unit_system", "polygon_coordinate_reference_system")}
    values = {"transposition_generator": "parametric", "master_seed": 4242, "parametric": block, **attributes}
    action["attributes"] = {**base, **{key: value if isinstance(value, str) else json.dumps(value)
                                       for key, value in values.items()}}
    names = {"recipe": "recipe", "rainfall_curves": "curves.json", "parent_record": "parent.json"}
    action["outputs"] = [_output(name, names[name]) for name in ("recipe", *outputs)]
    document["outputs"] = []
    return document


def _run(document: dict[str, Any], store_root: Path, work: Path) -> Any:
    path = write_payload(document, work.parent, f"payload-{len(list(work.parent.glob('payload-*')))}.json")
    return cli.run_payload(cli.load_payload_file(path), cli.local_store_factory(store_root), work_root=work)


def _recipe(store: Path) -> Any:
    from stochastics.recipe.parquet import read_recipe

    return read_recipe(store / OUTPUT / "parametric" / "recipe")


def _binding(catalog_path: Path, watershed: Path, domain: Path) -> tuple[Any, Any]:
    """The catalog and its kernels with the watershed as their one sub-basin, as the plugin binds them."""
    from stochastics.catalog.blob import load_blob
    from stochastics.catalog.readers import read_geojson_polygon
    from stochastics.geometry.spatial import rasterize, valid_placements
    from stochastics.transposition.kernels import ResponseKernels

    catalog, _, valid = load_blob(catalog_path)
    mask = rasterize(read_geojson_polygon(watershed, "TEST", "TEST"), catalog.grid)
    covered = rasterize(read_geojson_polygon(domain, "TEST", "TEST"), catalog.grid).restrict(valid)
    region = valid_placements(mask, covered)
    return catalog, ResponseKernels(catalog, mask, region, [mask]).prepare()


def _six_storm() -> tuple[Any, Any]:
    return _binding(FIXTURE / "synthetic-six-storm.stormcat", FIXTURE / "watershed.geojson",
                    FIXTURE / "transposition-domain.geojson")


def _engine(block: dict[str, Any], catalog: Any, kernels: Any, *, domain: Any = None, **resolve: Any) -> Any:
    """The recipe of the block from the Stochastics calls alone."""
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.options import SstOptions
    from stochastics.recipe.sst import generate_sst_fixed_quota, generate_sst_poisson_years
    from stochastics.recipe.study import resolve_parent
    from stochastics.sampling.stratify import MagnitudeStratification
    from stochastics.transposition.designs import ParametricTranspositionDesign
    from stochastics.transposition.kernels import ResponseKernels

    spec = {k: v for k, v in block["parent"].items() if k not in ("regional_ratios", "basin_index", "experimental")}
    document: dict[str, Any] = {"critical_duration_hours": GRID[2], "parent": spec}
    if spec["kind"] == "regional":
        document["domain"] = {"method": "grow", "experimental": True}
    options = SstOptions.from_dict(document)
    bound = catalog
    if spec["kind"] == "user" and spec["user"]["form"] == "pot-gpd":
        bound = catalog.with_arrival_rate(spec["user"]["rate"], "user_specified")
    parent = resolve_parent(options, catalog=bound, domain=domain, depth_units="mm", kernels=kernels, **resolve)
    if parent.fit is not None:
        bound = parent.fit.rated_catalog(catalog)
    storm_rate = catalog.operative_arrival_rate if bound is not catalog else None
    if bound is not catalog:
        kernels = ResponseKernels(bound, kernels.watershed, kernels.placement_region, kernels.sub_basin_masks).prepare()
    magnitude = MagnitudeStratification.from_dict(block["magnitude"]) if "magnitude" in block else None
    minimum = parent.fit.minimum_pattern_depth if parent.fit is not None else 0.0
    design = ParametricTranspositionDesign(parent.definition, "mm", block["band_ends"], magnitude=magnitude,
                                           minimum_pattern_depth=minimum,
                                           pattern_pairing=block.get("pattern_pairing", "knn"),
                                           pattern_neighbours=block.get("pattern_neighbours", 50))
    grid = GridDeclaration(*GRID, unit_system="Metric")
    rule = block["parent"].get("below_threshold", "empirical")
    if block["scope"] == "annual":
        return generate_sst_fixed_quota(design, bound, kernels, grid=grid,
                                        events_per_stratum=block["events_per_stratum"], master_seed=4242,
                                        weight_scope="fixed-quota-annual", below_threshold=rule, storm_rate=storm_rate)
    return generate_sst_poisson_years(design, bound, kernels, grid=grid, years=block["synthetic_years"],
                                      master_seed=4242, below_threshold=rule, storm_rate=storm_rate)


@pytest.fixture
def store(tmp_path: Path) -> tuple[Path, Path]:
    store_root = tmp_path / "stores"
    return store_root, seed_store(store_root)


# -- stated parents on the six-storm fixture ---------------------------------------------------------------------

@pytest.mark.parametrize(("parent", "scope"), [(ANNUAL_GEV, "annual"), (ANNUAL_GEV, "poisson"), (POT_GPD, "annual"),
                                                (POT_GPD, "poisson"), (REGIONAL, "annual")],
                         ids=["gev-annual", "gev-poisson", "pot-annual", "pot-poisson", "regional-annual"])
def test_a_stated_parent_writes_the_engines_recipe(store, tmp_path: Path, parent: dict, scope: str) -> None:
    from stochastics.recipe.study import DomainResult

    # Arrange
    store_root, seeded = store
    block = _block(parent, scope)

    # Act
    outcome, = _run(_payload(block), store_root, tmp_path / "work")

    # Assert: one fingerprint with the engine's calls, and the layout's weight scope
    catalog, kernels = _six_storm()
    domain = None
    resolve: dict[str, Any] = {}
    if parent["kind"] == "regional":
        ratios = parent["regional_ratios"]
        domain = DomainResult("grow", None, None, None, regional=(ratios["l_cv"], ratios["t3"], ratios["t4"]))
        resolve["basin_index"] = parent["basin_index"]
    engine = _engine(block, catalog, kernels, domain=domain, **resolve)
    ours = _recipe(seeded)
    assert ours.manifest.fingerprint == engine.manifest.fingerprint
    assert ours.manifest.weight_scope == ("fixed-quota-annual" if scope == "annual" else "iid-event")
    assert outcome.summary["parametric_parent"]["kind"] == parent["kind"]


@pytest.mark.parametrize("pairing", ["knn", "rank-band"])
def test_the_pattern_pairing_reaches_the_design_and_its_recipe(store, tmp_path: Path, pairing: str) -> None:
    # Arrange
    store_root, seeded = store
    block = _block(ANNUAL_GEV, pattern_pairing=pairing)

    # Act
    _run(_payload(block), store_root, tmp_path / "work")

    # Assert: the engine's recipe under the same pairing; a kNN design records it, a rank-band design does not
    catalog, kernels = _six_storm()
    ours = _recipe(seeded)
    assert ours.manifest.fingerprint == _engine(block, catalog, kernels).manifest.fingerprint
    design = ours.manifest.configuration["design"]
    if pairing == "knn":
        assert (design["pattern_pairing"], design["pattern_neighbours"]) == ("knn", NEIGHBOURS)
        assert "diag__donor_storm_count" in ours.events().columns
    else:
        assert "pattern_pairing" not in design and "diag__donor_storm_count" not in ours.events().columns


def test_a_regional_parent_chooses_its_family_from_the_site_maxima(store, tmp_path: Path) -> None:
    import numpy as np
    from stochastics.domain.grow import homogeneity
    from stochastics.recipe.study import DomainResult

    # Arrange: twelve correlated-free sites of thirty GEV annual maxima, one year missing at one site
    store_root, seeded = store
    rng = np.random.default_rng(11)
    maxima = 4.0 + rng.gumbel(0.0, 1.0, size=(12, 30)) + 2.0
    maxima[3, 7] = np.nan
    path = seeded / DATA / "regional" / "site-maxima.csv"
    path.parent.mkdir(parents=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow([str(1990 + year) for year in range(30)])
        writer.writerows([["" if np.isnan(v) else repr(float(v)) for v in row] for row in maxima])
    parent = {"kind": "regional", "basin_index": 5.0, "homogeneity_simulations": 20, "homogeneity_seed": 7,
              "experimental": True}
    document = _payload(_block(parent), outputs=("parent_record",))
    document["inputs"].append({"name": "site_maxima", "paths": {
        "default": "{ATTR::scenario}/data/regional/site-maxima.csv"}, "data_paths": {}, "store_name": "FFRD"})

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert: the family and the recipe are resolve_parent's on the same sites, ratios and simulations
    from stochastics.recipe.options import SstOptions
    from stochastics.recipe.study import resolve_parent

    catalog, kernels = _six_storm()
    domain = DomainResult("grow", None, None, None,
                          regional=homogeneity.regional_ratios(homogeneity.site_ratios(maxima)), site_maxima=maxima)
    options = SstOptions.from_dict({"critical_duration_hours": GRID[2],
                                    "domain": {"method": "grow", "experimental": True},
                                    "parent": {"kind": "regional"},
                                    "sampling": {"rainfall": {"homogeneity_simulations": 20, "seed": 7}}})
    expected = resolve_parent(options, catalog=catalog, domain=domain, basin_index=5.0, depth_units="mm")
    record = json.loads((seeded / OUTPUT / "parametric" / "parent.json").read_text(encoding="utf-8"))
    assert record["family_selection"]["family"] == expected.record["family_selection"]["family"]
    assert record["definition"] == expected.record["definition"]
    assert record["qualification"] == "unqualified"


def test_the_rainfall_curves_read_the_recipe_without_changing_it(store, tmp_path: Path) -> None:
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.options import SstOptions
    from stochastics.recipe.parametric import parametric_rainfall_curves
    from stochastics.recipe.study import resolve_parent
    from stochastics.sampling.stratify import MagnitudeStratification
    from stochastics.transposition.designs import ParametricTranspositionDesign

    # Arrange
    store_root, seeded = store
    block = _block(ANNUAL_GEV, rainfall_curves_aeps=[0.5, 0.1, 0.01])
    _run(_payload(block), store_root, tmp_path / "plain")
    plain = _recipe(seeded).manifest.fingerprint

    # Act
    _run(_payload(block, outputs=("rainfall_curves", "parent_record")), store_root, tmp_path / "curves")

    # Assert: the recipe is unchanged, and the curves are the engine's on the basin and the watershed
    assert _recipe(seeded).manifest.fingerprint == plain
    document = json.loads((seeded / OUTPUT / "parametric" / "curves.json").read_text(encoding="utf-8"))
    catalog, kernels = _six_storm()
    options = SstOptions.from_dict({"critical_duration_hours": GRID[2], "parent": ANNUAL_GEV})
    parent = resolve_parent(options, catalog=catalog, domain=None, depth_units="mm")
    design = ParametricTranspositionDesign(parent.definition, "mm", [0.5, 1.0],
                                           magnitude=MagnitudeStratification.from_dict(MAGNITUDE),
                                           pattern_neighbours=NEIGHBOURS)
    engine = parametric_rainfall_curves(design, catalog, kernels, grid=GridDeclaration(*GRID, unit_system="Metric"),
                                        scope="annual", master_seed=4242, events_per_stratum=3, aeps=[0.5, 0.1, 0.01],
                                        sub_basin_names=["watershed"])
    assert (document["contract"], document["version"]) == ("stochastics-plugin.parametric-rainfall-curves", "1.0")
    assert document["scales"] == ["basin", "watershed"] and document["aeps"] == [0.5, 0.1, 0.01]
    assert document["level_at_aep"] == engine.level_at_aep.tolist()
    assert document["recipe_fingerprint"] == plain
    assert len(document["scale_factors"]) == 2
    assert document["parent"]["definition"] == parent.record["definition"]


# -- the pooled catalog parent on a sixty-storm synthetic catalog ------------------------------------------------

def _sixty_storm(directory: Path) -> tuple[Path, Path, Path]:
    """Write a one-row, twelve-cell catalog of sixty four-hour storms over thirty years, with its polygons."""
    import numpy as np
    from stochastics.catalog import CatalogStorm, StormCatalog
    from stochastics.catalog.blob import BlobProvenance, write_catalog_blob
    from stochastics.geometry import Grid

    rng = np.random.default_rng(3)
    grid = Grid(0.0, 0.0, 1.0, 1.0, rows=1, columns=12, crs="TEST")
    storms = []
    for _ in range(60):
        field = rng.gamma(2.0, 1.0, size=(4, 1, 12)) * rng.pareto(4.0) * 0.5
        date = datetime(1990, 1, 1) + timedelta(days=int(rng.integers(0, 30 * 365)))
        storms.append(CatalogStorm(field.astype(np.float32), 0, 0, 1.0, date, 0, 0, float(field.sum(0).max()), 30.0))
    storms.sort(key=lambda storm: storm.storm_date)
    directory.mkdir(parents=True, exist_ok=True)
    catalog = directory / "sixty-storm.stormcat"
    write_catalog_blob(StormCatalog(grid, storms, 30.0, 2.0, 1.0), catalog,
                       provenance=BlobProvenance("sixty synthetic storms"))

    def square(path: Path, right: float) -> Path:
        ring = [[0.0, 0.0], [right, 0.0], [right, 1.0], [0.0, 1.0], [0.0, 0.0]]
        path.write_text(json.dumps({"type": "Polygon", "coordinates": [ring]}), encoding="utf-8")
        return path

    return catalog, square(directory / "watershed.geojson", 2.0), square(directory / "domain.geojson", 12.0)


@pytest.mark.parametrize("parent", [
    {"kind": "catalog-pooled-gpd", "threshold": 1.0},
    {"kind": "catalog-pooled-gpd", "threshold": 1.0, "season": "seasonal", "change_points": [100, 250]},
], ids=["pooled", "seasonal-stated"])
def test_the_pooled_catalog_parent_is_fitted_and_binds_the_rerated_catalog(store, tmp_path: Path,
                                                                           parent: dict) -> None:
    # Arrange: the sixty-storm catalog in place of the fixture's
    store_root, seeded = store
    catalog_path, watershed, domain = _sixty_storm(seeded / DATA / "sixty")
    block = _block(parent, "poisson", synthetic_years=30)
    document = _payload(block, outputs=("parent_record",), time_step_hours="1", window_steps="8",
                        critical_duration_hours="2")
    for source in document["inputs"]:
        source["paths"]["default"] = {"catalog": "{ATTR::scenario}/data/sixty/sixty-storm.stormcat",
                                      "watershed": "{ATTR::scenario}/data/sixty/watershed.geojson",
                                      "transposition_domain": "{ATTR::scenario}/data/sixty/domain.geojson"}[
                                          source["name"]]

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert: the fit's record, and the recipe of the engine's calls on the re-rated catalog
    from stochastics.recipe import GridDeclaration
    from stochastics.recipe.options import SstOptions
    from stochastics.recipe.sst import generate_sst_poisson_years
    from stochastics.recipe.study import resolve_parent
    from stochastics.transposition.designs import ParametricTranspositionDesign
    from stochastics.transposition.kernels import ResponseKernels

    catalog, kernels = _binding(catalog_path, watershed, domain)
    options = SstOptions.from_dict({"critical_duration_hours": 2.0, "parent": parent})
    resolved = resolve_parent(options, catalog=catalog, domain=None, depth_units="mm", kernels=kernels)
    rated = resolved.fit.rated_catalog(catalog)
    design = ParametricTranspositionDesign(resolved.definition, "mm", [0.5, 1.0],
                                           minimum_pattern_depth=resolved.fit.minimum_pattern_depth,
                                           pattern_neighbours=NEIGHBOURS)
    engine = generate_sst_poisson_years(
        design, rated,
        ResponseKernels(rated, kernels.watershed, kernels.placement_region, [kernels.watershed]).prepare(),
        grid=GridDeclaration(1.0, 8, 2.0, unit_system="Metric"), years=30, master_seed=4242,
        storm_rate=resolved.fit.operative_storm_rate)
    assert _recipe(seeded).manifest.fingerprint == engine.manifest.fingerprint
    record = json.loads((seeded / OUTPUT / "parametric" / "parent.json").read_text(encoding="utf-8"))
    assert record["basin_parent"] == json.loads(json.dumps(resolved.fit.to_dict()))
    assert record["basin_parent"]["change_points"] == parent.get("change_points")


def test_the_rerated_catalog_shares_the_bound_kernels_preparation(store, tmp_path: Path, monkeypatch) -> None:
    # Arrange: the pooled parent re-rates the catalog; count every kernel preparation of the run
    from stochastics.transposition.kernels import ResponseKernels

    store_root, seeded = store
    _sixty_storm(seeded / DATA / "sixty")
    document = _payload(_block({"kind": "catalog-pooled-gpd", "threshold": 1.0}, "poisson", synthetic_years=30),
                        time_step_hours="1", window_steps="8", critical_duration_hours="2")
    for source in document["inputs"]:
        source["paths"]["default"] = {"catalog": "{ATTR::scenario}/data/sixty/sixty-storm.stormcat",
                                      "watershed": "{ATTR::scenario}/data/sixty/watershed.geojson",
                                      "transposition_domain": "{ATTR::scenario}/data/sixty/domain.geojson"}[
                                          source["name"]]
    prepared = []
    prepare = ResponseKernels.prepare

    def counted(self: ResponseKernels) -> ResponseKernels:
        if not self.is_prepared:
            prepared.append(self.catalog.content_fingerprint)
        return prepare(self)

    monkeypatch.setattr(ResponseKernels, "prepare", counted)

    # Act
    _run(document, store_root, tmp_path / "work")

    # Assert: the binding's kernels are prepared once; the re-rated catalog reuses that preparation
    assert len(prepared) == 1, prepared


def test_the_sample_payload_writes_the_engines_recipe(store, tmp_path: Path) -> None:
    store_root, seeded = store
    document = payload_document("sample-events-parametric")
    _run(document, store_root, tmp_path / "work")
    attributes = document["actions"][0]["attributes"]
    block = json.loads(attributes["parametric"])
    catalog, kernels = _six_storm()
    from stochastics.recipe.parquet import read_recipe

    ours = read_recipe(seeded / OUTPUT / "recipes" / "parametric" / "recipe")
    engine = _engine(block, catalog, kernels)
    assert ours.manifest.fingerprint == engine.manifest.fingerprint


# -- refusals ----------------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("block", "attributes", "match"), [
    (_block({"kind": "catalog-pooled-gpd", "threshold": 1.0}), {}, "too few storms"),
    (_block(ANNUAL_GEV), {"uncertainty_mode": "FullUncertainty", "realization_count": "2"}, "PointEstimate"),
    (_block(ANNUAL_GEV), {"events_per_stratum": "3"}, "belong to the other storm-transposition generators"),
    (_block(ANNUAL_GEV), {"basin_hit_probability": "0.5"}, "basin_hit_probability"),
    (_block(ANNUAL_GEV, synthetic_years=10), {}, "belongs to scope poisson"),
    (_block(ANNUAL_GEV, pattern_neighbours=7), {}, "pattern_neighbours"),
    (_block({**ANNUAL_GEV, "season": "seasonal"}), {}, "parent.season"),
    (_block({**ANNUAL_GEV, "basin_index": 3.0}), {}, "belongs to a regional parent"),
    (_block({"kind": "user", "user": {"form": "annual", "family": "GeneralizedExtremeValue", "parameters": [1.0]}}),
     {}, "parameters"),
    (_block({"kind": "catalog-pooled-gpd", "threshold": 1.0, "change_points": [100, 250]}), {}, "change_points"),
    (_block({"kind": "regional", "basin_index": 5.0, "regional_family": "GEV", "experimental": True}), {},
     "exactly one of"),
    (_block({"kind": "regional", "basin_index": 5.0, "regional_ratios": {"l_cv": 0.2, "t3": 0.1, "t4": 0.1},
             "experimental": True}), {}, "regional_family auto"),
    (_block({k: v for k, v in REGIONAL.items() if k != "experimental"}), {}, "experimental"),
    (_block({**ANNUAL_GEV, "experimental": True}), {}, "belongs to a regional parent"),
    (_block({**POT_GPD, "below_threshold": "scale"}, "poisson"), {}, "scale"),
], ids=["pooled-too-few-storms", "full-uncertainty", "fixed-quota-count", "hit-probability", "other-scope-count",
        "season-of-user", "index-of-user", "parameter-count", "change-points-pooled", "regional-without-region",
        "regional-auto-without-sites", "regional-without-opt-in", "opt-in-of-user", "scale-under-poisson",
        "neighbours-above-storms"])
def test_parametric_refusals_exit_2(store, tmp_path: Path, block: dict, attributes: dict, match: str) -> None:
    store_root, seeded = store
    with pytest.raises(ConfigurationError, match=match) as raised:
        _run(_payload(block, **attributes), store_root, tmp_path / "work")
    assert raised.value.exit_code == 2
    assert not (seeded / OUTPUT / "parametric" / "recipe").exists()


def test_the_block_belongs_to_the_parametric_generator(store, tmp_path: Path) -> None:
    store_root, _ = store
    document = _payload(_block(ANNUAL_GEV), transposition_generator="fixed-quota",
                        transposition_design={"type": "UniformTranspositionDesign", "strata_count": 1},
                        events_per_stratum="2")
    with pytest.raises(ConfigurationError, match="belongs to transposition_generator 'parametric'"):
        _run(document, store_root, tmp_path / "work")


def test_the_parametric_generator_refuses_the_event_manifest_view(store, tmp_path: Path) -> None:
    store_root, _ = store
    document = _payload(_block(ANNUAL_GEV))
    document["actions"][0]["outputs"].append(_output("event_manifest", "manifests"))
    with pytest.raises(ConfigurationError, match="no event-manifest view"):
        _run(document, store_root, tmp_path / "work")


@pytest.mark.parametrize(("block", "path"), [
    ({**_block(ANNUAL_GEV), "magnitude": None}, "magnitude"),
    ({k: v for k, v in _block(ANNUAL_GEV).items() if k != "magnitude"}, "magnitude"),
    (_block({"kind": "none"}), "kind"),
    (_block({**ANNUAL_GEV, "threshold_count": 3}), "threshold_count"),
    ({**_block(ANNUAL_GEV), "scope": "monthly"}, "scope"),
    (_block({**ANNUAL_GEV, "change_points": [0, 400]}), "change_points"),
    (_block(ANNUAL_GEV, pattern_pairing="nearest"), "pattern_pairing"),
    (_block(ANNUAL_GEV, pattern_neighbours=0), "pattern_neighbours"),
], ids=["null-magnitude", "missing-magnitude", "kind-none", "unknown-parent-key", "unknown-scope",
        "change-points-range", "unknown-pairing", "no-neighbours"])
def test_the_schema_refuses_a_malformed_block(tmp_path: Path, block: dict, path: str) -> None:
    payload = write_payload(_payload(block), tmp_path)
    with pytest.raises(ConfigurationError, match="/attributes/parametric") as caught:
        cli.validate_payload(cli.load_payload_file(payload))
    assert path in str(caught.value) and caught.value.exit_code == 2
