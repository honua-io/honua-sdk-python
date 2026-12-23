"""Pure conversion between canonical Source queries and HTTP protocol models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from .errors import HonuaCapabilityNotSupportedError
from .models import FeatureQuery, FeatureQueryResult, Query, QueryFeature, Result, SourceDescriptor

if TYPE_CHECKING:
    import httpx

_NORMALIZED_QUERY_PROTOCOLS = frozenset(("geoservices-feature-service", "ogc-features", "stac", "odata", "grpc"))


def _split_query_call(
    query: Query | Mapping[str, Any] | None,
    options: Mapping[str, Any],
) -> tuple[Query, float | httpx.Timeout | None, Mapping[str, str] | None, str | None]:
    kw: dict[str, Any] = dict(options)
    timeout: float | httpx.Timeout | None = kw.pop("timeout", None)
    extra_headers: Mapping[str, str] | None = kw.pop("extra_headers", None)
    idempotency_key: str | None = kw.pop("idempotency_key", None)
    return _coerce_query(query, **kw), timeout, extra_headers, idempotency_key


_QUERY_OPTION_KEYS = frozenset(
    {
        "where",
        "fields",
        "include_geometry",
        "crs",
        "ids",
        "order_by",
        "bbox",
        "spatial_filter",
        "limit",
        "offset",
        "page_size",
        "max_pages",
        "cql_filter",
        "where_as_cql",
        "extra_params",
    }
)


def _coerce_query(
    value: Query | Mapping[str, Any] | None,
    **options: Any,
) -> Query:
    unexpected = sorted(set(options) - _QUERY_OPTION_KEYS)
    if unexpected:
        raise TypeError(f"_coerce_query() got an unexpected keyword argument {unexpected[0]!r}")
    if value is None:
        query = Query()
    elif isinstance(value, Query):
        query = value
    elif isinstance(value, Mapping):
        query = Query.from_dict(value)
    else:
        raise TypeError("query must be a Query, mapping, or None.")

    updates = {key: kw_value for key, kw_value in options.items() if kw_value is not None}
    if updates:
        pagination_updates = {
            key: updates.pop(key) for key in ("limit", "offset", "page_size", "max_pages") if key in updates
        }
        query = replace(query, pagination=replace(query.pagination, **pagination_updates), **updates)
    if selects_no_ids(query):
        # Every transport answers a zero-row limit without sending a request.
        query = replace(query, pagination=replace(query.pagination, limit=0))
    return query


def selects_no_ids(query: Query) -> bool:
    """Whether *query* names an empty set of ids, which matches no rows. ``None`` means no id filter."""
    return query.ids is not None and not query.ids


#: Protocols whose native filter syntax is SQL-style and consumed via the
#: ``where`` field of :class:`~honua_sdk.models.FeatureQuery`.
_SQL_WHERE_PROTOCOLS = frozenset(("geoservices-feature-service", "odata"))
#: Protocols whose native filter syntax is OGC CQL-style and consumed via the
#: ``filter`` field of :class:`~honua_sdk.models.FeatureQuery`.
_CQL_FILTER_PROTOCOLS = frozenset(("ogc-features", "stac"))


def _protocol_filters(protocol: str, query: Query) -> tuple[str | None, str | None]:
    """Select exactly one predicate channel, preserving explicit CQL precedence."""
    if protocol not in _CQL_FILTER_PROTOCOLS:
        if query.cql_filter is not None:
            raise ValueError("cql_filter is only valid for CQL-based protocols")
        return (query.where if protocol in _SQL_WHERE_PROTOCOLS else None), None
    if query.cql_filter is not None:
        return None, query.cql_filter
    if query.where is not None and not query.where_as_cql:
        raise ValueError(
            "Query.where is a SQL-style filter; pass `cql_filter=...` "
            "(CQL2-text) when targeting OGC Features or STAC. To accept "
            "silent forwarding, pass where_as_cql=True explicitly."
        )
    return None, query.where


def _feature_query_for_source(descriptor: SourceDescriptor, query: Query) -> FeatureQuery:
    """Build the HTTP dispatch model for a canonical Source query."""
    protocol = descriptor.protocol
    if protocol not in _NORMALIZED_QUERY_PROTOCOLS:
        raise HonuaCapabilityNotSupportedError(
            "query",
            protocol,
            source_id=descriptor.id,
            reason="Normalized Source.query is currently implemented for FeatureServer, OGC Features, STAC, and OData.",
        )

    where_value, filter_value = _protocol_filters(protocol, query)
    spatial_filter, out_statistics, group_by, return_distinct, return_count_only = _analytic_fields_for_query(
        protocol, query
    )

    return FeatureQuery(
        source=_query_source(descriptor),
        service_url=descriptor.locator.url,
        protocol=protocol,
        layer_id=_query_layer_id(descriptor),
        where=where_value,
        filter=filter_value,
        bbox=query.bbox,
        spatial_filter=spatial_filter,
        fields=query.fields,
        return_geometry=query.include_geometry,
        out_statistics=out_statistics,
        group_by=group_by,
        return_distinct_values=return_distinct,
        return_count_only=return_count_only,
        page_size=query.page_size,
        limit=query.limit,
        # Match the HTTP facade default when no cap was specified.
        max_pages=100 if query.max_pages is None else query.max_pages,
        extra_params=_extra_params_for_query(protocol, query),
    )


#: The canonical query protocol whose REST surface supports arbitrary-geometry
#: spatial filters and server-side statistics/aggregation (GeoServices).
_ANALYTIC_PROTOCOL = "geoservices-feature-service"


def _analytic_fields_for_query(
    protocol: str, query: Query
) -> tuple[Mapping[str, Any] | None, Sequence[Mapping[str, Any]] | None, str | Sequence[str] | None, bool, bool]:
    """Resolve the FeatureServer spatial-filter + statistics slots from a ``Query``.

    Reads :attr:`Query.spatial_filter` and the protocol-neutral
    :attr:`Query.aggregation` mapping (``out_statistics`` / ``group_by`` /
    ``return_distinct_values`` / ``return_count_only``) and returns them as the
    typed :class:`FeatureQuery` slots. Both are GeoServices-only request shapes,
    so a non-FeatureServer source that supplies either raises
    :class:`ValueError` rather than silently dropping the predicate.
    """
    aggregation = query.aggregation or {}
    out_statistics = _first_present_value(aggregation, "out_statistics", "outStatistics", "statistics")
    group_by = _first_present_value(aggregation, "group_by", "groupBy", "groupByFieldsForStatistics")
    return_distinct = bool(
        _first_present_value(aggregation, "return_distinct_values", "returnDistinctValues", "distinct") or False
    )
    return_count_only = bool(
        _first_present_value(aggregation, "return_count_only", "returnCountOnly", "count_only") or False
    )

    has_analytics = bool(query.spatial_filter or out_statistics or group_by or return_distinct or return_count_only)
    if has_analytics and protocol != _ANALYTIC_PROTOCOL:
        raise ValueError(
            "spatial_filter and aggregation/statistics are only supported on the "
            "GeoServices FeatureServer protocol; express spatial/analytic "
            f"predicates natively for protocol {protocol!r}."
        )

    return query.spatial_filter, out_statistics, group_by, return_distinct, return_count_only


def _first_present_value(mapping: Mapping[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _result_from_legacy(
    legacy_result: FeatureQueryResult,
    descriptor: SourceDescriptor,
    query: Query,
) -> Result[QueryFeature]:
    """Translate a :class:`FeatureQueryResult` into the canonical :class:`Result`.

    Pagination fidelity: ``exceeded_transfer_limit`` and ``total_count`` are
    sourced from the underlying ``FeatureQueryResult`` (which captures
    protocol-specific signals such as FeatureServer's
    ``exceededTransferLimit``, OGC/STAC's ``numberMatched`` and next-link,
    and OData's ``@odata.count`` / ``@odata.nextLink``) rather than being
    silently fabricated from ``len(features)``.
    """
    normalized_features = tuple(
        replace(feature, protocol=descriptor.protocol, source=descriptor.id) for feature in legacy_result.features
    )
    return Result(
        features=normalized_features,
        exceeded_transfer_limit=bool(legacy_result.exceeded_transfer_limit),
        total_count=0 if selects_no_ids(query) else legacy_result.total_count,
        protocol=descriptor.protocol,
        source_id=descriptor.id,
        query=query,
        raw={"spatialReference": legacy_result.spatial_reference} if legacy_result.spatial_reference else {},
        raw_legacy=legacy_result,
    )


def _query_source(descriptor: SourceDescriptor) -> str:
    locator = descriptor.locator
    if descriptor.protocol == "geoservices-feature-service":
        return locator.service_id or descriptor.id
    if descriptor.protocol in {"ogc-features", "stac"}:
        return locator.collection_id or descriptor.id
    if descriptor.protocol == "odata":
        if locator.layer_id is not None:
            return str(locator.layer_id)
        return locator.entity_set or descriptor.id
    return descriptor.id


def _query_layer_id(descriptor: SourceDescriptor) -> int | None:
    if descriptor.protocol in {"geoservices-feature-service", "odata"}:
        return descriptor.locator.layer_id
    return None


def _extra_params_for_query(protocol: str, query: Query) -> dict[str, Any]:
    params = dict(query.extra_params)
    if query.offset is not None:
        if protocol == "geoservices-feature-service":
            params.setdefault("resultOffset", query.offset)
        elif protocol == "odata":
            params.setdefault("$skip", query.offset)
        else:
            params.setdefault("offset", query.offset)
    if query.crs is not None and protocol == "geoservices-feature-service":
        params.setdefault("outSR", query.crs)
    if query.ids is not None:
        if protocol != "geoservices-feature-service":
            raise HonuaCapabilityNotSupportedError(
                "query",
                protocol,
                reason="ids filtering is supported on GeoServices FeatureServer and gRPC sources.",
            )
        params.setdefault("objectIds", ",".join(str(item) for item in query.ids))
    if query.order_by is not None:
        value = _csv(query.order_by)
        if protocol == "geoservices-feature-service":
            params.setdefault("orderByFields", value)
        elif protocol == "odata":
            params.setdefault("$orderby", value)
        else:
            params.setdefault("sortby", value)
    return params


def _csv(value: str | Sequence[str]) -> str:
    if isinstance(value, str):
        return value
    return ",".join(str(item) for item in value)
