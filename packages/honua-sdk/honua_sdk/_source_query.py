"""Pure conversion between canonical Source queries and HTTP protocol models."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ._grpc_calls import GrpcCallOptions
from ._query import stac_items_refusal
from ._result_crs import _ogc_crs_uri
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


def split_grpc_call(
    query: Query | Mapping[str, Any] | None,
    options: Mapping[str, Any],
) -> tuple[Query, GrpcCallOptions]:
    """Separate the query of a call from the options that a gRPC call takes."""
    query_model, timeout, extra_headers, idempotency_key = _split_query_call(query, options)
    return query_model, GrpcCallOptions.for_read(timeout, extra_headers, idempotency_key)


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
            key: updates.pop(key) for key in ("limit", "offset", "page_size") if key in updates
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
_CQL_FILTER_PROTOCOLS = frozenset(("ogc-features",))


def _protocol_filters(protocol: str, query: Query) -> tuple[str | None, str | None]:
    """Select exactly one predicate channel, preserving explicit CQL precedence."""
    if protocol == "stac" and (query.where is not None or query.cql_filter is not None):
        raise stac_items_refusal(None, "filter")
    if protocol not in _CQL_FILTER_PROTOCOLS:
        if query.cql_filter is not None:
            raise HonuaCapabilityNotSupportedError(
                "query", protocol, reason="cql_filter is only valid for CQL-based protocols"
            )
        if protocol == "odata":
            return _odata_condition(query), None
        return (query.where if protocol in _SQL_WHERE_PROTOCOLS else None), None
    if query.cql_filter is not None:
        return None, query.cql_filter
    if query.where is not None and not query.where_as_cql:
        raise ValueError(
            "Query.where is a SQL-style filter; pass `cql_filter=...` "
            "(CQL2-text) when targeting OGC Features. To accept "
            "silent forwarding, pass where_as_cql=True explicitly."
        )
    return None, query.where


def _odata_condition(query: Query) -> str | None:
    """Return the filter of *query*, with its ids as a condition on the key of a Layer's rows."""
    if not query.ids:
        return query.where
    selection = f"ObjectId in ({','.join(str(item) for item in query.ids)})"
    return f"({query.where}) and {selection}" if query.where else selection


def _feature_query_for_source(descriptor: SourceDescriptor, query: Query) -> FeatureQuery:
    """Build the HTTP dispatch model for a canonical Source query."""
    protocol = descriptor.protocol
    if protocol not in _NORMALIZED_QUERY_PROTOCOLS:
        raise HonuaCapabilityNotSupportedError(
            "query",
            protocol,
            source_id=descriptor.id,
            reason=(
                "Normalized Source.query is currently implemented for "
                "FeatureServer, OGC Features, STAC, OData, and gRPC."
            ),
        )

    where_value, filter_value = _protocol_filters(protocol, query)
    out_statistics, group_by, return_distinct, return_count_only = _aggregation_fields(query)

    return FeatureQuery(
        source=_query_source(descriptor),
        service_url=descriptor.locator.url,
        protocol=protocol,
        layer_id=_query_layer_id(descriptor),
        where=where_value,
        filter=filter_value,
        bbox=query.bbox,
        spatial_filter=query.spatial_filter,
        fields=query.fields,
        return_geometry=query.include_geometry,
        out_statistics=out_statistics,
        group_by=group_by,
        return_distinct_values=return_distinct,
        return_count_only=return_count_only,
        page_size=query.page_size,
        limit=query.limit,
        extra_params=_extra_params_for_query(protocol, query),
    )


def _aggregation_fields(
    query: Query,
) -> tuple[Sequence[Mapping[str, Any]] | None, str | Sequence[str] | None, bool, bool]:
    """Return the statistics, grouping, distinct and count-only slots of :attr:`Query.aggregation`."""
    aggregation = query.aggregation or {}
    out_statistics = _first_present_value(aggregation, "out_statistics", "outStatistics", "statistics")
    group_by = _first_present_value(aggregation, "group_by", "groupBy", "groupByFieldsForStatistics")
    return_distinct = bool(
        _first_present_value(aggregation, "return_distinct_values", "returnDistinctValues", "distinct") or False
    )
    return_count_only = bool(
        _first_present_value(aggregation, "return_count_only", "returnCountOnly", "count_only") or False
    )
    return out_statistics, group_by, return_distinct, return_count_only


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
    out_statistics, *_ = _aggregation_fields(query)
    return Result(
        features=normalized_features,
        aggregate_rows=tuple(dict(feature.properties) for feature in normalized_features) if out_statistics else (),
        exceeded_transfer_limit=bool(legacy_result.exceeded_transfer_limit),
        total_count=0 if selects_no_ids(query) else legacy_result.total_count,
        degraded=tuple(replace(reason, source_id=descriptor.id) for reason in legacy_result.degraded),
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


def _crs_param(protocol: str, crs: int | str) -> dict[str, int | str]:
    if protocol == "geoservices-feature-service":
        return {"outSR": crs}
    if protocol == "ogc-features":
        return {"crs": _ogc_crs_uri(crs)}
    raise HonuaCapabilityNotSupportedError(
        "query",
        protocol,
        reason="an output crs is supported on GeoServices FeatureServer, OGC API Features and gRPC sources, "
        "and over OData when it is the one that the Layer is stored in.",
    )


def _extra_params_for_query(protocol: str, query: Query) -> dict[str, Any]:
    params = dict(query.extra_params)
    if query.offset is not None:
        if protocol == "geoservices-feature-service":
            params.setdefault("resultOffset", query.offset)
        elif protocol == "odata":
            params.setdefault("$skip", query.offset)
        else:
            params.setdefault("offset", query.offset)
    if query.crs is not None and protocol != "odata":
        params = {**_crs_param(protocol, query.crs), **params}
    if query.ids and protocol != "odata":
        if protocol != "geoservices-feature-service":
            raise HonuaCapabilityNotSupportedError(
                "query",
                protocol,
                reason="ids filtering is supported on GeoServices FeatureServer, OData and gRPC sources.",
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
