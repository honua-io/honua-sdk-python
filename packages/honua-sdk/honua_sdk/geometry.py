"""Optional Shapely and PyProj geometry helpers for CRS, conversions, and planar spatial operations.

Shapely and PyProj remain optional dependencies. Install them with::

    pip install honua-sdk[geometry]
"""

from __future__ import annotations

import importlib
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from honua_sdk.models._geometry import geometry_to_geo_interface

__all__ = [
    "BufferOptions",
    "CapStyle",
    "JoinStyle",
    "SimplifyMode",
    "area",
    "bbox_of",
    "buffer",
    "centroid",
    "contains",
    "difference",
    "distance",
    "from_geojson",
    "from_geoservices",
    "intersection",
    "intersects",
    "is_valid",
    "length",
    "make_valid",
    "simplify",
    "symmetric_difference",
    "to_crs",
    "to_geojson",
    "to_geoservices",
    "transform_bbox",
    "union",
    "within",
]

CapStyle = Literal["round", "flat", "square"]
JoinStyle = Literal["round", "mitre", "bevel"]
SimplifyMode = Literal["preserve", "fast"]

_BBOX_LEN = 4
_MIN_2D_COLS = 2
_MIN_3D_COLS = 3
_SHAPELY_EXTRA_HINT = (
    "shapely is required for geometry helpers. "
    "Install it with:  pip install honua-sdk[geometry]"
)
_PYPROJ_EXTRA_HINT = (
    "pyproj is required for CRS transformations. "
    "Install it with:  pip install honua-sdk[geometry]"
)
_CAP_STYLES = frozenset({"round", "flat", "square"})
_JOIN_STYLES = frozenset({"round", "mitre", "bevel"})
_SIMPLIFY_MODES = frozenset({"preserve", "fast"})


@dataclass(frozen=True)
class BufferOptions:
    """Configuration options for :func:`buffer`."""

    quad_segs: int = 16
    cap_style: CapStyle = "round"
    join_style: JoinStyle = "round"
    mitre_limit: float = 5.0
    single_sided: bool = False

    def __post_init__(self) -> None:
        _finite_float(self.mitre_limit, "mitre_limit")
        if isinstance(self.quad_segs, bool) or not isinstance(self.quad_segs, int) or self.quad_segs <= 0:
            raise ValueError("quad_segs must be a positive integer.")
        if self.cap_style not in _CAP_STYLES:
            raise ValueError(f"Unsupported cap_style {self.cap_style!r}.")
        if self.join_style not in _JOIN_STYLES:
            raise ValueError(f"Unsupported join_style {self.join_style!r}.")


def _require_shapely() -> tuple[Any, Any, Any]:
    try:
        shapely = importlib.import_module("shapely")
        shapely_geometry = importlib.import_module("shapely.geometry")
        numpy = importlib.import_module("numpy")
    except ImportError as exc:
        raise ImportError(_SHAPELY_EXTRA_HINT) from exc
    return shapely, shapely_geometry, numpy


def _require_pyproj() -> Any:
    try:
        return importlib.import_module("pyproj")
    except ImportError as exc:
        raise ImportError(_PYPROJ_EXTRA_HINT) from exc


def _parse_crs(pyproj: Any, crs: Any) -> Any:
    if crs is None or isinstance(crs, bool):
        raise ValueError("CRS must be an EPSG code, CRS string, or pyproj.CRS instance.")
    if isinstance(crs, str) and not crs.strip():
        raise ValueError("CRS string must not be empty.")
    return pyproj.CRS.from_user_input(crs)


def _finite_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a finite number.")
    parsed = float(value)
    if not math.isfinite(parsed):
        raise ValueError(f"{name} must be a finite number.")
    return parsed


def _validate_bbox(bbox: Sequence[float]) -> tuple[float, float, float, float]:
    if isinstance(bbox, (str, bytes)) or len(bbox) != _BBOX_LEN:
        raise ValueError("bbox must be a 4-element sequence (minx, miny, maxx, maxy).")
    minx = _finite_float(bbox[0], "minx")
    miny = _finite_float(bbox[1], "miny")
    maxx = _finite_float(bbox[2], "maxx")
    maxy = _finite_float(bbox[3], "maxy")
    if minx > maxx or miny > maxy:
        raise ValueError("bbox minimum bounds must not exceed maximum bounds.")
    return (minx, miny, maxx, maxy)


