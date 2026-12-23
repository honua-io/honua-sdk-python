"""Put coordinates in x, y order, whichever axis their CRS puts first.

OGC API Features returns coordinates in the axis order that the CRS defines.
GeoPandas and GeoArrow read every coordinate as x, y, whatever the label says.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from typing import Any, TypeAlias

from ._result_crs import _is_crs84, _normalize_geojson_crs_identifier
from .geometry import _require_pyproj

GeoJsonGeometry: TypeAlias = Mapping[str, Any]

_NORTH_FIRST_WITHOUT_LOOKUP = {"EPSG:3857": False, "EPSG:4326": True}


def x_first(geometry: GeoJsonGeometry, coordinate_crs: str | None) -> GeoJsonGeometry:
    """Return the GeoJSON *geometry*, stated in *coordinate_crs*, with its coordinates in x, y order."""
    return _swap_axes(geometry) if coordinate_crs and _puts_north_first(coordinate_crs) else geometry


def _swap_axes(geometry: GeoJsonGeometry) -> GeoJsonGeometry:
    swapped = dict(geometry)
    if "geometries" in geometry:
        swapped["geometries"] = [_swap_axes(member) for member in geometry["geometries"]]
    else:
        swapped["coordinates"] = _swap_positions(geometry["coordinates"])
    if bounds := geometry.get("bbox"):
        corner_size = len(bounds) // 2
        swapped["bbox"] = [*_swap_positions(bounds[:corner_size]), *_swap_positions(bounds[corner_size:])]
    return swapped


def _swap_positions(coordinates: Any) -> Any:
    if not coordinates:
        return coordinates
    if isinstance(coordinates[0], (list, tuple)):
        return [_swap_positions(part) for part in coordinates]
    north, east, *height = coordinates
    return [east, north, *height]


@lru_cache
def _puts_north_first(identifier: str) -> bool:
    crs = _normalize_geojson_crs_identifier(identifier)
    if _is_crs84(identifier):
        return False
    if crs in _NORTH_FIRST_WITHOUT_LOOKUP:
        return _NORTH_FIRST_WITHOUT_LOOKUP[crs]
    pyproj = _require_pyproj()
    try:
        axes = pyproj.CRS.from_user_input(crs).axis_info
    except pyproj.exceptions.CRSError:
        return False
    if len(axes) < 2:  # noqa: PLR2004 -- a horizontal CRS has two axes
        return False
    first, second = axes[:2]
    # Both axes of a polar CRS point the same way, so there only the name tells northing from easting.
    names_northing: bool = first.direction == second.direction and first.abbrev == "N"
    return names_northing or (first.direction, second.direction) == ("north", "east")
