"""STAC metadata of a catalog (``build-catalog``) and of an event's exported files (``export-event``).

Both documents are written by ``stochastics.exports.stac``; this module gathers the values it formats.

``build-catalog`` writes stormhub's tree (``write_storm_catalog``): the catalog, the three hydrologic domains, the
storm collection ``<D>hr-events`` with one item per catalog storm, the two GeoJSON summaries and
``ranked-storms.csv``. Per storm, the item's values come from the run's own tables: the rank is the blob's source
rank, the window start the storm date, ``aorc:statistics`` and the moved watershed centroid the storm's row of
``storm-stats.csv`` (written by ``stochastics archive stats``, rounded as stormhub rounds them). The collection
also lists the catalog blob with its SHA-256 (``file:checksum``), which ties the tree to the blob.

The domains: the watershed and the transposition region are the GeoJSON polygons (longitude and latitude, as
``build-domain`` read them) given as inputs, copied as written; the valid transposition region is stormhub's,
computed by the engine (``stochastics.archive.mirror.stats.valid_transposition_region``) from the scan geometry and
the coordinates of the first window's store in the run's chunk cache.

Not written: ``aorc:transform`` and ``aorc:max_precip_location`` (the statistics table does not carry the placement
shift, and the location of the largest accumulation is not computed by Stochastics), and thumbnails
(``stochastics.exports.thumbnails`` needs the storms' native-grid accumulations and the ``plots`` extra); items
list no ``thumbnail`` asset.

``export-event`` (format ``stac-item``) writes one standalone item per event: the catalog item of the event's storm,
read from the ``catalog_stac`` input, rebuilt with ``storm_item_document`` with every file the run wrote as an
export asset carrying its ``file:checksum`` and ``file:size`` (``ExportFile``).
"""

from __future__ import annotations

import contextlib
import csv
import io
import json
import logging
import posixpath
import shutil
from collections.abc import Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stochastics_plugin.errors import ConfigurationError, InputError, PluginError
from stochastics_plugin.runtime import ActionContext, reading_input, refusals

__all__ = ["CATALOG_BLOB_ASSET", "STAC_FORMAT", "catalog_stac_item", "read_domain_polygon",
           "valid_transposition_region", "write_catalog_stac", "write_event_item"]

log = logging.getLogger("stochastics_plugin.stac")

CATALOG_BLOB_ASSET = "catalog_blob"
"""The collection asset that lists the catalog blob with its checksum."""

STAC_FORMAT = "stac-item"
"""The export-event format of the event's STAC item."""

_STATS_HEADER = ["storm_date", "min", "mean", "max", "x", "y"]
_RANKED_STORMS = "ranked-storms.csv"
_STAC_TIME = "%Y-%m-%dT%H:%M:%SZ"
_EXTRA_MEDIA_TYPES = {".parquet": "application/vnd.apache.parquet", ".tif": "image/tiff; application=geotiff",
                      ".tiff": "image/tiff; application=geotiff"}


def _created_time(text: str | None) -> datetime:
    """The domain items' ``datetime``: ``stac_created_time`` in UTC, never the clock (byte-stable trees)."""
    if text is None:
        raise ConfigurationError("The catalog stac output needs stac_created_time (the domain items' date; the "
                                 "tree is byte-stable only with a given time).")
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        raise ConfigurationError(f"stac_created_time {text!r} is not an ISO 8601 date and time.") from None
    return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo is not None else value


def read_domain_polygon(path: Path, name: str) -> dict[str, Any]:
    """Return the one Polygon of a GeoJSON file (a FeatureCollection of one feature, a Feature or a geometry).

    Parameters
    ----------
    path : pathlib.Path
        The GeoJSON file, in longitude and latitude.
    name : str
        The data source the file came from, named in an input error.

    Returns
    -------
    dict
        The GeoJSON Polygon geometry.

    Raises
    ------
    InputError
        If the file is not GeoJSON or holds anything but one Polygon.
    """
    with reading_input(name):
        document = json.loads(path.read_bytes().decode("utf-8"))
        if document.get("type") == "FeatureCollection":
            features = document.get("features") or []
            if len(features) != 1:
                raise ValueError(f"the FeatureCollection holds {len(features)} features; the STAC domain needs one.")
            document = features[0]
        if document.get("type") == "Feature":
            document = document.get("geometry") or {}
        if document.get("type") != "Polygon":
            raise ValueError(f"the geometry is a {document.get('type')!r}; the STAC domain needs a Polygon.")
    return document


