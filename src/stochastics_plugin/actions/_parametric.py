"""The parametric generator of the storm-transposition family of ``sample-events`` (``parametric``).

``transposition_generator: parametric`` keeps the catalog's storms as patterns and takes each synthetic event's
basin-average depth from a parent distribution (Stochastics guide *Parametric storm transposition*). The
``parametric`` attribute maps one to one onto the Stochastics options and calls:

- ``parent``: the ``parent`` block of the study options (``stochastics.recipe.options.ParentSettings``), resolved by
  ``stochastics.recipe.study.resolve_parent`` at the run's ``critical_duration_hours``:

  - ``user``: ``user`` (``UserParent``): an annual family of ``pynumerics.distributions.FAMILIES`` with its
    parameters, or a GPD over a threshold at a Poisson rate (``pot-gpd``);
  - ``catalog-pooled-gpd``: ``stochastics.transposition.basin_parent.fit_basin_parent`` on the binding's kernels:
    ``threshold`` (a depth, or ``score-test`` over ``threshold_candidates``), ``season`` (``pooled`` or ``seasonal``)
    and the optional stated seasonal ``change_points``;
  - ``regional``: the growth curve of a homogeneous region times the basin index: the region's
    record-length-weighted L-moment ratios are ``regional_ratios`` or come from the ``site_maxima`` input
    (``stochastics.domain.grow.homogeneity``), the family is ``regional_family`` or, ``auto``, chosen by Hosking and
    Wallis's Z on the sites (``regional_simulation``; ``homogeneity_simulations`` simulated regions from
    ``homogeneity_seed``), and the index is ``basin_index`` or the exact SST curve's mean annual maximum
    (``stochastics.uncertainty.exact_curve.prepare_exact_rainfall_curve``);

  and ``below_threshold`` (``empirical``, ``zero-event`` or ``scale``).
- the design: ``stochastics.transposition.designs.ParametricTranspositionDesign`` of the parent's definition
  (``depth_units``, ``band_ends``, ``scaling_mode``, ``magnitude``, ``pattern_depth_exponent``,
  ``minimum_pattern_depth``, by default the pooled parent's threshold and 0 otherwise, ``pattern_pairing``, ``knn``
  by default or ``rank-band``, and ``pattern_neighbours``, 50 by default);
- the layout ``scope``: ``annual``, ``generate_sst_fixed_quota(..., weight_scope="fixed-quota-annual")`` over the
  strata of ``magnitude`` with ``events_per_stratum`` synthetic years each, or ``poisson``,
  ``generate_sst_poisson_years`` over ``synthetic_years`` Poisson years.

A peaks-over-threshold parent (the pooled fit, or a stated ``pot-gpd``) is bound to the catalog re-rated to its
exceedance rate (``StormCatalog.with_arrival_rate``, as ``BasinParentFit.rated_catalog`` does), with kernels prepared
on it; the catalog's own storm rate is passed as ``storm_rate``, so under ``empirical`` the pairs below the threshold
keep their catalog rates. The kernels bind the watershed as their one sub-basin, as for every parametric design.

The optional ``rainfall_curves`` output holds ``stochastics.recipe.parametric.parametric_rainfall_curves`` on the
basin and the watershed at ``rainfall_curves_aeps``: the rainfall check of the recipe before routing. The optional
``parent_record`` output holds the resolved parent's record. Every refusal of the block, of the resolution or of the
generators is a refusal of the configuration (exit 2). Every computation is a Stochastics call; this module reads the
declarations and routes them.
"""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["CURVES_CONTRACT", "CURVES_OUTPUT", "PARAMETRIC_ATTRIBUTE", "PARAMETRIC_GENERATOR", "PARENT_OUTPUT",
           "SITE_MAXIMA_INPUT", "ResolvedParent", "generate", "precheck", "read_site_maxima", "resolve_parent"]

PARAMETRIC_GENERATOR = "parametric"
"""The ``transposition_generator`` of the parametric design over a resolved parent."""

PARAMETRIC_ATTRIBUTE = "parametric"
"""The attribute that declares the parent, the design and the layout."""

SITE_MAXIMA_INPUT = "site_maxima"
"""The optional input of a regional parent: the annual maxima of the region's sites."""

CURVES_OUTPUT = "rainfall_curves"
"""The optional output of the recipe's rainfall-frequency curves by scale."""

PARENT_OUTPUT = "parent_record"
"""The optional output of the resolved parent's record."""

CURVES_CONTRACT = ("stochastics-plugin.parametric-rainfall-curves", "1.0")
"""The contract and version of the ``rainfall_curves`` document."""

