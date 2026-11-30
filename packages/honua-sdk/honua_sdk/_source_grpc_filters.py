"""Spatial-filter and aggregation mappers for gRPC ``Source`` queries."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ._geoservices_query import _first, _sr_wkid, _statistic_definition, coerce_geometry

_WGS84_SRID = 4326
_EPSG_PREFIX = "EPSG:"

_ALLOWED_SPATIAL_KEYS = frozenset(
    {
        "geometry",
        "geom",
        "shape",
        "geometry_type",
        "geometryType",
        "relationship",
        "spatial_relationship",
        "spatialRelationship",
        "relation",
        "in_sr",
        "inSR",
        "sr",
        "spatial_reference",
        "spatialReference",
        "distance",
        "units",
        "distance_unit",
        "distanceUnit",
        "nearest_count",
        "nearestCount",
        "return_distance",
        "returnDistance",
    }
)
_ALLOWED_AGGREGATION_KEYS = frozenset(
    {
        "out_statistics",
        "outStatistics",
        "statistics",
        "group_by",
        "groupBy",
        "groupByFieldsForStatistics",
        "return_distinct_values",
        "returnDistinctValues",
        "distinct",
        "return_count_only",
        "returnCountOnly",
        "count_only",
    }
)

_RELATIONSHIP_NAMES: dict[str, str] = {
    "intersects": "INTERSECTS",
    "esrispatialrelintersects": "INTERSECTS",
    "within": "WITHIN",
    "esrispatialrelwithin": "WITHIN",
    "contains": "CONTAINS",
    "esrispatialrelcontains": "CONTAINS",
    "envelope-intersects": "ENVELOPE_INTERSECTS",
    "envelopeintersects": "ENVELOPE_INTERSECTS",
    "esrispatialrelenvelopeintersects": "ENVELOPE_INTERSECTS",
    "crosses": "CROSSES",
    "esrispatialrelcrosses": "CROSSES",
    "touches": "TOUCHES",
    "esrispatialreltouches": "TOUCHES",
    "overlaps": "OVERLAPS",
    "esrispatialreloverlaps": "OVERLAPS",
    "disjoint": "DISJOINT",
    "equals": "EQUALS",
    "within-distance": "WITHIN_DISTANCE",
    "withindistance": "WITHIN_DISTANCE",
    "beyond-distance": "BEYOND_DISTANCE",
    "beyonddistance": "BEYOND_DISTANCE",
    "nearest-neighbor": "NEAREST_NEIGHBOR",
    "nearestneighbor": "NEAREST_NEIGHBOR",
}

_UNIT_NAMES: dict[str, str] = {
    "meters": "METERS",
    "meter": "METERS",
    "m": "METERS",
    "esrisrunit-meter": "METERS",
    "feet": "FEET",
    "foot": "FEET",
    "ft": "FEET",
    "esrisrunit-foot": "FEET",
    "kilometers": "KILOMETERS",
    "kilometer": "KILOMETERS",
    "km": "KILOMETERS",
    "esrisrunit-kilometer": "KILOMETERS",
    "miles": "MILES",
    "mile": "MILES",
    "mi": "MILES",
    "esrisrunit-statutemile": "MILES",
}


def coerce_grpc_spatial_ref(value: Any) -> Any:
    """Convert an EPSG int/string, SR mapping, or ``SpatialReference`` into a gRPC ``SpatialReference``."""
    if value is None:
        return None
    from .grpc import SpatialReference  # noqa: PLC0415

    if isinstance(value, SpatialReference):
        return value
    extracted = _sr_wkid(value)
    if extracted is None:
        return None
    if isinstance(extracted, int):
        return SpatialReference(wkid=extracted)
    text = str(extracted).strip()
    upper = text.upper()
    wkid_text = upper[len(_EPSG_PREFIX) :] if upper.startswith(_EPSG_PREFIX) else text
    if wkid_text.isdigit():
        return SpatialReference(wkid=int(wkid_text))
    return SpatialReference(wkt=text)


def _coerce_relationship(value: Any) -> Any:
    from .grpc import SpatialRelationship  # noqa: PLC0415

    if isinstance(value, SpatialRelationship):
        return value
    key = str(value).strip().lower().replace("_", "-")
    member_name = _RELATIONSHIP_NAMES.get(key)
    if member_name is None:
        raise ValueError(f"Unsupported gRPC spatial relationship {value!r}.")
    return getattr(SpatialRelationship, member_name)


def _coerce_distance_unit(value: Any) -> Any:
    from .grpc import DistanceUnit  # noqa: PLC0415

    if value is None:
        return DistanceUnit.UNSPECIFIED
    if isinstance(value, DistanceUnit):
        return value
    key = str(value).strip().lower().replace("_", "-")
    member_name = _UNIT_NAMES.get(key)
    if member_name is None:
        raise ValueError(f"Unsupported gRPC distance unit {value!r}.")
    return getattr(DistanceUnit, member_name)


def build_grpc_spatial_filter(spatial_filter: Mapping[str, Any]) -> Any:
    """Translate a canonical ``Query.spatial_filter`` mapping into a gRPC :class:`SpatialFilter`."""
    from .grpc import SpatialFilter, SpatialReference, SpatialRelationship  # noqa: PLC0415

    unexpected = sorted(set(spatial_filter) - _ALLOWED_SPATIAL_KEYS)
    if unexpected:
        raise ValueError(f"Unsupported gRPC spatial_filter option(s): {', '.join(unexpected)}.")

    geom_val = _first(spatial_filter, "geometry", "geom", "shape")
    explicit_type = _first(spatial_filter, "geometry_type", "geometryType")
    geoservices_geom, _ = coerce_geometry(geom_val, default_type=explicit_type)

    raw_rel = _first(spatial_filter, "relationship", "spatial_relationship", "spatialRelationship", "relation")
    rel = _coerce_relationship(raw_rel if raw_rel is not None else "intersects")

    raw_sr = _first(spatial_filter, "in_sr", "inSR", "sr", "spatial_reference", "spatialReference")
    sr = coerce_grpc_spatial_ref(raw_sr)
    if sr is None and isinstance(geoservices_geom, Mapping):
        sr = coerce_grpc_spatial_ref(geoservices_geom.get("spatialReference"))
    if sr is None:
        sr = SpatialReference(wkid=_WGS84_SRID)

    distance = _first(spatial_filter, "distance")
    if rel in {SpatialRelationship.WITHIN_DISTANCE, SpatialRelationship.BEYOND_DISTANCE} and distance is None:
        raise ValueError(f"Spatial relationship {rel.name!r} requires a 'distance' value.")
    units = _first(spatial_filter, "units", "distance_unit", "distanceUnit")
    nearest = _first(spatial_filter, "nearest_count", "nearestCount")
    return_dist = _first(spatial_filter, "return_distance", "returnDistance")

    return SpatialFilter(
        geometry=geoservices_geom,
        spatial_relationship=rel,
        spatial_reference=sr,
        distance=float(distance) if distance is not None else 0.0,
        distance_unit=_coerce_distance_unit(units),
        nearest_count=int(nearest) if nearest is not None else 0,
        return_distance=bool(return_dist) if return_dist is not None else False,
    )


def _coerce_group_by(value: Any) -> list[str] | None:
    if value is None:
        return None
    if isinstance(value, str):
        parts = [part.strip() for part in value.split(",") if part.strip()]
        return parts or None
    if isinstance(value, Sequence):
        return [str(item) for item in value]
    raise ValueError(f"group_by must be a string or sequence of field names; got {type(value).__name__}.")


def extract_grpc_aggregation(aggregation: Mapping[str, Any] | None) -> dict[str, Any]:
    """Translate ``Query.aggregation`` into gRPC ``QueryFeaturesRequest`` keyword fields."""
    if not aggregation:
        return {}
    from .grpc import StatisticDefinition, StatisticType  # noqa: PLC0415

    unexpected = sorted(set(aggregation) - _ALLOWED_AGGREGATION_KEYS)
    if unexpected:
        raise ValueError(f"Unsupported gRPC aggregation option(s): {', '.join(unexpected)}.")

    raw_stats = _first(aggregation, "out_statistics", "outStatistics", "statistics")
    out_statistics: list[StatisticDefinition] | None = None
    if raw_stats is not None:
        if not isinstance(raw_stats, Sequence) or isinstance(raw_stats, str):
            raise ValueError("out_statistics must be a sequence of statistic definition mappings.")
        out_statistics = []
        for entry in raw_stats:
            if not isinstance(entry, Mapping):
                raise ValueError("Each out_statistics entry must be a mapping.")
            normalized = _statistic_definition(entry)
            stat_type = getattr(StatisticType, normalized["statisticType"].upper())
            out_statistics.append(
                StatisticDefinition(
                    on_statistic_field=normalized["onStatisticField"],
                    statistic_type=stat_type,
                    out_statistic_field_name=normalized.get("outStatisticFieldName", ""),
                )
            )

    raw_group = _first(aggregation, "group_by", "groupBy", "groupByFieldsForStatistics")
    raw_distinct = _first(aggregation, "return_distinct_values", "returnDistinctValues", "distinct")
    raw_count = _first(aggregation, "return_count_only", "returnCountOnly", "count_only")
    return {
        "out_statistics": out_statistics,
        "group_by": _coerce_group_by(raw_group),
        "return_distinct": bool(raw_distinct) if raw_distinct is not None else False,
        "return_count_only": bool(raw_count) if raw_count is not None else False,
    }
