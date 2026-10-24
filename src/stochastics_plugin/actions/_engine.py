"""Engine calls shared by the actions: load a catalog blob, bind it to the watershed and domain polygons.

Everything here is a Stochastics call; the module only routes the fetched files into them and turns their
failures into the plugin's exit classes (an unreadable file is an input error, a binding the engine refuses is a
configuration error).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["Binding", "bind_geometry", "design_sub_basins", "load_catalog", "normal_grid_margin", "storm_dates",
           "storm_reach", "watershed_anchor"]


def load_catalog(path: Path) -> tuple[Any, Any, Any]:
    """Load a catalog blob with its content fingerprint checked (``stochastics.catalog.blob.load_blob``).

    Parameters
    ----------
    path : pathlib.Path
        The local copy of the catalog blob.

    Returns
    -------
    tuple
        ``(catalog, header storms, data-validity grid)``.
    """
    from stochastics.catalog.blob import load_blob

    with reading_input("catalog"):
        return load_blob(path)


def storm_dates(catalog: Any) -> list[str]:
    """Return the ``YYYY-MM-DDTHH:MM:SS`` storm dates by catalog index (the event-manifest view needs them).

    Parameters
    ----------
    catalog : stochastics.catalog.catalog.StormCatalog
        The catalog.

    Returns
    -------
    list of str
        One date per storm, in catalog order.
    """
    return [storm.storm_date.strftime("%Y-%m-%dT%H:%M:%S") for storm in catalog.storms]


@dataclass(frozen=True)
class Binding:
    """A catalog bound to its watershed and placement region.

    Parameters
    ----------
    catalog : stochastics.catalog.StormCatalog
        The catalog.
    watershed : stochastics.geometry.CellWeightMask
        The watershed mask on the catalog grid.
    domain : stochastics.geometry.CellWeightMask
        The transposition-domain mask (restricted to observed cells when asked).
    region : stochastics.geometry.ValidPlacementRegion
        The valid placements.
    """

    catalog: Any
    watershed: Any
    domain: Any
    region: Any

    def summary(self) -> dict[str, Any]:
        """Return the binding's identity for the run log and summaries.

        Returns
        -------
        dict
            The catalog's content fingerprint, storm count and grid CRS, the watershed and domain cell counts and
            the number of valid placements.
        """
        return {"catalog_content_fingerprint": self.catalog.content_fingerprint,
                "storm_count": len(self.catalog.storms), "grid_crs": self.catalog.grid.crs,
                "watershed_cells": int(len(self.watershed.cell_indices)),
                "domain_cells": int(len(self.domain.cell_indices)),
                "valid_placements": int(len(self.region.placement_indices))}


def _polygon(path: Path, name: str, source_crs: str, target_crs: str) -> Any:
    from stochastics.catalog.readers import read_geojson_polygon

    with reading_input(name):
        polygon = read_geojson_polygon(path, source_crs=source_crs, target_crs=target_crs)
    valid, messages = polygon.validate()
    if not valid:
        raise ConfigurationError(f"The {name} polygon is invalid: {'; '.join(messages)}", data_source=name)
    return polygon


def watershed_anchor(context: ActionContext, catalog: Any) -> tuple[int, int]:
    """Return the anchor cell of the ``watershed`` input on the catalog grid.

    The polygon is read and rasterized as ``bind_geometry`` does, and the anchor is
    ``stochastics.geometry.watershed_anchor`` of that mask: the anchor of the valid-placement region the recipe's
    placements index.

    Parameters
    ----------
    context : ActionContext
        The action, whose ``watershed`` input and ``polygon_coordinate_reference_system`` are read.
    catalog : stochastics.catalog.StormCatalog
        The catalog whose grid the placements index.

    Returns
    -------
    tuple of int
        ``(anchor_row, anchor_column)``.

    Raises
    ------
    InputError
        When the action declares no ``watershed`` input (exit 3).
    ConfigurationError
        When the polygon is invalid or covers no cell of the catalog grid (exit 2).
    """
    from stochastics.geometry import watershed_anchor as anchor_of
    from stochastics.geometry.spatial import rasterize

    path = context.optional_input("watershed")
    if path is None:
        raise InputError("The storm centres are measured from the watershed's anchor cell: declare the watershed "
                         "input the recipe was sampled with.", data_source="watershed")
    polygon = _polygon(path, "watershed", context.attributes["polygon_coordinate_reference_system"],
                       catalog.grid.crs)
    with refusals("the watershed anchor"):
        mask = rasterize(polygon, catalog.grid)
        if len(mask.cell_indices) == 0:
            raise ConfigurationError("The watershed polygon covers no cell of the catalog grid.",
                                     data_source="watershed")
        return anchor_of(mask)


def storm_reach(region: Any) -> int:
    """Return the farthest any valid placement moves a storm, in whole cells.

    The reach is ``stochastics.normalization.storm_reach``: the largest ``|rows|`` or ``|columns|`` of
    ``storm_displacement`` over the region's placements (0 for the identity alone).

    Parameters
    ----------
    region : stochastics.geometry.placements.ValidPlacementRegion
        The binding's placement region.

    Returns
    -------
    int
        The reach in cells.
    """
    from stochastics.normalization import storm_reach as reach_of

    with refusals("the storm displacements"):
        return reach_of(region)


def normal_grid_margin(attributes: dict[str, Any], region: Any) -> int:
    """Return the ``margin_cells`` of ``read_normal_grid``.

    ``normal_grid_margin_cells`` when given, else the storms' reach (``storm_reach``). A normal grid widened by the
    reach holds the normal depth of every cell a valid placement moves a storm's footprint to, so the engine's
    default ``refuse`` (cells moved off the normal grid) refuses nothing on a catalog whose grid only covers its
    storms. ``prepare`` and ``export-event`` derive it from the same binding, so the normal grid's fingerprint they
    record and check agree.

    Parameters
    ----------
    attributes : dict
        The validated attributes.
    region : stochastics.geometry.placements.ValidPlacementRegion
        The binding's placement region.

    Returns
    -------
    int
        The margin in cells.
    """
    given = attributes.get("normal_grid_margin_cells")
    return int(given) if given is not None else storm_reach(region)


def bind_geometry(context: ActionContext, loaded: tuple[Any, Any] | None = None) -> Binding:
    """Load the catalog and bind it to the watershed and transposition-domain polygons of an action's inputs.

    The polygons are read from GeoJSON in ``polygon_coordinate_reference_system`` and reprojected to the catalog
    grid's CRS (``read_geojson_polygon``), rasterized to exact cell fractions (``rasterize``), the domain is
    restricted to observed cells when ``restrict_domain_to_observed_cells`` (``CellWeightMask.restrict`` with the
    blob's validity grid), and the valid placements are computed (``valid_placements``). ``loaded`` gives the
    ``(catalog, data-validity grid)`` to bind instead of the ``catalog`` input (the normalized catalog of
    ``prepare``).

    Parameters
    ----------
    context : ActionContext
        The action's context: the ``catalog``, ``watershed`` and ``transposition_domain`` inputs and the polygon
        attributes.
    loaded : tuple, optional
        ``(catalog, data-validity grid)`` to bind instead of the ``catalog`` input.

    Returns
    -------
    Binding
        The catalog, the watershed and domain masks and the placement region.
    """
    from stochastics.geometry.spatial import rasterize, valid_placements

    if loaded is None:
        catalog, _, data_valid = load_catalog(context.input("catalog"))
    else:
        catalog, data_valid = loaded
    source_crs = context.attributes["polygon_coordinate_reference_system"]
    target_crs = catalog.grid.crs
    watershed_polygon = _polygon(context.input("watershed"), "watershed", source_crs, target_crs)
    domain_polygon = _polygon(context.input("transposition_domain"), "transposition_domain", source_crs, target_crs)
    with refusals("the watershed and domain binding"):
        watershed = rasterize(watershed_polygon, catalog.grid)
        domain = rasterize(domain_polygon, catalog.grid)
        if context.attributes["restrict_domain_to_observed_cells"]:
            domain = domain.restrict(data_valid)
        region = valid_placements(watershed, domain, coverage_tolerance=context.attributes["coverage_tolerance"])
    if len(watershed.cell_indices) == 0:
        raise ConfigurationError("The watershed polygon covers no cell of the catalog grid.", data_source="watershed")
    if len(region.placement_indices) == 0:
        raise ConfigurationError("The watershed has no valid placement inside the transposition domain.",
                                 data_source="transposition_domain")
    return Binding(catalog, watershed, domain, region)


def design_sub_basins(binding: Binding, design: Any | None) -> list[Any] | None:
    """Return the sub-basin masks the kernels of a design bind: the watershed alone for the parametric design.

    ``ParametricTranspositionDesign`` scales each transposed storm into sub-basin hyetographs
    (``stochastics.transposition.scaling.SstStormScaler``), which needs kernels prepared with a complete sub-basin
    partition of the watershed. The plugin has no sub-basin input, so the watershed is the partition's one
    sub-basin and the hyetograph is the basin average. Every other design binds no sub-basin, so its kernels,
    prepared caches and recipes are those of a binding without one. ``prepare`` and ``sample-events`` apply the
    same rule to the same ``transposition_design``, so a prepared cache restores under the binding it was made
    with.

    Parameters
    ----------
    binding : Binding
        The catalog bound to its watershed and placement region.
    design : stochastics.transposition.designs.TranspositionSamplingDesign or None
        The design the kernels serve, or None.

    Returns
    -------
    list or None
        ``[binding.watershed]`` for a ``ParametricTranspositionDesign``, else None.
    """
    from stochastics.transposition.designs import ParametricTranspositionDesign

    return [binding.watershed] if isinstance(design, ParametricTranspositionDesign) else None