REGIONAL_KEYS: tuple[str, ...] = ("regional_ratios", "basin_index", "homogeneity_simulations", "homogeneity_seed",
                                  "experimental")
"""The keys of ``parametric.parent`` a regional parent reads beside the study options' ``parent`` block: the
region's ratios, the basin index, the Z test's simulations and seed, and the opt-in to the experimental grown
domain (the options' ``domain`` and ``sampling.rainfall`` settings, which a grown domain carries in a study)."""

GENERATOR_ONLY: tuple[str, ...] = ("transposition_design", "events_per_stratum", "knowledge_group_count",
                                   "realizations_per_chunk", "basin_hit_probability", "event_sampler",
                                   "event_count", "synthetic_years", "below_threshold", "parent_strata")
"""Attributes of the other storm-transposition generators, which a parametric payload must not set (its counts, its
below-threshold rule and its parent live in the ``parametric`` block)."""

_SCOPE_COUNTS = {"annual": "events_per_stratum", "poisson": "synthetic_years"}
"""The count each layout takes inside the block."""


def _block(attributes: dict[str, Any]) -> dict[str, Any]:
    """Return the ``parametric`` block, refusing a payload without one."""
    block = attributes.get(PARAMETRIC_ATTRIBUTE)
    if not isinstance(block, dict):
        raise ConfigurationError(f"transposition_generator {PARAMETRIC_GENERATOR!r} needs the {PARAMETRIC_ATTRIBUTE} "
                                 "block: the parent, the design and the layout.")
    return block


def _options(block: dict[str, Any], critical_duration_hours: float) -> Any:
    """Return the study options of the block's parent (``SstOptions``), refusing what they refuse."""
    from stochastics.recipe.options import SstOptions

    parent = {key: value for key, value in block["parent"].items() if key not in REGIONAL_KEYS}
    document: dict[str, Any] = {"critical_duration_hours": critical_duration_hours, "parent": parent}
    if parent.get("kind") == "regional":
        if block["parent"].get("experimental") is not True:
            raise ConfigurationError(f"{PARAMETRIC_ATTRIBUTE}.parent.kind regional reads the growth curve of a grown "
                                     "(GROW) region, which is experimental: it fails a line of its verification. "
                                     f"Set {PARAMETRIC_ATTRIBUTE}.parent.experimental to true to run it.")
        document["domain"] = {"method": "grow", "experimental": True}
        rainfall = {name: block["parent"][key] for key, name in (("homogeneity_simulations", "homogeneity_simulations"),
                                                                 ("homogeneity_seed", "seed"))
                    if key in block["parent"]}
        if rainfall:
            document["sampling"] = {"rainfall": rainfall}
    with refusals("parametric.parent", parsing=True):
        return SstOptions.from_dict(document)


def precheck(attributes: dict[str, Any]) -> None:
    """Refuse, before any input is fetched, a parametric payload the generators cannot serve (exit 2).

    Parameters
    ----------
    attributes : dict
        The validated storm-transposition attributes, defaults included.

    Raises
    ------
    ConfigurationError
        For a run outside a ``PointEstimate`` recipe without catalog uncertainty, an attribute of another generator,
        the other layout's count, a regional key under another parent kind, or a parent the study options refuse
        (``SstOptions``, ``ParentSettings``, ``UserParent``).
    """
    from stochastics_plugin.actions._mode2 import set_attributes

    mode = attributes["uncertainty_mode"]
    if mode != "PointEstimate" or attributes["catalog_uncertainty"] != "none":
        raise ConfigurationError(f"transposition_generator {PARAMETRIC_GENERATOR!r} lays its events over synthetic "
                                 f"years in a PointEstimate recipe without catalog uncertainty; got uncertainty_mode "
                                 f"{mode!r} and catalog_uncertainty {attributes['catalog_uncertainty']!r}.")
    given = set_attributes(attributes, GENERATOR_ONLY)
    if given:
        raise ConfigurationError(f"{', '.join(given)} belong to the other storm-transposition generators; "
                                 f"transposition_generator {PARAMETRIC_GENERATOR!r} reads its parent, counts and "
                                 f"below-threshold rule from the {PARAMETRIC_ATTRIBUTE} block.")
    block = _block(attributes)
    scope = block["scope"]
    other = _SCOPE_COUNTS["poisson" if scope == "annual" else "annual"]
    if other in block:
        raise ConfigurationError(f"{PARAMETRIC_ATTRIBUTE}.{other} belongs to scope "
                                 f"{'poisson' if scope == 'annual' else 'annual'}; {PARAMETRIC_ATTRIBUTE}.scope is "
                                 f"{scope!r}.")
    kind = block["parent"]["kind"]
    stray = [key for key in REGIONAL_KEYS if key in block["parent"]]
    if kind != "regional" and stray:
        raise ConfigurationError(f"{PARAMETRIC_ATTRIBUTE}.parent.{stray[0]} belongs to a regional parent; "
                                 f"{PARAMETRIC_ATTRIBUTE}.parent.kind is {kind!r}.")
    _options(block, float(attributes["critical_duration_hours"]))