def valid_transposition_region(geometry: Any, coordinates: Any) -> dict[str, Any]:
    """Return stormhub's valid transposition region of a scan geometry, a GeoJSON Polygon in longitude and latitude.

    The engine's ``stochastics.archive.mirror.stats.valid_transposition_region`` (the polygon ``statistics_grid``
    clips the statistics to), on the coordinates of a store the run cached; its refusal (no valid stride-4
    placement, footprints that form more than one polygon, coordinates that do not reproduce the domain grid) is an
    input error.

    Parameters
    ----------
    geometry : stochastics.archive.scan_geometry.ScanGeometry
        The scan geometry (``read_geometry``).
    coordinates : object
        The store coordinates of one cached store (``read_store_coordinates``).

    Returns
    -------
    dict
        The GeoJSON Polygon.

    Raises
    ------
    InputError
        When the engine refuses the region.
    """
    from stochastics.archive.mirror.stats import valid_transposition_region as engine_region

    try:
        return engine_region(geometry, coordinates)
    except ValueError as error:
        raise InputError(f"The scan geometry has no valid transposition region: {error}", data_source="domain") \
            from error


def _statistics_rows(path: Path) -> dict[str, list[str]]:
    """Read ``storm-stats.csv`` (``storm_date,min,mean,max,x,y``) by storm date text."""
    with reading_input("catalog"):
        rows = list(csv.reader(io.StringIO(path.read_bytes().decode("utf-8"))))
        if not rows or rows[0] != _STATS_HEADER:
            raise ValueError(f"{path.name} does not start with the header {','.join(_STATS_HEADER)}.")
        table = {}
        for row in rows[1:]:
            if not row:
                continue
            if len(row) != len(_STATS_HEADER):
                raise ValueError(f"{path.name} holds a row of {len(row)} values.")
            table[row[0]] = row[1:]
    return table


def _storm_items(stac: Any, catalog: Any, header: list[Any], statistics_path: Path) -> list[Any]:
    """The ``StormItem`` of every catalog storm from the blob (rank, start) and the statistics table."""
    table = _statistics_rows(statistics_path)
    items = []
    for index, (storm, entry) in enumerate(zip(catalog.storms, header, strict=True)):
        if entry.source_rank is None:
            raise ConfigurationError(f"The catalog records no source rank for storm {index}; STAC items are "
                                     "identified by rank.", data_source="catalog")
        key = storm.storm_date.strftime("%Y-%m-%dT%H")
        if key not in table:
            raise InputError(f"storm-stats.csv holds no row for catalog storm {index} ({key}).", data_source="catalog")
        minimum, mean, maximum, x, y = table[key]
        with refusals("the STAC storm item"):
            items.append(stac.StormItem(rank=int(entry.source_rank), start=storm.storm_date,
                                        statistics=(float(minimum), float(mean), float(maximum)),
                                        centroid=(float(x), float(y)), thumbnail=False))
    return items


