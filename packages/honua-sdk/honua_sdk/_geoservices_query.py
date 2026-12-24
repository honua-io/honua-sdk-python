"""GeoServices REST request-construction helpers for spatial filters and statistics.

The Honua FeatureServer (GeoServices REST) ``query`` endpoint already supports
arbitrary-geometry spatial filters (``geometry`` + ``geometryType`` +
``spatialRel`` + ``inSR`` + ``distance``/``units``) and server-side
statistics/aggregation (``outStatistics`` + ``groupByFieldsForStatistics`` +
``returnDistinctValues`` + ``returnCountOnly``).

This module is the SDK-side translation layer that turns a Pythonic
spatial-filter mapping (accepting GeoServices JSON, GeoJSON, or any object exposing
``__geo_interface__`` such as a ``shapely`` geometry) plus a chosen spatial
relationship into the GeoServices query parameters, and turns a list of
statistic definitions / group-by fields into their GeoServices equivalents.
It is pure request construction — no server change is required.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from ._axis_order import x_first
from ._feature_reference import UNKNOWN_REFERENCE, axis_uri, feature_reference, geometry_reference, geoservices_label
from ._result_crs import WGS84_WKID
from .models._geometry import geojson_to_geoservices_geometry

# Spatial relationships

#: Canonical spatial-relationship tokens accepted on a spatial filter, mapped to
#: their GeoServices ``spatialRel`` values. Accepts the bare relationship name
#: (``"intersects"``), the gRPC-style ``SCREAMING_SNAKE`` form
#: (``"WITHIN_DISTANCE"``), and the raw GeoServices REST token (``"esriSpatialRelWithin"``).
_SPATIAL_REL: dict[str, str] = {
    "intersects": "esriSpatialRelIntersects",
    "envelope-intersects": "esriSpatialRelEnvelopeIntersects",
    "envelopeintersects": "esriSpatialRelEnvelopeIntersects",
    "contains": "esriSpatialRelContains",
    "within": "esriSpatialRelWithin",
    "crosses": "esriSpatialRelCrosses",
    "touches": "esriSpatialRelTouches",
    "overlaps": "esriSpatialRelOverlaps",
    "relation": "esriSpatialRelRelation",
    # Distance-based relationships have no dedicated ``spatialRel`` token in
    # GeoServices; they are expressed as ``geometry`` + ``distance`` + ``units``
    # against an intersects relation. Mapped here so callers can name the intent.
    "within-distance": "esriSpatialRelIntersects",
    "withindistance": "esriSpatialRelIntersects",
}

#: Relationship tokens that imply a distance-based query (``distance`` + ``units``).
_DISTANCE_RELATIONSHIPS = frozenset({"within-distance", "withindistance"})


def normalize_spatial_relationship(value: str) -> str:
    """Map a relationship name to its GeoServices ``spatialRel`` token.

    Accepts the canonical lower-case names (``"intersects"``, ``"within"``,
    ``"within-distance"``, ...), the gRPC ``SpatialRelationship`` enum member
    name (``"WITHIN_DISTANCE"``), or a raw ``esriSpatialRel*`` token (returned
    unchanged). Raises :class:`ValueError` on an unrecognised relationship.
    """
    text = str(value).strip()
    if text.startswith("esriSpatialRel"):
        return text
    key = text.lower().replace("_", "-")
    try:
        return _SPATIAL_REL[key]
    except KeyError as exc:
        supported = ", ".join(sorted(_SPATIAL_REL))
        raise ValueError(
            f"Unsupported spatial relationship {value!r}. Expected one of: {supported}."
        ) from exc


def _is_distance_relationship(value: str) -> bool:
    return str(value).strip().lower().replace("_", "-") in _DISTANCE_RELATIONSHIPS


# Geometry coercion (GeoServices JSON / GeoJSON / __geo_interface__) → GeoServices JSON

#: Index of the first non-planar ordinate (z) in an ``[x, y, z]`` coordinate.
_XY_LEN = 2

_GEOJSON_TO_GEOSERVICES_TYPE = {
    "Point": "esriGeometryPoint",
    "MultiPoint": "esriGeometryMultipoint",
    "LineString": "esriGeometryPolyline",
    "MultiLineString": "esriGeometryPolyline",
    "Polygon": "esriGeometryPolygon",
    "MultiPolygon": "esriGeometryPolygon",
}


def _thaw_json_value(value: Any) -> Any:
    """Recursively convert nested read-only mappings/tuples into plain JSON containers."""
    if isinstance(value, Mapping):
        return {k: _thaw_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_thaw_json_value(item) for item in value]
    return value


def coerce_geometry(geometry: Any, *, default_type: str | None = None) -> tuple[dict[str, Any], str]:
    """Coerce a geometry to ``(geometry_json, geometry_type)``.

    Accepts:

    * GeoServices JSON mappings (``{"x", "y"}``, ``{"rings": ...}``, ``{"paths": ...}``,
      ``{"points": ...}``, or an envelope ``{"xmin", "ymin", "xmax", "ymax"}``) —
      passed through with the geometry type inferred from its keys.
    * GeoJSON geometry mappings (``{"type", "coordinates"}``).
    * Any object exposing ``__geo_interface__`` (e.g. a ``shapely`` geometry),
      which yields a GeoJSON geometry.

    ``default_type`` is an explicit ``esriGeometryType`` override; when provided
    it is used verbatim for a GeoServices JSON mapping whose shape can't be inferred,
    instead of raising.

    Returns the GeoServices JSON geometry dict and its ``geometryType`` token.
    """
    if geometry is None:
        raise ValueError("spatial_filter requires a geometry.")
    # shapely / GeoJSON-like objects expose __geo_interface__.
    if not isinstance(geometry, Mapping) and hasattr(geometry, "__geo_interface__"):
        geometry = _with_reference_of(geometry)
    if not isinstance(geometry, Mapping):
        raise TypeError(
            "spatial_filter geometry must be a GeoServices JSON mapping, a GeoJSON "
            "geometry, or an object exposing __geo_interface__ (e.g. shapely)."
        )

    # GeoJSON geometry: has a "type" + "coordinates".
    if "type" in geometry and "coordinates" in geometry:
        converted = _geojson_geometry_to_geoservices(geometry)
        reference = geometry_reference(geometry) or (UNKNOWN_REFERENCE if geometry.get("crs", "") is None else None)
        located = converted if reference is None else {**converted, "spatialReference": _label_or_unknown(reference)}
        return located, _GEOJSON_TO_GEOSERVICES_TYPE.get(str(geometry.get("type")), "esriGeometryPolygon")

    plain = _thaw_json_value(geometry)
    if default_type is not None:
        return plain, default_type
    return plain, _geoservices_geometry_type(plain)


def _with_reference_of(shape: Any) -> Any:
    """Return the GeoJSON of *shape* in x, y order. That of a feature states the system that the feature was read in."""
    interface = shape.__geo_interface__
    reference = feature_reference(shape)
    if reference is None or not isinstance(interface, Mapping):
        return interface
    return {**x_first(interface, axis_uri(reference)), "spatialReference": _label_or_unknown(reference)}


def _label_or_unknown(reference: Mapping[str, Any]) -> dict[str, Any]:
    return geoservices_label(reference) or dict(UNKNOWN_REFERENCE)


def _geoservices_geometry_type(geometry: Mapping[str, Any]) -> str:
    if "x" in geometry and "y" in geometry:
        return "esriGeometryPoint"
    if "rings" in geometry:
        return "esriGeometryPolygon"
    if "paths" in geometry:
        return "esriGeometryPolyline"
    if "points" in geometry:
        return "esriGeometryMultipoint"
    if {"xmin", "ymin", "xmax", "ymax"} <= set(geometry):
        return "esriGeometryEnvelope"
    raise ValueError(
        "Could not infer the GeoServices geometry type from the spatial_filter geometry; "
        "provide an explicit 'geometryType' in the spatial_filter mapping."
    )


def _geojson_geometry_to_geoservices(geometry: Mapping[str, Any]) -> dict[str, Any]:
    return geojson_to_geoservices_geometry(geometry)


# Spatial-filter mapping → GeoServices params


def _first(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _sr_wkid(value: Any) -> int | str | None:
    """Extract a wkid (or wkt string) from an SR mapping / int / string."""
    if value is None:
        return None
    if isinstance(value, Mapping):
        wkid = _first(value, "wkid", "latestWkid", "latest_wkid")
        if wkid is not None:
            return int(wkid) if not isinstance(wkid, bool) else None
        wkt = value.get("wkt")
        return str(wkt) if wkt else None
    if isinstance(value, bool):
        return None
    if isinstance(value, int | str):
        return value
    return str(value)


def spatial_filter_params(spatial_filter: Mapping[str, Any]) -> dict[str, Any]:
    """Translate a spatial-filter mapping into GeoServices ``query`` params.

    Recognised keys (case-insensitive aliases accepted):

    * ``geometry`` — GeoServices JSON / GeoJSON / ``__geo_interface__`` geometry (required).
    * ``relationship`` / ``spatial_relationship`` / ``relation`` — relationship
      token (default ``"intersects"``). See :data:`_SPATIAL_REL`.
    * ``geometry_type`` / ``geometryType`` — explicit GeoServices geometry type
      override (otherwise inferred from the geometry).
    * ``in_sr`` / ``sr`` / ``spatial_reference`` — input spatial reference
      (EPSG/wkid; defaults to the geometry's embedded ``spatialReference`` or 4326).
    * ``distance`` and ``units`` / ``distance_unit`` — distance-based filter
      (required when the relationship is ``within-distance``).
    """
    geometry_value = _first(spatial_filter, "geometry", "geom", "shape")
    explicit_type = _first(spatial_filter, "geometry_type", "geometryType")
    geoservices_geometry, inferred_type = coerce_geometry(geometry_value, default_type=explicit_type)
    geometry_type = explicit_type or inferred_type
    in_sr = _sr_wkid(
        _first(spatial_filter, "in_sr", "inSR", "sr", "spatial_reference", "spatialReference")
    )
    if in_sr is None:
        in_sr = _stated_wkid(geoservices_geometry)
    elif geoservices_geometry.get("spatialReference") == UNKNOWN_REFERENCE:
        del geoservices_geometry["spatialReference"]

    relationship = (
        _first(spatial_filter, "relationship", "spatial_relationship", "spatialRelationship", "relation")
        or "intersects"
    )
    spatial_rel = normalize_spatial_relationship(str(relationship))

    params: dict[str, Any] = {
        "geometry": json.dumps(geoservices_geometry, separators=(",", ":")),
        "geometryType": geometry_type,
        "spatialRel": spatial_rel,
        "inSR": in_sr,
    }

    distance = _first(spatial_filter, "distance")
    units = _first(spatial_filter, "units", "distance_unit", "distanceUnit")
    if _is_distance_relationship(str(relationship)) and distance is None:
        raise ValueError("A 'within-distance' spatial filter requires a 'distance' value.")
    if distance is not None:
        params["distance"] = distance
        if units is not None:
            params["units"] = _distance_units(units)

    return params


def _stated_wkid(geometry: Mapping[str, Any]) -> int | str:
    stated = geometry.get("spatialReference")
    if not stated:
        return WGS84_WKID
    wkid = _sr_wkid(stated)
    if wkid is None:
        raise ValueError(
            "The coordinate system of the geometry in spatial_filter is unknown or has no code. Name it with in_sr."
        )
    return wkid


_DISTANCE_UNITS = {
    "meters": "esriSRUnit_Meter",
    "meter": "esriSRUnit_Meter",
    "m": "esriSRUnit_Meter",
    "kilometers": "esriSRUnit_Kilometer",
    "kilometer": "esriSRUnit_Kilometer",
    "km": "esriSRUnit_Kilometer",
    "feet": "esriSRUnit_Foot",
    "foot": "esriSRUnit_Foot",
    "ft": "esriSRUnit_Foot",
    "miles": "esriSRUnit_StatuteMile",
    "mile": "esriSRUnit_StatuteMile",
    "mi": "esriSRUnit_StatuteMile",
}


def _distance_units(value: Any) -> str:
    text = str(value).strip()
    if text.startswith("esriSRUnit"):
        return text
    try:
        return _DISTANCE_UNITS[text.lower()]
    except KeyError as exc:
        supported = ", ".join(sorted(_DISTANCE_UNITS))
        raise ValueError(
            f"Unsupported distance unit {value!r}. Expected one of: {supported}."
        ) from exc


# Statistics / aggregation → GeoServices params

_STATISTIC_TYPES = frozenset({"count", "sum", "min", "max", "avg", "stddev", "var"})


def _statistic_definition(stat: Mapping[str, Any]) -> dict[str, Any]:
    stat_type = _first(stat, "statisticType", "statistic_type", "type")
    on_field = _first(stat, "onStatisticField", "on_statistic_field", "field", "on")
    out_name = _first(stat, "outStatisticFieldName", "out_statistic_field_name", "out", "as", "alias")
    if stat_type is None or on_field is None:
        raise ValueError(
            "Each out_statistics entry requires a 'statistic_type' and an 'on_statistic_field'."
        )
    normalized_type = str(stat_type).strip().lower()
    if normalized_type not in _STATISTIC_TYPES:
        supported = ", ".join(sorted(_STATISTIC_TYPES))
        raise ValueError(
            f"Unsupported statistic type {stat_type!r}. Expected one of: {supported}."
        )
    definition: dict[str, Any] = {
        "statisticType": normalized_type,
        "onStatisticField": str(on_field),
    }
    definition["outStatisticFieldName"] = str(out_name) if out_name else f"{normalized_type}_{on_field}"
    return definition


def statistics_params(
    *,
    out_statistics: Sequence[Mapping[str, Any]] | None = None,
    group_by: str | Sequence[str] | None = None,
    return_distinct_values: bool | None = None,
    return_count_only: bool | None = None,
) -> dict[str, Any]:
    """Translate statistics/aggregation inputs into GeoServices ``query`` params.

    Mirrors the scripting-API / web GIS Python API summary-statistics surface:

    * ``out_statistics`` → ``outStatistics`` (a JSON array of statistic defs).
    * ``group_by`` → ``groupByFieldsForStatistics`` (comma-joined).
    * ``return_distinct_values`` → ``returnDistinctValues``.
    * ``return_count_only`` → ``returnCountOnly``.
    """
    params: dict[str, Any] = {}
    if out_statistics:
        definitions = [_statistic_definition(stat) for stat in out_statistics]
        params["outStatistics"] = json.dumps(definitions, separators=(",", ":"))
    if group_by is not None:
        params["groupByFieldsForStatistics"] = (
            group_by if isinstance(group_by, str) else ",".join(str(field) for field in group_by)
        )
    if return_distinct_values:
        params["returnDistinctValues"] = "true"
    if return_count_only:
        params["returnCountOnly"] = "true"
    return params


def requests_statistics(extra_params: Mapping[str, Any] | None) -> bool:
    return "outStatistics" in (extra_params or {})


def statistics_order(extra_params: Mapping[str, Any]) -> str:
    """Return an order that is the same for every page: the caller's own, then the group fields it leaves out.

    A server need not keep unordered groups in one sequence between two
    requests, so pages of them can overlap and miss others.
    """
    terms, group_fields = (
        [term.strip() for term in str(extra_params.get(name) or "").split(",") if term.strip()]
        for name in ("orderByFields", "groupByFieldsForStatistics")
    )
    ordered = {term.split()[0].casefold() for term in terms}
    return ",".join([*terms, *(field for field in group_fields if field.casefold() not in ordered)])