def read_site_maxima(path: Path) -> Any:
    """Read the ``site_maxima`` input: one row per site, one column per year, under a header row naming the years.

    Parameters
    ----------
    path : pathlib.Path
        The local CSV file. An empty cell is a year without a positive maximum.

    Returns
    -------
    numpy.ndarray
        ``(sites, years)`` annual maxima, NaN where a year holds none.

    Raises
    ------
    InputError
        When the file cannot be read as UTF-8 CSV (exit 3).
    ConfigurationError
        When it holds no site, a row of another length than the header, or a value that is not a positive finite
        number (exit 2).
    """
    import numpy as np

    with reading_input(SITE_MAXIMA_INPUT):
        with path.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
    if len(rows) < 2:
        raise ConfigurationError("site_maxima holds no site: give a header row naming the years and one row per "
                                 "site.", data_source=SITE_MAXIMA_INPUT)
    years = len(rows[0])
    values = np.full((len(rows) - 1, years), np.nan)
    for site, row in enumerate(rows[1:]):
        if len(row) != years:
            raise ConfigurationError(f"site_maxima row {site + 1} holds {len(row)} values; the header names {years} "
                                     "years.", data_source=SITE_MAXIMA_INPUT)
        for year, cell in enumerate(row):
            if not cell.strip():
                continue
            try:
                value = float(cell)
            except ValueError:
                value = math.nan
            if not (math.isfinite(value) and value > 0.0):
                raise ConfigurationError(f"site_maxima row {site + 1}, column {year + 1} is {cell!r}: give a positive "
                                         "annual maximum, or leave the cell empty for a year without one.",
                                         data_source=SITE_MAXIMA_INPUT)
            values[site, year] = value
    return values


@dataclass(frozen=True)
class ResolvedParent:
    """A resolved parent with the catalog its recipe binds.

    Parameters
    ----------
    parent : stochastics.recipe.study.ParentResult
        The parent: its definition, annual law and record.
    catalog : stochastics.catalog.StormCatalog
        The catalog the recipe binds: re-rated to the exceedance rate of a peaks-over-threshold parent, else the
        binding's own.
    storm_rate : float or None
        The catalog's own storm rate when the bound catalog is re-rated (the ``empirical`` rule's ``R``), else None.
    minimum_pattern_depth : float
        The design's default ``minimum_pattern_depth``: the pooled parent's threshold, else 0.
    """

    parent: Any
    catalog: Any
    storm_rate: float | None
    minimum_pattern_depth: float


def resolve_parent(block: dict[str, Any], *, critical_duration_hours: float, catalog: Any, kernels: Any,
                   site_maxima: Any = None) -> ResolvedParent:
    """Resolve the block's parent on the binding (``stochastics.recipe.study.resolve_parent``).

    Parameters
    ----------
    block : dict
        The ``parametric`` block.
    critical_duration_hours : float
        The run's critical duration, the parent's.
    catalog : stochastics.catalog.StormCatalog
        The bound catalog.
    kernels : stochastics.transposition.kernels.ResponseKernels
        Its prepared kernels, whose pairs the pooled parent is fitted to and whose exact curve gives a regional
        parent's default index.
    site_maxima : numpy.ndarray, optional
        The ``site_maxima`` input of a regional parent.

    Returns
    -------
    ResolvedParent
        The parent and the catalog its recipe binds.

    Raises
    ------
    ConfigurationError
        When a regional parent has both or neither of ``regional_ratios`` and ``site_maxima``, chooses its family
        without ``site_maxima``, or when Stochastics refuses the resolution (exit 2).
    """
    from stochastics.recipe.study import resolve_parent as resolve

    options = _options(block, critical_duration_hours)
    spec = block["parent"]
    units = block["depth_units"]
    domain = None
    arguments: dict[str, Any] = {}
    if spec["kind"] == "regional":
        domain = _regional_domain(spec, site_maxima)
        if "basin_index" in spec:
            arguments["basin_index"] = float(spec["basin_index"])
        else:
            from stochastics.uncertainty.exact_curve import prepare_exact_rainfall_curve

            with refusals("the exact rainfall curve of the regional index"):
                arguments["rainfall_curve"] = prepare_exact_rainfall_curve(
                    kernels, depth_units=units, critical_duration_hours=critical_duration_hours)
    elif site_maxima is not None:
        raise ConfigurationError("The site_maxima input belongs to a regional parent; parametric.parent.kind is "
                                 f"{spec['kind']!r}.", data_source=SITE_MAXIMA_INPUT)
    user = options.parent.user
    pot = user is not None and user.form == "pot-gpd"
    with refusals("the parent resolution"):
        bound = catalog.with_arrival_rate(user.rate, "user_specified") if pot else catalog
        parent = resolve(options, catalog=bound, domain=domain, depth_units=units, kernels=kernels, **arguments)
        if parent.fit is not None:
            bound = parent.fit.rated_catalog(catalog)
    rerated = bound is not catalog
    minimum = parent.fit.minimum_pattern_depth if parent.fit is not None else 0.0
    return ResolvedParent(parent, bound, float(catalog.operative_arrival_rate) if rerated else None, minimum)


