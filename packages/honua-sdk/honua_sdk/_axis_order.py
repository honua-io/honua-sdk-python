"""Put coordinates in x, y order, whichever axis their CRS puts first.

OGC API Features returns coordinates in the axis order that the CRS defines.
GeoPandas and GeoArrow read every coordinate as x, y, whatever the label says.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, TypeAlias

from ._result_crs import _is_crs84, _normalize_geojson_crs_identifier
from .geometry import _require_pyproj

GeoJsonGeometry: TypeAlias = Mapping[str, Any]


def x_first_converter(coordinate_crs: str | None) -> Callable[[GeoJsonGeometry], GeoJsonGeometry]:
    """Return a function that puts GeoJSON geometries stated in *coordinate_crs* in x, y order."""
    return _swap_axes if coordinate_crs and _puts_north_first(coordinate_crs) else _keep_axes


def _keep_axes(geometry: GeoJsonGeometry) -> GeoJsonGeometry:
    return geometry


def _swap_axes(geometry: GeoJsonGeometry) -> GeoJsonGeometry:
    if "geometries" in geometry:
        return {**geometry, "geometries": [_swap_axes(member) for member in geometry["geometries"]]}
    return {**geometry, "coordinates": _swap_positions(geometry["coordinates"])}


def _swap_positions(coordinates: Any) -> Any:
    if not coordinates:
        return coordinates
    if isinstance(coordinates[0], (list, tuple)):
        return [_swap_positions(part) for part in coordinates]
    north, east, *height = coordinates
    return [east, north, *height]


def _puts_north_first(identifier: str) -> bool:
    crs = _normalize_geojson_crs_identifier(identifier)
    if _is_crs84(identifier) or crs == "EPSG:3857":
        return False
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
