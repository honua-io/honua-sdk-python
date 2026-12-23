"""Build geometries whose coordinates are x, y, whichever axis their CRS puts first.

OGC API Features returns coordinates in the axis order that the CRS defines.
GeoPandas and GeoArrow read every coordinate as x, y, whatever the label says.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, TypeAlias

from ._result_crs import _is_crs84, _normalize_geojson_crs_identifier
from .geometry import _require_pyproj

GeometryReader: TypeAlias = Callable[[Mapping[str, Any]], Any]


def shape_reader(coordinate_crs: str | None) -> GeometryReader:
    """Return a function that turns GeoJSON geometries stated in *coordinate_crs* into x, y shapes."""
    from shapely.geometry import shape
    from shapely.ops import transform

    def read_north_first(geometry: Mapping[str, Any]) -> Any:
        return transform(lambda north, east, *height: (east, north, *height), shape(geometry))

    read_x_first: GeometryReader = shape
    return read_north_first if coordinate_crs is not None and _puts_north_first(coordinate_crs) else read_x_first


def _puts_north_first(identifier: str) -> bool:
    if _is_crs84(identifier):
        return False
    pyproj = _require_pyproj()
    try:
        axes = pyproj.CRS.from_user_input(_normalize_geojson_crs_identifier(identifier)).axis_info
    except pyproj.exceptions.CRSError:
        return False
    if len(axes) < 2:  # noqa: PLR2004 -- a horizontal CRS has two axes
        return False
    first, second = axes[:2]
    # Both axes of a polar CRS point the same way, so there only the name tells northing from easting.
    names_northing: bool = first.direction == second.direction and first.abbrev == "N"
    return names_northing or (first.direction, second.direction) == ("north", "east")