def _regional_domain(spec: dict[str, Any], site_maxima: Any) -> Any:
    """Return the grown-domain stand-in ``resolve_parent`` reads a regional parent's ratios and sites from."""
    from stochastics.recipe.study import DomainResult

    ratios = spec.get("regional_ratios")
    if (ratios is None) == (site_maxima is None):
        raise ConfigurationError("A regional parent needs exactly one of parametric.parent.regional_ratios (the "
                                 "region's L-CV, t3 and t4) and the site_maxima input (the sites' annual maxima).")
    if site_maxima is None:
        if spec.get("regional_family", "auto") == "auto":
            raise ConfigurationError("parametric.parent.regional_family auto chooses the family by Hosking and "
                                     "Wallis's Z on the sites: give the site_maxima input, or state the family.")
        regional = (float(ratios["l_cv"]), float(ratios["t3"]), float(ratios["t4"]))
        return DomainResult("grow", None, None, None, regional=regional)
    from stochastics.domain.grow import homogeneity

    with refusals("the regional ratios of site_maxima"):
        regional = homogeneity.regional_ratios(homogeneity.site_ratios(site_maxima))
    return DomainResult("grow", None, None, None, regional=regional, site_maxima=site_maxima)


def _design(block: dict[str, Any], resolved: ResolvedParent) -> Any:
    """Return the block's ``ParametricTranspositionDesign`` of the resolved parent."""
    from stochastics.sampling.stratify import MagnitudeStratification
    from stochastics.transposition.designs import ParametricTranspositionDesign

    with refusals("the parametric design", parsing=True):
        magnitude = (MagnitudeStratification.from_dict(dict(block["magnitude"])) if "magnitude" in block else None)
        return ParametricTranspositionDesign(
            resolved.parent.definition, block["depth_units"], [float(x) for x in block["band_ends"]],
            scaling_mode=block.get("scaling_mode", "entire_pattern"), magnitude=magnitude,
            pattern_depth_exponent=float(block.get("pattern_depth_exponent", 0.0)),
            minimum_pattern_depth=float(block.get("minimum_pattern_depth", resolved.minimum_pattern_depth)),
            pattern_pairing=block.get("pattern_pairing", "knn"),
            pattern_neighbours=int(block.get("pattern_neighbours", 50)))


def _plain(value: Any) -> Any:
    """Return arrays and NumPy scalars as JSON values, non-finite numbers as null."""
    import numpy as np

    if isinstance(value, np.ndarray):
        return _plain(value.tolist())
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, np.generic):
        value = value.item()
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


def _curves_document(curves: Any, record: dict[str, Any]) -> dict[str, Any]:
    """The ``rainfall_curves`` document of ``parametric_rainfall_curves``."""
    contract, version = CURVES_CONTRACT
    return _plain({
        "contract": contract, "version": version, "scope": curves.scope, "scales": list(curves.scales),
        "aeps": curves.aeps, "level_at_aep": curves.level_at_aep, "levels": curves.levels,
        "aep_at_level": curves.aep_at_level, "standard_error": curves.standard_error,
        "scale_factors": curves.scale_factors(), "deepest_pair_depth": curves.deepest_pair_depth,
        "rate_share_above_deepest_pair": curves.rate_share_above_deepest_pair,
        "annual_probability_above_deepest_pair": curves.annual_probability_above_deepest_pair,
        "sampled_share_above_deepest_pair": curves.sampled_share_above_deepest_pair,
        "recipe_fingerprint": curves.recipe.fingerprint, "parent": record})


