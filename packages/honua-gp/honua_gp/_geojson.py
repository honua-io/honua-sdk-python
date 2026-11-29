"""FeatureCollection materialization and field-mapping helpers for managed GP processes.

honua-server's managed vector processes (``overlay.clip``, ``overlay.intersect``,
``overlay.union``, ``overlay.erase``, ``overlay.merge``, ``proximity.near``,
``data-management.append``, ``transform.computed-field``) accept inline RFC 7946
GeoJSON FeatureCollections on parameters declared with ``acceptsGeoJsonDataUri``.
This module bridges both scripting-API input shapes -- a server layer resolved
through :class:`honua_sdk.HonuaClient.source` and a bound GP job
:class:`~honua_gp._output_artifact.OutputArtifact` -- into that GeoJSON contract.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from ._errors import HonuaGpConfigurationError, HonuaGpResolveError
from ._resolve import descriptor_mapping, resolve
from ._session import HonuaSession


@dataclass(frozen=True)
class MaterializedLayer:
    """An input feature class materialized as an inline GeoJSON FeatureCollection."""

    collection: dict[str, Any]
    origin: str | None = None
    srid: int | None = None
    where: str | None = None


def _ring_signed_area(ring: Sequence[Sequence[Any]]) -> float:
    area = 0.0
    count = len(ring)
    for idx in range(count):
        x1, y1 = float(ring[idx][0]), float(ring[idx][1])
        x2, y2 = float(ring[(idx + 1) % count][0]), float(ring[(idx + 1) % count][1])
        area += x1 * y2 - x2 * y1
    return area / 2.0


def _vertex(point: Sequence[Any], *, dimensions: int) -> list[float]:
    x = float(point[0])
    y = float(point[1])
    if dimensions >= 3 and len(point) >= 3 and point[2] is not None:
        return [x, y, float(point[2])]
    return [x, y]


def _geoservices_rings_to_geojson(
    rings: Sequence[Sequence[Sequence[Any]]], *, dimensions: int
) -> dict[str, Any]:
    polygons: list[list[list[list[float]]]] = []
    for idx, ring in enumerate(rings):
        coords = [_vertex(v, dimensions=dimensions) for v in ring]
        is_hole = idx != 0 and _ring_signed_area(ring) > 0
        if is_hole and polygons:
            polygons[-1].append(coords)
        else:
            polygons.append([coords])
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def _geoservices_to_geojson(geom: Mapping[str, Any]) -> dict[str, Any] | None:
    dimensions = 3 if geom.get("hasZ") else 2
    if "x" in geom and "y" in geom:
        x, y = geom.get("x"), geom.get("y")
        if x is None or y is None:
            return None
        point_dims = 3 if (dimensions == 3 or (geom.get("z") is not None and geom.get("hasZ") is not False)) else 2
        return {
            "type": "Point",
            "coordinates": _vertex([x, y, geom.get("z")] if point_dims == 3 else [x, y], dimensions=point_dims),
        }
    if "points" in geom:
        points = geom.get("points") or []
        if not points:
            return None
        return {"type": "MultiPoint", "coordinates": [_vertex(p, dimensions=dimensions) for p in points]}
    if "paths" in geom:
        paths = geom.get("paths") or []
        if not paths:
            return None
        lines = [[_vertex(v, dimensions=dimensions) for v in path] for path in paths]
        if len(lines) == 1:
            return {"type": "LineString", "coordinates": lines[0]}
        return {"type": "MultiLineString", "coordinates": lines}
    if "rings" in geom:
        rings = geom.get("rings") or []
        if not rings:
            return None
        return _geoservices_rings_to_geojson(rings, dimensions=dimensions)
    return None


def geometry_to_geojson(geom: Any) -> dict[str, Any] | None:
    """Normalize a GeoJSON or GeoServices JSON geometry mapping to GeoJSON."""

    if not isinstance(geom, Mapping) or not geom:
        return None
    geom_type = geom.get("type")
    if isinstance(geom_type, str):
        if geom_type == "GeometryCollection":
            members = geom.get("geometries") or []
            converted = [geometry_to_geojson(m) for m in members]
            return {"type": "GeometryCollection", "geometries": [m for m in converted if m is not None]}
        if "coordinates" in geom:
            return {"type": geom_type, "coordinates": geom["coordinates"]}
    if any(key in geom for key in ("x", "rings", "paths", "points")):
        return _geoservices_to_geojson(geom)
    return None


def feature_to_geojson(feature: Any) -> dict[str, Any]:
    """Convert an SDK ``QueryFeature``, eval stub feature, or dict to GeoJSON Feature."""

    if isinstance(feature, Mapping):
        raw_props = feature.get("properties")
        if not isinstance(raw_props, Mapping):
            raw_props = feature.get("attributes")
        properties = dict(raw_props) if isinstance(raw_props, Mapping) else {}
        geometry = geometry_to_geojson(feature.get("geometry"))
        return {"type": "Feature", "geometry": geometry, "properties": properties}

    raw_props = getattr(feature, "attributes", None)
    if not isinstance(raw_props, Mapping):
        raw_props = getattr(feature, "properties", None)
    properties = dict(raw_props) if isinstance(raw_props, Mapping) else {}

    geo_interface = getattr(feature, "__geo_interface__", None)
    if isinstance(geo_interface, Mapping):
        geometry = dict(geo_interface)
    else:
        geometry = geometry_to_geojson(getattr(feature, "geometry", None))
    return {"type": "Feature", "geometry": geometry, "properties": properties}


def _origin_from_descriptor(descriptor: Mapping[str, Any]) -> str | None:
    locator = descriptor.get("locator") or {}
    service_id = locator.get("serviceId")
    layer_id = locator.get("layerId")
    if (
        isinstance(service_id, str)
        and service_id
        and isinstance(layer_id, int)
        and not isinstance(layer_id, bool)
    ):
        return f"honua://services/{service_id}/{layer_id}"
    return None


def _combine_where_clauses(first: str | None, second: str | None) -> str | None:
    parts = [clause for clause in (first, second) if isinstance(clause, str) and clause.strip()]
    if len(parts) <= 1:
        return parts[0] if parts else None
    return " AND ".join(f"({part})" for part in parts)


def materialize_feature_collection(
    value: Any,
    *,
    session: HonuaSession,
    where: str | None = None,
) -> MaterializedLayer:
    """Materialize a server layer or bound GP output as an inline GeoJSON FeatureCollection."""

    alias = session.get_layer(value) if isinstance(value, str) else None
    if alias is not None and alias.output is not None:
        effective_where = _combine_where_clauses(alias.where, where)
        if effective_where:
            raise HonuaGpConfigurationError(
                f"Cannot apply SQL filter {effective_where!r} to {value!r}: "
                "honua_gp does not evaluate SQL against a GP job result."
            )
        features = [feature_to_geojson(item) for item in alias.output.features]
        return MaterializedLayer(
            collection={"type": "FeatureCollection", "features": features},
            origin=alias.output.origin,
            srid=alias.output.srid,
        )

    resolved = resolve(alias.name if alias is not None else value, session=session)
    descriptor = descriptor_mapping(resolved, session=session)
    effective_where = _combine_where_clauses(alias.where if alias is not None else None, where)

    client = session.client()
    if not hasattr(client, "source"):
        raise HonuaGpConfigurationError("Configured Honua client does not expose Source facade.")
    source = client.source(descriptor)
    rows = source.iter_features(where=effective_where) if effective_where else source.iter_features()
    features = [feature_to_geojson(row) for row in rows]
    return MaterializedLayer(
        collection={"type": "FeatureCollection", "features": features},
        origin=_origin_from_descriptor(descriptor),
        where=effective_where,
    )


def parse_field_map(value: Any) -> str | None:
    """Normalize a ``management.Append`` ``field_mapping`` into ``source:target;...``."""

    if value is None:
        return None
    if isinstance(value, Mapping):
        if not value:
            return None
        pairs: list[str] = []
        for src, dst in value.items():
            src_text = str(src).strip()
            dst_text = str(dst).strip()
            if not src_text or not dst_text:
                raise HonuaGpConfigurationError(
                    f"management.Append field_mapping entry {src!r}:{dst!r} must have non-empty field names."
                )
            pairs.append(f"{src_text}:{dst_text}")
        return ";".join(pairs)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        entries = [part.strip() for part in text.split(";") if part.strip()]
        for entry in entries:
            if ":" not in entry:
                raise HonuaGpConfigurationError(
                    f"management.Append field_mapping={value!r} must be a dict or "
                    "semicolon-separated 'source:target' pairs; desktop FieldMappings objects are not supported."
                )
            src, dst = entry.split(":", 1)
            if not src.strip() or not dst.strip():
                raise HonuaGpConfigurationError(
                    f"management.Append field_mapping entry {entry!r} must have non-empty source and target names."
                )
        return ";".join(entries)
    raise HonuaGpConfigurationError(
        f"management.Append field_mapping={value!r} must be a dict or semicolon-separated 'source:target' string."
    )


def extract_target_layer_name(value: Any) -> str:
    """Extract a non-empty target layer name for ``data-management.copy-features``."""

    if not isinstance(value, str) or not value.strip():
        raise HonuaGpConfigurationError(
            f"management.Copy requires a non-empty target layer name; got {value!r}."
        )
    normalized = value.strip().replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    if not parts:
        raise HonuaGpConfigurationError(
            f"management.Copy requires a non-empty target layer name; got {value!r}."
        )
    return parts[-1]


__all__ = [
    "MaterializedLayer",
    "extract_target_layer_name",
    "feature_to_geojson",
    "geometry_to_geojson",
    "materialize_feature_collection",
    "parse_field_map",
]
