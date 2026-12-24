"""Shared feature query helpers."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from ._bbox import parse_bbox
from ._feature_reference import UNKNOWN_REFERENCE, geojson_reference
from ._geoservices_query import spatial_filter_params, statistics_params
from ._responses import required_rows
from ._result_crs import _is_crs84, geojson_2008_reference
from .errors import HonuaCapabilityNotSupportedError
from .models import Feature, FeatureQuery, QueryFeature, QueryProtocol, ServiceAddress, normalize_protocol
from .models._features import _GeoServicesAttributes
from .models._sources import _service_reference

_CRS_PARAMS = ("outSR", "crs")


def resolve_feature_query(
    source: str | FeatureQuery,
    *,
    protocol: QueryProtocol | None = None,
    layer_id: int | None = None,
    where: str | None = None,
    filter: str | None = None,
    bbox: str | Sequence[int | float] | None = None,
    spatial_filter: Mapping[str, Any] | None = None,
    fields: str | Sequence[str] | None = None,
    return_geometry: bool | None = None,
    out_statistics: Sequence[Mapping[str, Any]] | None = None,
    group_by: str | Sequence[str] | None = None,
    return_distinct_values: bool | None = None,
    return_count_only: bool | None = None,
    page_size: int | None = None,
    limit: int | None = None,
    extra_params: Mapping[str, Any] | None = None,
) -> FeatureQuery:
    if isinstance(source, FeatureQuery):
        merged_extra_params = dict(source.extra_params)
        if extra_params:
            merged_extra_params.update(extra_params)
        return replace(
            source,
            protocol=protocol if protocol is not None else source.protocol,
            layer_id=layer_id if layer_id is not None else source.layer_id,
            where=where if where is not None else source.where,
            filter=filter if filter is not None else source.filter,
            bbox=bbox if bbox is not None else source.bbox,
            spatial_filter=spatial_filter if spatial_filter is not None else source.spatial_filter,
            fields=fields if fields is not None else source.fields,
            return_geometry=return_geometry if return_geometry is not None else source.return_geometry,
            out_statistics=out_statistics if out_statistics is not None else source.out_statistics,
            group_by=group_by if group_by is not None else source.group_by,
            return_distinct_values=(
                return_distinct_values if return_distinct_values is not None else source.return_distinct_values
            ),
            return_count_only=(
                return_count_only if return_count_only is not None else source.return_count_only
            ),
            page_size=page_size if page_size is not None else source.page_size,
            limit=limit if limit is not None else source.limit,
            extra_params=merged_extra_params,
        )

    effective_protocol = protocol or "feature-server"
    effective_layer_id = layer_id
    if effective_layer_id is None and normalize_query_protocol(effective_protocol) == "feature-server":  # type: ignore[arg-type]
        effective_layer_id = 0

    return FeatureQuery(
        source=str(source),
        protocol=effective_protocol,
        layer_id=effective_layer_id,
        where=where,
        filter=filter,
        bbox=bbox,
        spatial_filter=spatial_filter,
        fields=fields,
        return_geometry=True if return_geometry is None else return_geometry,
        out_statistics=out_statistics,
        group_by=group_by,
        return_distinct_values=bool(return_distinct_values),
        return_count_only=bool(return_count_only),
        page_size=page_size,
        limit=limit,
        extra_params=dict(extra_params or {}),
    )


def feature_server_service(query: FeatureQuery) -> str | ServiceAddress:
    return _service_reference(query.source, query.service_url, query.protocol)


def normalize_query_protocol(value: QueryProtocol) -> str:
    normalized = normalize_protocol(value)
    aliases = {
        "geoservices-feature-service": "feature-server",
        "ogc-features": "ogc-features",
        "stac": "stac",
        "odata": "odata",
    }
    try:
        return aliases[normalized]
    except KeyError as exc:
        raise ValueError(
            "Unsupported query protocol. Expected one of: geoservices-feature-service, ogc-features, stac, odata."
        ) from exc


def field_list(value: str | Sequence[str] | None, *, wildcard: str | None = None) -> str | list[str] | None:
    if value is None:
        return wildcard
    if isinstance(value, str):
        if value == "*" and wildcard is None:
            return None
        return value
    values = [str(item) for item in value]
    if values == ["*"] and wildcard is None:
        return None
    return values


def field_text(value: str | Sequence[str] | None, *, wildcard: str | None = None) -> str | None:
    fields = field_list(value, wildcard=wildcard)
    if fields is None:
        return None
    if isinstance(fields, str):
        return fields
    return ",".join(fields)


def require_one_spatial_filter(bbox: object, spatial_filter: object) -> None:
    """Refuse two spatial filters, as a query request holds only one geometry."""
    if bbox is not None and spatial_filter is not None:
        raise ValueError("Pass either bbox or spatial_filter, not both.")


def feature_server_extra_params(query: FeatureQuery) -> dict[str, Any]:
    params = dict(query.extra_params)
    require_one_spatial_filter(query.bbox, query.spatial_filter)
    if query.spatial_filter is not None:
        for key, value in spatial_filter_params(query.spatial_filter).items():
            params.setdefault(key, value)
    elif query.bbox is not None:
        bbox = tuple(float(value) for value in parse_bbox(query.bbox))
        if len(bbox) == 6:
            xmin, ymin, zmin, xmax, ymax, zmax = bbox
            envelope: dict[str, Any] = {
                "xmin": xmin,
                "ymin": ymin,
                "xmax": xmax,
                "ymax": ymax,
                "zmin": zmin,
                "zmax": zmax,
                "spatialReference": {"wkid": 4326},
            }
        else:
            xmin, ymin, xmax, ymax = bbox
            envelope = {
                "xmin": xmin,
                "ymin": ymin,
                "xmax": xmax,
                "ymax": ymax,
                "spatialReference": {"wkid": 4326},
            }
        params.setdefault(
            "geometry",
            json.dumps(envelope, separators=(",", ":")),
        )
        params.setdefault("geometryType", "esriGeometryEnvelope")
        params.setdefault("spatialRel", "esriSpatialRelIntersects")
        params.setdefault("inSR", 4326)

    for key, value in statistics_params(
        out_statistics=query.out_statistics,
        group_by=query.group_by,
        return_distinct_values=query.return_distinct_values,
        return_count_only=query.return_count_only,
    ).items():
        params.setdefault(key, value)
    return params


def odata_layer_id(query: FeatureQuery) -> int | None:
    if query.layer_id is not None:
        return query.layer_id
    try:
        return int(query.source)
    except ValueError:
        return None


def query_filter(query: FeatureQuery) -> str | None:
    return query.filter if query.filter is not None else query.where


def stac_items_refusal(source_id: str | None, unlisted: str) -> HonuaCapabilityNotSupportedError:
    """Return the error for an *unlisted* option that STAC collection items do not accept."""
    reason = f"collection items accept no {unlisted}; use stac().search_items(...)."
    return HonuaCapabilityNotSupportedError("query", "stac", source_id=source_id, reason=reason)


def query_page_size(query: FeatureQuery, default: int) -> int:
    return default if query.page_size is None else query.page_size


def asks_for_another_crs(params: Mapping[str, Any]) -> bool:
    """Whether the parameters of a query name a CRS for the reply, other than the default of GeoJSON."""
    return any(params.get(name) and not _is_crs84(str(params[name])) for name in _CRS_PARAMS)


def with_known_reference(feature: QueryFeature, query: FeatureQuery) -> QueryFeature:
    """Mark the system of *feature* as unknown when *query* asks for a CRS and the response states none."""
    if feature.spatial_reference or not asks_for_another_crs(query.extra_params):
        return feature
    return replace(feature, spatial_reference=UNKNOWN_REFERENCE)


def query_feature_from_feature_server(feature: Feature, *, source: str, protocol: str) -> QueryFeature:
    geometry: dict[str, Any] | None = None
    if feature.geometry is not None:
        geometry = dict(feature.geometry)
        if feature.has_z and "hasZ" not in geometry:
            geometry["hasZ"] = True
        if feature.has_m and "hasM" not in geometry:
            geometry["hasM"] = True
    properties = _GeoServicesAttributes(feature.attributes)
    properties.object_id_field = feature.object_id_field or "OBJECTID"
    return QueryFeature(
        id=feature.object_id,
        properties=properties,
        geometry=geometry,
        protocol=protocol,
        source=source,
        raw=dict(feature.raw),
        spatial_reference=feature.spatial_reference,
    )


def query_feature_from_geojson(feature: Mapping[str, Any], *, source: str, protocol: str) -> QueryFeature:
    properties = feature.get("properties")
    geometry = feature.get("geometry")
    return QueryFeature(
        id=_first_present(feature, "id", "ID", "objectid", "objectId", "ObjectId"),
        properties=dict(properties) if isinstance(properties, Mapping) else {},
        geometry=dict(geometry) if isinstance(geometry, Mapping) else None,
        protocol=protocol,
        source=source,
        raw=dict(feature),
        spatial_reference=geojson_reference(feature),
    )


def query_feature_from_mapping(feature: Mapping[str, Any], *, source: str, protocol: str) -> QueryFeature:
    properties = dict(feature)
    geometry = _first_present(feature, "geometry", "Geometry", "shape", "Shape")
    for key in ("geometry", "Geometry", "shape", "Shape"):
        properties.pop(key, None)
    return QueryFeature(
        id=_first_present(feature, "id", "ID", "objectid", "objectId", "ObjectId"),
        properties=properties,
        geometry=dict(geometry) if isinstance(geometry, Mapping) else None,
        protocol=protocol,
        source=source,
        raw=dict(feature),
        spatial_reference=geojson_2008_reference(geometry) if isinstance(geometry, Mapping) else None,
    )


def _first_present(payload: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        value = payload.get(key)
        if value is not None:
            return value
    return None


def _coerce_total_count(raw_total: Any) -> int | None:
    """Coerce a server-reported total (``numberMatched``/``@odata.count``).

    Accepts a JSON integer, a whole-valued JSON float (e.g. ``1000.0`` — some
    servers emit totals as floats), or a digit string. ``bool`` is rejected
    (``True``/``False`` are not meaningful counts even though ``bool`` is an
    ``int`` subclass). Anything else yields ``None``.
    """
    if isinstance(raw_total, bool):
        return None
    if isinstance(raw_total, int):
        return raw_total
    if isinstance(raw_total, float):
        if raw_total.is_integer():
            return int(raw_total)
        return None
    if isinstance(raw_total, str) and raw_total.isdigit():
        return int(raw_total)
    return None


def ogc_pagination_signals(page: Mapping[str, Any] | None) -> tuple[int | None, bool]:
    """Extract ``(total_count, exceeded_transfer_limit)`` from an OGC/STAC page.

    OGC API - Features and STAC both expose ``numberMatched`` (the server's
    estimated total) and a ``links`` array. When a ``rel="next"`` link is
    present on the last page walked the caller is paginating against an
    incomplete result — that's our ``exceeded_transfer_limit`` signal for
    these protocols.
    """
    if page is None:
        return None, False
    raw_total = page.get("numberMatched") if isinstance(page, Mapping) else None
    total_count = _coerce_total_count(raw_total)
    exceeded = _has_next_link(page)
    return total_count, exceeded


def odata_pagination_signals(page: Mapping[str, Any] | None) -> tuple[int | None, bool]:
    """Extract ``(total_count, exceeded_transfer_limit)`` from an OData page.

    OData surfaces totals via ``@odata.count`` and pagination via
    ``@odata.nextLink``.
    """
    if page is None:
        return None, False
    raw_total = page.get("@odata.count") if isinstance(page, Mapping) else None
    total_count = _coerce_total_count(raw_total)
    exceeded = bool(page.get("@odata.nextLink")) if isinstance(page, Mapping) else False
    return total_count, exceeded


def odata_features_from_page(page: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Extract the ``value`` array from an OData page payload."""
    return [item for item in required_rows(page, "value") if isinstance(item, Mapping)]


def features_from_geojson_page(page: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """Extract a list of GeoJSON-shaped features from a FeatureCollection page."""
    return [item for item in required_rows(page, "features") if isinstance(item, Mapping)]


def _has_next_link(payload: Mapping[str, Any]) -> bool:
    links = payload.get("links") if isinstance(payload, Mapping) else None
    if not isinstance(links, list):
        return False
    return any(
        isinstance(link, Mapping) and str(link.get("rel", "")).lower() == "next"
        for link in links
    )