def generate(context: ActionContext, binding: Any, kernels: Any, grid: Any) -> Any:
    """Resolve the parent, build the design and generate the recipe of the block's layout.

    Parameters
    ----------
    context : ActionContext
        The ``sample-events`` context: the ``parametric`` block, ``master_seed`` and ``minimum_basin_depth``, the
        optional ``site_maxima`` input and the optional ``rainfall_curves`` and ``parent_record`` outputs.
    binding : stochastics_plugin.actions._engine.Binding
        The catalog bound to its watershed and placements.
    kernels : stochastics.transposition.kernels.ResponseKernels
        The binding's kernels, with the watershed as their one sub-basin.
    grid : stochastics.recipe.GridDeclaration
        The model grid.

    Returns
    -------
    stochastics.recipe.model.Recipe
        The ``PointEstimate`` recipe: ``fixed-quota-annual`` rows for ``annual``, ``iid-event`` rows over Poisson
        years for ``poisson``.

    Raises
    ------
    ConfigurationError
        When the run declares the event-manifest view, or Stochastics refuses the parent, the design or the
        generation (exit 2).
    """
    from stochastics.recipe.parametric import parametric_rainfall_curves
    from stochastics.recipe.sst import generate_sst_fixed_quota, generate_sst_poisson_years

    a = context.attributes
    if context.has_output("event_manifest"):
        raise ConfigurationError(f"transposition_generator {PARAMETRIC_GENERATOR!r} has no event-manifest view: the "
                                 "view is the event list of the fixed-quota designs, and the recipe is the event "
                                 "record.", data_source="event_manifest")
    block = _block(a)
    path = context.optional_input(SITE_MAXIMA_INPUT)
    site_maxima = None if path is None else read_site_maxima(path)
    resolved = resolve_parent(block, critical_duration_hours=float(a["critical_duration_hours"]),
                              catalog=binding.catalog, kernels=kernels, site_maxima=site_maxima)
    design = _design(block, resolved)
    if resolved.catalog is not binding.catalog:
        # The re-rated catalog holds the same storms: its kernels share the binding's preparation.
        with refusals("the kernels of the re-rated catalog"):
            kernels = kernels.with_catalog(resolved.catalog)
    scope = block["scope"]
    count = int(block[_SCOPE_COUNTS[scope]])
    seed = int(a["master_seed"])
    rule = resolved.parent.record["below_threshold"]
    depth = float(a["minimum_basin_depth"])
    record = resolved.parent.record
    context.summary["parametric_parent"] = {"kind": record["kind"], "qualification": resolved.parent.qualification,
                                            "definition": record["definition"]}
    curves = None
    if context.has_output(CURVES_OUTPUT):
        aeps = block.get("rainfall_curves_aeps")
        with refusals("the parametric rainfall curves"):
            curves = parametric_rainfall_curves(
                design, resolved.catalog, kernels, grid=grid, scope=scope, master_seed=seed,
                **({"events_per_stratum": count} if scope == "annual" else {"years": count}),
                below_threshold=rule, storm_rate=resolved.storm_rate,
                aeps=None if aeps is None else [float(p) for p in aeps], sub_basin_names=["watershed"])
        context.output(CURVES_OUTPUT).write_text(json.dumps(_curves_document(curves, record), allow_nan=False),
                                                 encoding="utf-8")
    if context.has_output(PARENT_OUTPUT):
        context.output(PARENT_OUTPUT).write_text(json.dumps(_plain(record), allow_nan=False), encoding="utf-8")
    if curves is not None and depth == 0.0:
        # The curves generate the recipe of the same arguments; a skip depth is the generators' alone.
        return curves.recipe
    with refusals(f"the parametric {scope} generation"):
        if scope == "annual":
            return generate_sst_fixed_quota(design, resolved.catalog, kernels, grid=grid, events_per_stratum=count,
                                            master_seed=seed, weight_scope="fixed-quota-annual",
                                            minimum_basin_depth=depth, below_threshold=rule,
                                            storm_rate=resolved.storm_rate)
        return generate_sst_poisson_years(design, resolved.catalog, kernels, grid=grid, years=count, master_seed=seed,
                                          below_threshold=rule, storm_rate=resolved.storm_rate,
                                          minimum_basin_depth=depth)