def _coerce_geo_mapping(mapping: Mapping[str, Any], shapely_geometry: Any) -> Any:
    geo_type = mapping.get("type")
    if geo_type == "Feature":
        inner = mapping.get("geometry")
        if not isinstance(inner, Mapping):
            raise ValueError("GeoJSON Feature has no geometry.")
        return _coerce_geo_mapping(inner, shapely_geometry)
    if geo_type == "FeatureCollection":
        features = mapping.get("features") or []
        parts = [
            _coerce_geo_mapping(feat["geometry"], shapely_geometry)
            for feat in features
            if isinstance(feat, Mapping) and isinstance(feat.get("geometry"), Mapping)
        ]
        return shapely_geometry.GeometryCollection(parts)
    geo = geometry_to_geo_interface(mapping)
    if geo is None:
        raise ValueError("Geometry mapping is empty or unrecognized.")
    return shapely_geometry.shape(geo)


def _coerce_shapely(geometry: Any, shapely_geometry: Any) -> Any:
    if geometry is None:
        raise ValueError("Geometry must not be None.")
    base_cls = getattr(shapely_geometry.base, "BaseGeometry", None)
    if isinstance(base_cls, type) and isinstance(geometry, base_cls):
        return geometry
    if isinstance(geometry, Mapping):
        return _coerce_geo_mapping(geometry, shapely_geometry)
    iface = getattr(geometry, "__geo_interface__", None)
    if isinstance(iface, Mapping):
        return _coerce_geo_mapping(iface, shapely_geometry)
    raise TypeError(f"Unsupported geometry input: {type(geometry).__name__}.")


def _tuples_to_lists(value: Any) -> Any:
    if isinstance(value, (tuple, list)):
        return [_tuples_to_lists(item) for item in value]
    return value


def _extract_geo_interface_dict(geometry: Any) -> dict[str, Any]:
    if geometry is None:
        raise ValueError("Geometry must not be None.")
    if isinstance(geometry, Mapping):
        if geometry.get("type") == "Feature":
            inner = geometry.get("geometry")
            if not isinstance(inner, Mapping):
                raise ValueError("GeoJSON Feature has no geometry.")
            return _extract_geo_interface_dict(inner)
        geo = geometry_to_geo_interface(geometry)
        if geo is None:
            raise ValueError("Geometry mapping is empty or unrecognized.")
        return _normalize_geojson_dict(geo)
    iface = getattr(geometry, "__geo_interface__", None)
    if isinstance(iface, Mapping):
        return _extract_geo_interface_dict(iface)
    raise TypeError(f"Unsupported geometry input: {type(geometry).__name__}.")


def _normalize_geojson_dict(mapping: Mapping[str, Any]) -> dict[str, Any]:
    geo_type = mapping.get("type")
    if geo_type == "GeometryCollection":
        geoms = mapping.get("geometries") or []
        return {
            "type": "GeometryCollection",
            "geometries": [_normalize_geojson_dict(g) for g in geoms if isinstance(g, Mapping)],
        }
    out: dict[str, Any] = {"type": str(geo_type)}
    if "coordinates" in mapping:
        out["coordinates"] = _tuples_to_lists(mapping["coordinates"])
    return out


def _ring_signed_area(ring: Sequence[Sequence[Any]]) -> float:
    total = 0.0
    for idx in range(len(ring) - 1):
        x1, y1 = float(ring[idx][0]), float(ring[idx][1])
        x2, y2 = float(ring[idx + 1][0]), float(ring[idx + 1][1])
        total += (x1 * y2) - (x2 * y1)
    return 0.5 * total


def _orient_ring_cw(ring: Sequence[Any]) -> list[Any]:
    pts = _tuples_to_lists(ring)
    return list(reversed(pts)) if _ring_signed_area(pts) > 0.0 else pts


def _orient_ring_ccw(ring: Sequence[Any]) -> list[Any]:
    pts = _tuples_to_lists(ring)
    return list(reversed(pts)) if _ring_signed_area(pts) < 0.0 else pts


