"""Thin optional Shapely and PyProj geometry helpers for CRS and bounding boxes.

Shapely and PyProj remain optional dependencies. Install them with::

    pip install honua-sdk[geometry]
"""

from __future__ import annotations

import importlib
import math
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk.models._geometry import geometry_to_geo_interface

__all__ = [
    "bbox_of",
    "to_crs",
    "transform_bbox",
]

_BBOX_LEN = 4
_MIN_3D_COLS = 3
_SHAPELY_EXTRA_HINT = (
    "shapely is required for geometry helpers. "
    "Install it with:  pip install honua-sdk[geometry]"
)
_PYPROJ_EXTRA_HINT = (
    "pyproj is required for CRS transformations. "
    "Install it with:  pip install honua-sdk[geometry]"
)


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
    """Reproject a geometry from ``src_crs`` to ``dst_crs`` using Shapely and PyProj.

    Accepts a Shapely geometry, a GeoJSON or GeoServices JSON mapping, or any
    object exposing ``__geo_interface__``, and returns a Shapely geometry.
    """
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