def write_catalog_stac(context: ActionContext, blob: Path, reports: Path, geometry_path: Path,
                       cache_root: Path) -> dict[str, Any]:
    """Write the catalog's STAC tree into the ``catalog/stac`` output.

    Parameters
    ----------
    context : ActionContext
        The ``build-catalog`` context: the ``watershed`` and ``transposition_domain`` inputs, the STAC attributes
        and the ``catalog/stac`` output.
    blob : pathlib.Path
        The catalog blob the run wrote.
    reports : pathlib.Path
        The run's reports directory (``storm-stats.csv``, ``ranked-storms.csv``).
    geometry_path : pathlib.Path
        The scan geometry directory.
    cache_root : pathlib.Path
        The run's chunk cache, whose first window's store gives the coordinates.

    Returns
    -------
    dict
        The collection id, the item count, the blob's href and whether the domain files are the ones the
        geometry records.
    """
    from stochastics.archive.cache import ChunkCache
    from stochastics.archive.scan_geometry import read_geometry
    from stochastics.archive.stamps import read_store_coordinates
    from stochastics.catalog.blob import load_blob
    from stochastics.exports import stac

    a = context.attributes
    created = _created_time(a.get("stac_created_time"))
    for name in ("watershed", "transposition_domain"):
        if context.optional_input(name) is None:
            raise InputError(f"The catalog stac output needs the {name} GeoJSON input (longitude and latitude).",
                             data_source=name)
    with reading_input("domain"):
        geometry = read_geometry(geometry_path)
    year = int(a["first_window_start"][:4])
    with reading_input("aorc_cache"):
        coordinates = read_store_coordinates(ChunkCache(cache_root), year)
    from stochastics_plugin.checkpoint import sha256_file

    recorded = {"watershed": geometry.watershed.sha256, "transposition_domain": geometry.domain.sha256}
    matches = {name: sha256_file(context.input(name)) == digest for name, digest in recorded.items()}
    for name, same in matches.items():
        if not same:
            log.warning("the %s input is not the file the scan geometry records (SHA-256 differs); its polygon is "
                        "written as given", name)
    with reading_input("catalog"):
        catalog, header, _ = load_blob(blob)
    watershed_id, region_id = a["stac_watershed_id"], a["stac_transposition_region_id"]
    with refusals("the STAC domains"):
        domains = (
            stac.HydroDomain(watershed_id, "watershed", read_domain_polygon(context.input("watershed"), "watershed"),
                             "Watershed", f"Watershed {watershed_id}"),
            stac.HydroDomain(region_id, "transposition_region",
                             read_domain_polygon(context.input("transposition_domain"), "transposition_domain"),
                             "Transposition Region", f"Transposition region {region_id}"),
            stac.HydroDomain(f"{region_id}_valid", "valid_transposition_region",
                             valid_transposition_region(geometry, coordinates),
                             "Valid Transposition Region", f"Valid transposition region for {watershed_id} watershed"))
    storms = _storm_items(stac, catalog, header, reports / "storm-stats.csv")
    root = context.output("catalog", "stac")
    duration = int(a["storm_duration_hours"])
    collection = stac.storm_collection_id(duration)
    keys = context.output_keys["catalog"]
    blob_href = posixpath.relpath(keys["default"], posixpath.join(keys["stac"], collection))
    ranked = reports / _RANKED_STORMS
    with refusals("the STAC tree"):
        blob_asset = stac.ExportFile(key=CATALOG_BLOB_ASSET, path=context.output("catalog"), href=blob_href,
                                     media_type="application/octet-stream", title=Path(keys["default"]).name,
                                     description="The storm catalog blob (pyhydrologics.forcing.catalog-blob) the "
                                                 "items describe.")
        stac.write_storm_catalog(root, catalog_id=a["catalog_name"], description=a["stac_catalog_description"],
                                 watershed=domains[0], transposition_region=domains[1],
                                 valid_transposition_region=domains[2], duration_hours=duration, storms=storms,
                                 created=created, ranked_storms=ranked.is_file(), collection_exports=(blob_asset,))
    if ranked.is_file():
        shutil.copyfile(ranked, root / collection / _RANKED_STORMS)
    return {"collection": collection, "items": len(storms), "catalog_blob_href": blob_href,
            "domain_files_recorded_by_geometry": matches}


# -- export-event: one item per event ---------------------------------------------------------------------------


def _json(path: Path) -> dict[str, Any]:
    with reading_input("catalog_stac"):
        return json.loads(path.read_bytes().decode("utf-8"))


@contextlib.contextmanager
def _catalog_stac_fields(what: str) -> Iterator[None]:
    """Turn a member missing from a catalog_stac document, or of the wrong type, into an input error (exit 3)."""
    try:
        yield
    except PluginError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError, IndexError) as error:
        raise InputError(f"The catalog_stac {what} is malformed: {type(error).__name__}: {error}",
                         data_source="catalog_stac") from error


def catalog_stac_item(root: Path, duration_hours: int, rank: int, storm_date: datetime,
                      catalog_checksums: dict[str, Path]) -> tuple[dict[str, Any], str]:
    """Return the catalog tree's item of a storm and its collection id, checked against the catalog.

    Parameters
    ----------
    root : pathlib.Path
        The local copy of the ``catalog_stac`` tree.
    duration_hours : int
        The catalog's storm duration, which names the collection (``<D>hr-events``).
    rank : int
        The storm's rank, which names its item.
    storm_date : datetime.datetime
        The storm's start, checked against the item's.
    catalog_checksums : dict
        Data source name to the blob whose ``file:checksum`` the collection's ``catalog_blob`` asset must equal
        (the ``catalog`` input, or the ``source_catalog`` of a normalized catalog).

    Returns
    -------
    tuple
        ``(item, collection id)``: the parsed item document and its collection's id.

    Raises
    ------
    InputError
        If the tree lacks the collection or item, or its blob checksum or storm date differs.
    """
    from stochastics.exports import stac

    collection_id = stac.storm_collection_id(duration_hours)
    collection_path = root / collection_id / "collection.json"
    if not collection_path.is_file():
        raise InputError(f"catalog_stac holds no {collection_id}/collection.json (a {duration_hours}-hour catalog).",
                         data_source="catalog_stac")
    collection = _json(collection_path)
    with _catalog_stac_fields("collection"):
        asset = collection.get("assets", {}).get(CATALOG_BLOB_ASSET)
        recorded = None if asset is None else asset.get("file:checksum")
    if asset is None:
        raise InputError("The catalog_stac collection lists no catalog_blob asset.", data_source="catalog_stac")
    for name, path in catalog_checksums.items():
        checksum = stac.file_checksum(path)
        if recorded != checksum:
            raise InputError(f"catalog_stac describes the blob {recorded}, not the {name} input "
                             f"({checksum}).", data_source="catalog_stac")
    item_path = root / collection_id / str(rank) / f"{rank}.json"
    if not item_path.is_file():
        raise InputError(f"catalog_stac holds no item for rank {rank}.", data_source="catalog_stac")
    item = _json(item_path)
    with _catalog_stac_fields(f"item of rank {rank}"):
        start = item.get("properties", {}).get("start_datetime")
    if start != storm_date.strftime(_STAC_TIME):
        raise InputError(f"The catalog_stac item of rank {rank} starts at {start}, not at the catalog storm's "
                         f"{storm_date.strftime(_STAC_TIME)}.", data_source="catalog_stac")
    return item, collection_id