def _orient_polygon_rings_geoservices(polygon_rings: Sequence[Any]) -> list[list[Any]]:
    oriented: list[list[Any]] = []
    for idx, ring in enumerate(polygon_rings):
        oriented.append(_orient_ring_cw(ring) if idx == 0 else _orient_ring_ccw(ring))
    return oriented


def _coords_have_z(value: Any) -> bool:
    if not isinstance(value, (list, tuple)) or not value:
        return False
    first = value[0]
    if isinstance(first, (int, float)) and not isinstance(first, bool):
        return len(value) >= _MIN_3D_COLS
    return any(_coords_have_z(item) for item in value)


def _point_to_geoservices(coords: Any) -> dict[str, Any]:
    if not isinstance(coords, Sequence) or len(coords) < _MIN_2D_COLS:
        raise ValueError("Point coordinates must contain at least x and y.")
    result: dict[str, Any] = {"x": float(coords[0]), "y": float(coords[1])}
    if len(coords) >= _MIN_3D_COLS:
        result["z"] = float(coords[2])
    return result


def _multipoint_to_geoservices(coords: Any) -> dict[str, Any]:
    points = _tuples_to_lists(coords or [])
    out: dict[str, Any] = {"points": points}
    if _coords_have_z(points):
        out["hasZ"] = True
    return out


def _linestring_to_geoservices(coords: Any) -> dict[str, Any]:
    path = _tuples_to_lists(coords or [])
    out: dict[str, Any] = {"paths": [path]}
    if _coords_have_z(path):
        out["hasZ"] = True
    return out


def _multilinestring_to_geoservices(coords: Any) -> dict[str, Any]:
    paths = _tuples_to_lists(coords or [])
    out: dict[str, Any] = {"paths": paths}
    if _coords_have_z(paths):
        out["hasZ"] = True
    return out


def _polygon_to_geoservices(coords: Any) -> dict[str, Any]:
    rings = _orient_polygon_rings_geoservices(coords or [])
    out: dict[str, Any] = {"rings": rings}
    if _coords_have_z(rings):
        out["hasZ"] = True
    return out


def _multipolygon_to_geoservices(coords: Any) -> dict[str, Any]:
    rings: list[list[Any]] = []
    for polygon in coords or []:
        rings.extend(_orient_polygon_rings_geoservices(polygon))
    out: dict[str, Any] = {"rings": rings}
    if _coords_have_z(rings):
        out["hasZ"] = True
    return out


_GEOSERVICES_BUILDERS: dict[str, Callable[[Any], dict[str, Any]]] = {
    "Point": _point_to_geoservices,
    "MultiPoint": _multipoint_to_geoservices,
    "LineString": _linestring_to_geoservices,
    "MultiLineString": _multilinestring_to_geoservices,
    "Polygon": _polygon_to_geoservices,
    "MultiPolygon": _multipolygon_to_geoservices,
}


def to_geojson(geometry: Any) -> dict[str, Any]:
    """Convert a Shapely geometry, GeoServices JSON dict, GeoJSON dict, or feature into GeoJSON."""
    return _extract_geo_interface_dict(geometry)


def from_geojson(geojson: Mapping[str, Any]) -> Any:
    """Convert a GeoJSON geometry/Feature/FeatureCollection mapping into a Shapely geometry."""
    if not isinstance(geojson, Mapping):
        raise TypeError("geojson must be a mapping.")
    _, shapely_geometry, _ = _require_shapely()
    return _coerce_geo_mapping(geojson, shapely_geometry)


def from_geoservices(geometry: Mapping[str, Any]) -> Any:
    """Convert a GeoServices JSON geometry mapping (``x``/``y``, ``points``, ``paths``, ``rings``) into Shapely."""
    if not isinstance(geometry, Mapping):
        raise TypeError("geometry must be a mapping.")
    _, shapely_geometry, _ = _require_shapely()
    return _coerce_geo_mapping(geometry, shapely_geometry)


