"""Pure-Python WKT <-> GeoJSON conversion and feature normalization helpers."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any

from honua_sdk._feature_reference import feature_reference
from honua_sdk.models import Feature, FeatureSet, QueryFeature, Result
from honua_sdk.models._geometry import geometry_to_geo_interface

_EWKT_PREFIX_RE = re.compile(r"^\s*SRID\s*=\s*(\d{1,10})\s*;\s*", re.IGNORECASE)
_GEOM_HEADER_RE = re.compile(
    r"^\s*(POINT|LINESTRING|POLYGON|MULTIPOINT|MULTILINESTRING|MULTIPOLYGON|GEOMETRYCOLLECTION)"
    r"(?:\s+(ZM|Z|M))?\s*(EMPTY|\(.*\))\s*$",
    re.IGNORECASE | re.DOTALL,
)
_MIN_COORDS = 2
_MAX_COORDS = 3
_MAX_NESTING_DEPTH = 64


def _split_top_level(text: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    start = 0
    for idx, ch in enumerate(text):
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth < 0:
                raise ValueError(f"Unbalanced parentheses in WKT: {text!r}")
        elif ch == "," and depth == 0:
            parts.append(text[start:idx].strip())
            start = idx + 1
    if depth != 0:
        raise ValueError(f"Unbalanced parentheses in WKT: {text!r}")
    tail = text[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def _strip_outer_parens(text: str) -> str:
    stripped = text.strip()
    if not (stripped.startswith("(") and stripped.endswith(")")):
        raise ValueError(f"Expected parenthesized WKT group, got {text!r}")
    return stripped[1:-1].strip()


def _parse_coord(token: str, *, max_ordinates: int = _MAX_COORDS) -> list[float]:
    parts = token.strip().split()
    if len(parts) < _MIN_COORDS:
        raise ValueError(f"WKT coordinate requires at least 2 ordinates: {token!r}")
    coords = [float(part) for part in parts[:max_ordinates]]
    if not all(math.isfinite(val) for val in coords):
        raise ValueError(f"WKT coordinate values must be finite numbers: {token!r}")
    return coords


def _parse_coord_seq(body: str, *, max_ordinates: int = _MAX_COORDS) -> list[list[float]]:
    return [_parse_coord(item, max_ordinates=max_ordinates) for item in _split_top_level(body)]


def _parse_polygon_body(body: str, *, max_ordinates: int = _MAX_COORDS) -> list[list[list[float]]]:
    return [
        _parse_coord_seq(_strip_outer_parens(ring), max_ordinates=max_ordinates)
        for ring in _split_top_level(body)
    ]


def _parse_multipoint_body(body: str, *, max_ordinates: int = _MAX_COORDS) -> list[list[float]]:
    points: list[list[float]] = []
    for item in _split_top_level(body):
        cleaned = _strip_outer_parens(item) if item.startswith("(") else item
        points.append(_parse_coord(cleaned, max_ordinates=max_ordinates))
    return points


def _parse_multilinestring_body(inner: str, max_ordinates: int) -> dict[str, Any]:
    lines = [
        _parse_coord_seq(_strip_outer_parens(part), max_ordinates=max_ordinates)
        for part in _split_top_level(inner)
    ]
    return {"type": "MultiLineString", "coordinates": lines}


def _parse_multipolygon_body(inner: str, max_ordinates: int) -> dict[str, Any]:
    polys = [
        _parse_polygon_body(_strip_outer_parens(part), max_ordinates=max_ordinates)
        for part in _split_top_level(inner)
        if part.strip().upper() != "EMPTY"
    ]
    return {"type": "MultiPolygon", "coordinates": polys}


def _parse_geometrycollection_body(inner: str, _max_ordinates: int, _depth: int = 0) -> dict[str, Any]:
    geoms = [
        parsed
        for part in _split_top_level(inner)
        if (parsed := _wkt_to_geojson(part, _depth + 1)) is not None
    ]
    return {"type": "GeometryCollection", "geometries": geoms}


_WKT_BODY_PARSERS: Mapping[str, Any] = {
    "POINT": lambda inner, lim: {"type": "Point", "coordinates": _parse_coord(inner, max_ordinates=lim)},
    "LINESTRING": lambda inner, lim: {"type": "LineString", "coordinates": _parse_coord_seq(inner, max_ordinates=lim)},
    "POLYGON": lambda inner, lim: {"type": "Polygon", "coordinates": _parse_polygon_body(inner, max_ordinates=lim)},
    "MULTIPOINT": lambda inner, lim: {
        "type": "MultiPoint",
        "coordinates": _parse_multipoint_body(inner, max_ordinates=lim),
    },
    "MULTILINESTRING": _parse_multilinestring_body,
    "MULTIPOLYGON": _parse_multipolygon_body,
    "GEOMETRYCOLLECTION": _parse_geometrycollection_body,
}


def _parse_body(geom_type: str, inner: str, max_ordinates: int, _depth: int = 0) -> dict[str, Any]:
    if geom_type == "GEOMETRYCOLLECTION":
        return _parse_geometrycollection_body(inner, max_ordinates, _depth)
    parser = _WKT_BODY_PARSERS[geom_type]
    result: dict[str, Any] = parser(inner, max_ordinates)
    return result


def ewkt_srid(wkt: str) -> int | None:
    """Return the SRID that an EWKT string states for its coordinates. PostGIS writes 0 for an unknown one."""
    prefix = _EWKT_PREFIX_RE.match(wkt)
    return int(prefix[1]) or None if prefix else None


def _wkt_to_geojson(wkt: str, _depth: int) -> dict[str, Any] | None:
    if _depth > _MAX_NESTING_DEPTH:
        raise ValueError("WKT geometry nesting depth exceeds limit.")
    cleaned = _EWKT_PREFIX_RE.sub("", wkt.strip())
    if not cleaned:
        return None
    match = _GEOM_HEADER_RE.match(cleaned)
    if match is None:
        raise ValueError(f"Unsupported or invalid WKT geometry: {wkt!r}")
    geom_type = match.group(1).upper()
    dim_tag = (match.group(2) or "").upper()
    body = match.group(3).strip()
    if body.upper() == "EMPTY":
        return None
    max_ordinates = _MIN_COORDS if dim_tag == "M" else _MAX_COORDS
    return _parse_body(geom_type, _strip_outer_parens(body), max_ordinates, _depth)


def wkt_to_geojson(wkt: str) -> dict[str, Any] | None:
    """Parse a WKT or EWKT string into a GeoJSON geometry mapping (``None`` for EMPTY).

    Measured-only ``M`` geometries drop the measure ordinate to 2D GeoJSON; ``ZM``
    geometries keep ``[x, y, z]`` and drop the trailing measure ordinate.
    """
    return _wkt_to_geojson(wkt, 0)


def _fmt_coord(coord: Sequence[Any]) -> str:
    return " ".join(f"{float(v):.15g}" for v in coord[:_MAX_COORDS])


def _fmt_seq(coords: Sequence[Sequence[Any]]) -> str:
    return "(" + ", ".join(_fmt_coord(pt) for pt in coords) + ")"


def _fmt_rings(rings: Sequence[Sequence[Sequence[Any]]]) -> str:
    return "(" + ", ".join(_fmt_seq(ring) for ring in rings) + ")"


def _format_collection_wkt(geo: Mapping[str, Any], _depth: int = 0) -> str:
    items = [
        part
        for child in geo.get("geometries", ())
        if isinstance(child, Mapping) and (part := _geojson_to_wkt(child, _depth + 1)) and not part.endswith(" EMPTY")
    ]
    return f"GEOMETRYCOLLECTION ({', '.join(items)})" if items else "GEOMETRYCOLLECTION EMPTY"


_COORD_FORMATTERS: Mapping[str, Any] = {
    "Point": lambda coords: f"POINT ({_fmt_coord(coords)})",
    "LineString": lambda coords: f"LINESTRING {_fmt_seq(coords)}",
    "Polygon": lambda coords: f"POLYGON {_fmt_rings(coords)}",
    "MultiPoint": lambda coords: f"MULTIPOINT {_fmt_seq(coords)}",
    "MultiLineString": lambda coords: f"MULTILINESTRING ({', '.join(_fmt_seq(line) for line in coords)})",
    "MultiPolygon": lambda coords: f"MULTIPOLYGON ({', '.join(_fmt_rings(poly) for poly in coords)})",
}


def _geojson_to_wkt(geometry: Mapping[str, Any] | None, _depth: int) -> str:
    if _depth > _MAX_NESTING_DEPTH:
        raise ValueError("GeoJSON geometry nesting depth exceeds limit.")
    if geometry is None:
        return ""
    geo = geometry_to_geo_interface(geometry)
    if geo is None:
        return ""
    geom_type = str(geo.get("type", ""))
    if geom_type == "GeometryCollection":
        return _format_collection_wkt(geo, _depth)
    formatter = _COORD_FORMATTERS.get(geom_type)
    coords = geo.get("coordinates")
    if formatter is not None and isinstance(coords, Sequence):
        if len(coords) == 0:
            return f"{geom_type.upper()} EMPTY"
        formatted: str = formatter(coords)
        return formatted
    raise ValueError(f"Unsupported GeoJSON geometry type: {geom_type!r}")


def geojson_to_wkt(geometry: Mapping[str, Any] | None) -> str:
    """Serialize a GeoJSON (or GeoServices) geometry mapping to WKT."""
    return _geojson_to_wkt(geometry, 0)


def _iter_positions(obj: Any, _depth: int = 0) -> Iterable[tuple[float, float]]:
    if _depth > _MAX_NESTING_DEPTH:
        raise ValueError("GeoJSON coordinate nesting depth exceeds limit.")
    if isinstance(obj, Sequence) and not isinstance(obj, str | bytes) and obj:
        first = obj[0]
        if isinstance(first, int | float) and not isinstance(first, bool) and len(obj) >= _MIN_COORDS:
            yield (float(obj[0]), float(obj[1]))
            return
        for item in obj:
            yield from _iter_positions(item, _depth + 1)


def _iter_geometry_positions(geom: Mapping[str, Any], _depth: int = 0) -> Iterable[tuple[float, float]]:
    if _depth > _MAX_NESTING_DEPTH:
        raise ValueError("GeoJSON geometry nesting depth exceeds limit.")
    if "coordinates" in geom:
        yield from _iter_positions(geom["coordinates"], _depth + 1)
    for child in geom.get("geometries", ()):
        if isinstance(child, Mapping):
            yield from _iter_geometry_positions(child, _depth + 1)


def compute_extent(geometries: Iterable[Mapping[str, Any] | None]) -> dict[str, float] | None:
    """Compute a 2D ``{xmin, ymin, xmax, ymax}`` extent from GeoJSON geometries."""
    xs: list[float] = []
    ys: list[float] = []
    for geom in geometries:
        if not geom:
            continue
        for x, y in _iter_geometry_positions(geom):
            xs.append(x)
            ys.append(y)
    if not xs:
        return None
    return {"xmin": min(xs), "ymin": min(ys), "xmax": max(xs), "ymax": max(ys)}


def normalize_input_features(
    features: Result[Any] | FeatureSet | Sequence[Any] | Mapping[str, Any],
) -> list[QueryFeature]:
    """Normalize supported Honua feature collections or GeoJSON mappings into ``QueryFeature`` items."""
    raw_items: Sequence[Any]
    if isinstance(features, Result | FeatureSet):
        raw_items = features.features
    elif isinstance(features, Mapping) and features.get("type") == "FeatureCollection":
        fc_features = features.get("features")
        raw_items = fc_features if isinstance(fc_features, Sequence) else ()
    elif isinstance(features, Sequence) and not isinstance(features, str | bytes):
        raw_items = features
    else:
        raise TypeError(f"Unsupported feature collection type: {type(features).__name__}")

    normalized: list[QueryFeature] = []
    for item in raw_items:
        normalized.append(_normalize_one(item))
    return normalized


def _normalize_one(item: Any) -> QueryFeature:
    if isinstance(item, QueryFeature):
        return replace(
            item,
            properties=dict(item.properties),
            geometry=geometry_to_geo_interface(item.geometry),
            raw=dict(item.raw),
            spatial_reference=feature_reference(item),
        )
    if isinstance(item, Feature):
        return QueryFeature(
            id=item.object_id,
            properties=dict(item.attributes),
            geometry=item.__geo_interface__,
            raw=dict(item.raw),
            spatial_reference=feature_reference(item),
        )
    if isinstance(item, Mapping):
        props = item.get("properties") if "properties" in item else item.get("attributes")
        geom = item.get("geometry")
        return QueryFeature(
            id=item.get("id"),
            properties=dict(props) if isinstance(props, Mapping) else {},
            geometry=geometry_to_geo_interface(geom) if isinstance(geom, Mapping) else None,
            raw=dict(item),
            spatial_reference=feature_reference(item),
        )
    raise TypeError(f"Unsupported feature element type: {type(item).__name__}")


__all__ = [
    "compute_extent",
    "ewkt_srid",
    "geojson_to_wkt",
    "normalize_input_features",
    "wkt_to_geojson",
]