def _storm_item(stac: Any, item: dict[str, Any], exports: tuple[Any, ...]) -> Any:
    """Rebuild a catalog item's ``StormItem`` (its values as written) with the event's exports."""
    properties = item["properties"]
    statistics = properties["aorc:statistics"]
    transform = properties.get("aorc:transform")
    location = properties.get("aorc:max_precip_location")
    return stac.StormItem(rank=int(item["id"]), start=datetime.strptime(properties["start_datetime"], _STAC_TIME),
                          statistics=(statistics["min"], statistics["mean"], statistics["max"]),
                          centroid=tuple(item["geometry"]["coordinates"]),
                          transposition_shift=None if transform is None else (transform["c"], transform["f"]),
                          max_precipitation_location=None if location is None else (location["longitude"],
                                                                                    location["latitude"]),
                          thumbnail=False, exports=exports)


def _aorc_base_url(item: dict[str, Any]) -> str | None:
    """The bucket the catalog item's ``AORC`` asset names (``<base>/<year>.zarr``), or None without the asset."""
    asset = item.get("assets", {}).get("AORC")
    return None if asset is None else posixpath.dirname(asset["href"])


def _export(stac: Any, directory: Path, relative: str) -> Any:
    """The export asset of one written file, keyed by its path in the output directory (``dss-precipitation/<name>``,
    unique across formats), linked relative to the ``stac-item`` directory."""
    path = directory / relative
    href = f"../{relative}"
    suffix = path.suffix.lower()
    if suffix in stac.EXPORT_MEDIA_TYPES:
        return stac.ExportFile.from_path(path, href, key=relative)
    return stac.ExportFile(key=relative, path=path, href=href,
                           media_type=_EXTRA_MEDIA_TYPES.get(suffix, "application/octet-stream"))


def write_event_item(directory: Path, item: dict[str, Any], written: list[str], file_name: str) -> str:
    """Write the event's standalone item: the catalog item of its storm with every written file as an asset.

    Parameters
    ----------
    directory : pathlib.Path
        The event's output directory.
    item : dict
        The catalog item of the event's storm (``catalog_stac_item``).
    written : list of str
        The files the run wrote, relative to ``directory``.
    file_name : str
        The item's file name below ``stac-item/``.

    Returns
    -------
    str
        The item's path relative to ``directory``.
    """
    from stochastics.exports import stac

    with refusals("the event's STAC item"):
        exports = tuple(_export(stac, directory, relative) for relative in written)
    with _catalog_stac_fields(f"item {item.get('id') if isinstance(item, dict) else None!r}"):
        storm_item = _storm_item(stac, item, exports)
        duration, bounds, base_url = _duration(item), item.get("bbox"), _aorc_base_url(item)
    with refusals("the event's STAC item"):
        document = stac.storm_item_document(storm_item, duration_hours=duration, bounds=bounds,
                                            aorc_base_url=base_url)
    target = directory / STAC_FORMAT
    target.mkdir(parents=True, exist_ok=True)
    stac.write_storm_item(target / file_name, document)
    return f"{STAC_FORMAT}/{file_name}"


def _duration(item: dict[str, Any]) -> int:
    """The window length of a catalog item in hours (its end minus its start, a unit conversion)."""
    properties = item["properties"]
    start = datetime.strptime(properties["start_datetime"], _STAC_TIME)
    end = datetime.strptime(properties["end_datetime"], _STAC_TIME)
    return int((end - start).total_seconds() // 3600)