def to_geoservices(
    geometry: Any,
    *,
    wkid: int | None = None,
    spatial_reference: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Convert a Shapely geometry, GeoJSON dict, or feature into GeoServices JSON geometry."""
    geo = _extract_geo_interface_dict(geometry)
    geo_type = geo.get("type")
    builder = _GEOSERVICES_BUILDERS.get(str(geo_type))
    if builder is None:
        raise ValueError(f"Cannot represent geometry type {geo_type!r} in GeoServices JSON.")
    out = builder(geo.get("coordinates"))
    if spatial_reference is not None:
        out["spatialReference"] = dict(spatial_reference)
    elif wkid is not None:
        if isinstance(wkid, bool) or not isinstance(wkid, int):
            raise ValueError("wkid must be an integer.")
        out["spatialReference"] = {"wkid": wkid}
    return out


def bbox_of(geometry: Any) -> tuple[float, float, float, float]:
    """Return the ``(minx, miny, maxx, maxy)`` bounding box of a geometry.

    Accepts a Shapely geometry, a GeoJSON or GeoServices JSON mapping, or any
    object exposing ``__geo_interface__`` (such as Honua feature models).
    """
    _, shapely_geometry, _ = _require_shapely()
    geom = _coerce_shapely(geometry, shapely_geometry)
    if geom.is_empty:
        raise ValueError("Cannot compute bounding box of an empty geometry.")
    minx, miny, maxx, maxy = geom.bounds
    return (float(minx), float(miny), float(maxx), float(maxy))


def transform_bbox(
    bbox: Sequence[float],
    src_crs: Any,
    dst_crs: Any,
) -> tuple[float, float, float, float]:
    """Reproject a ``(minx, miny, maxx, maxy)`` bounding box from ``src_crs`` to ``dst_crs``."""
    minx, miny, maxx, maxy = _validate_bbox(bbox)
    pyproj = _require_pyproj()
    source = _parse_crs(pyproj, src_crs)
    target = _parse_crs(pyproj, dst_crs)
    if source == target:
        return (minx, miny, maxx, maxy)
    transformer = pyproj.Transformer.from_crs(source, target, always_xy=True)
    out_minx, out_miny, out_maxx, out_maxy = transformer.transform_bounds(
        minx, miny, maxx, maxy, direction="FORWARD"
    )
    return _validate_bbox((out_minx, out_miny, out_maxx, out_maxy))


def to_crs(geometry: Any, src_crs: Any, dst_crs: Any) -> Any:
    """Reproject a geometry from ``src_crs`` to ``dst_crs`` using Shapely and PyProj."""
    shapely, shapely_geometry, numpy = _require_shapely()
    pyproj = _require_pyproj()
    geom = _coerce_shapely(geometry, shapely_geometry)
    source = _parse_crs(pyproj, src_crs)
    target = _parse_crs(pyproj, dst_crs)
    if source == target or geom.is_empty:
        return geom
    transformer = pyproj.Transformer.from_crs(source, target, always_xy=True)

    def _transform_coords(coords: Any) -> Any:
        if coords.shape[1] >= _MIN_3D_COLS:
            x, y, z = transformer.transform(
                coords[:, 0], coords[:, 1], coords[:, 2], direction="FORWARD"
            )
            return numpy.column_stack((x, y, z))
        x, y = transformer.transform(coords[:, 0], coords[:, 1], direction="FORWARD")
        return numpy.column_stack((x, y))

    return shapely.transform(geom, _transform_coords, include_z=bool(geom.has_z))


def buffer(
    geometry: Any,
    distance: float,
    options: BufferOptions | None = None,
) -> Any:
    """Compute a planar buffer around *geometry* and return a Shapely geometry."""
    dist = _finite_float(distance, "distance")
    cfg = options or BufferOptions()
    _, shapely_geometry, _ = _require_shapely()
    geom = _coerce_shapely(geometry, shapely_geometry)
    return geom.buffer(
        dist,
        quad_segs=cfg.quad_segs,
        cap_style=cfg.cap_style,
        join_style=cfg.join_style,
        mitre_limit=cfg.mitre_limit,
        single_sided=cfg.single_sided,
    )


def intersection(geom_a: Any, geom_b: Any) -> Any:
    """Return the planar geometric intersection of *geom_a* and *geom_b* as a Shapely geometry."""
    _, shapely_geometry, _ = _require_shapely()
    return _coerce_shapely(geom_a, shapely_geometry).intersection(_coerce_shapely(geom_b, shapely_geometry))


def union(geom_a: Any, geom_b: Any | None = None) -> Any:
    """Return the planar union of two geometries, or unary union of a sequence of geometries."""
    shapely, shapely_geometry, _ = _require_shapely()
    if geom_b is None:
        if isinstance(geom_a, Sequence) and not isinstance(geom_a, (str, bytes)):
            items = [_coerce_shapely(item, shapely_geometry) for item in geom_a]
            return shapely.union_all(items)
        return _coerce_shapely(geom_a, shapely_geometry)
    return _coerce_shapely(geom_a, shapely_geometry).union(_coerce_shapely(geom_b, shapely_geometry))


def difference(geom_a: Any, geom_b: Any) -> Any:
    """Return the planar geometric difference (*geom_a* minus *geom_b*) as a Shapely geometry."""
    _, shapely_geometry, _ = _require_shapely()
    return _coerce_shapely(geom_a, shapely_geometry).difference(_coerce_shapely(geom_b, shapely_geometry))


def symmetric_difference(geom_a: Any, geom_b: Any) -> Any:
    """Return the planar symmetric difference of *geom_a* and *geom_b* as a Shapely geometry."""
    _, shapely_geometry, _ = _require_shapely()
    return _coerce_shapely(geom_a, shapely_geometry).symmetric_difference(
        _coerce_shapely(geom_b, shapely_geometry)
    )


def area(geometry: Any) -> float:
    """Return the planar area of *geometry* in its native CRS units."""
    _, shapely_geometry, _ = _require_shapely()
    return float(_coerce_shapely(geometry, shapely_geometry).area)


def length(geometry: Any) -> float:
    """Return the planar length/perimeter of *geometry* in its native CRS units."""
    _, shapely_geometry, _ = _require_shapely()
    return float(_coerce_shapely(geometry, shapely_geometry).length)


def centroid(geometry: Any) -> Any:
    """Return the planar centroid of *geometry* as a Shapely Point."""
    _, shapely_geometry, _ = _require_shapely()
    return _coerce_shapely(geometry, shapely_geometry).centroid


def simplify(geometry: Any, tolerance: float, *, mode: SimplifyMode = "preserve") -> Any:
    """Simplify *geometry* using Douglas-Peucker within planar *tolerance*."""
    tol = _finite_float(tolerance, "tolerance")
    if tol < 0:
        raise ValueError("tolerance must be non-negative.")
    if mode not in _SIMPLIFY_MODES:
        raise ValueError(f"Unsupported simplify mode {mode!r}.")
    _, shapely_geometry, _ = _require_shapely()
    geom = _coerce_shapely(geometry, shapely_geometry)
    return geom.simplify(tol, preserve_topology=(mode == "preserve"))


def contains(geom_a: Any, geom_b: Any) -> bool:
    """Return ``True`` if *geom_a* spatially contains *geom_b*."""
    _, shapely_geometry, _ = _require_shapely()
    return bool(_coerce_shapely(geom_a, shapely_geometry).contains(_coerce_shapely(geom_b, shapely_geometry)))


def within(geom_a: Any, geom_b: Any) -> bool:
    """Return ``True`` if *geom_a* is spatially within *geom_b*."""
    _, shapely_geometry, _ = _require_shapely()
    return bool(_coerce_shapely(geom_a, shapely_geometry).within(_coerce_shapely(geom_b, shapely_geometry)))


def intersects(geom_a: Any, geom_b: Any) -> bool:
    """Return ``True`` if *geom_a* and *geom_b* spatially intersect."""
    _, shapely_geometry, _ = _require_shapely()
    return bool(_coerce_shapely(geom_a, shapely_geometry).intersects(_coerce_shapely(geom_b, shapely_geometry)))


def distance(geom_a: Any, geom_b: Any) -> float:
    """Return the minimum planar distance between *geom_a* and *geom_b*."""
    _, shapely_geometry, _ = _require_shapely()
    return float(_coerce_shapely(geom_a, shapely_geometry).distance(_coerce_shapely(geom_b, shapely_geometry)))


def is_valid(geometry: Any) -> bool:
    """Return ``True`` if *geometry* is topologically valid."""
    _, shapely_geometry, _ = _require_shapely()
    return bool(_coerce_shapely(geometry, shapely_geometry).is_valid)


def make_valid(geometry: Any) -> Any:
    """Repair an invalid geometry and return a valid Shapely geometry."""
    shapely, shapely_geometry, _ = _require_shapely()
    return shapely.make_valid(_coerce_shapely(geometry, shapely_geometry))
