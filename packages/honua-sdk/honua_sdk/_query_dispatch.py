"""Protocol dispatch and page collection shared by the sync and async clients."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

import httpx

from ._bbox import format_bbox
from ._http import merge_request_headers
from ._query import (
    feature_server_extra_params,
    feature_server_service,
    features_from_geojson_page,
    field_list,
    field_text,
    odata_features_from_page,
    odata_layer_id,
    odata_pagination_signals,
    ogc_pagination_signals,
    query_feature_from_feature_server,
    query_feature_from_geojson,
    query_feature_from_mapping,
    query_filter,
    query_page_size,
    stac_items_refusal,
)
from ._row_statistics import RowStatistics
from .errors import HonuaCapabilityNotSupportedError
from .models import DegradedReason, FeatureQuery, FeatureQueryResult, QueryFeature

# Protocols whose ``filter`` slot expects CQL2-text; rejecting silent
# ``where``→CQL forwarding here keeps the legacy dispatcher honest.
_CQL_FILTER_DISPATCH_PROTOCOLS = frozenset(("ogc-features",))
# Protocols that answer a count-only query with the total next to a one-row page.
_COUNTED_PAGE_PROTOCOLS = frozenset(("ogc-features", "odata"))
# Protocols without statistics by group, for which the SDK computes them from every matching row.
_ROW_STATISTICS_PROTOCOLS = frozenset(("ogc-features", "odata"))


def computes_statistics(query: FeatureQuery, normalized_protocol: str) -> bool:
    """Whether the SDK computes the statistics of *query* from the rows that the source returns."""
    return (
        bool(query.out_statistics)
        and not query.return_count_only
        and not query.return_distinct_values
        and normalized_protocol in _ROW_STATISTICS_PROTOCOLS
    )


def validate_query_routing(query: FeatureQuery, normalized_protocol: str) -> None:
    """Reject a query that its protocol cannot answer, except for statistics that the SDK computes."""
    if computes_statistics(query, normalized_protocol):
        query = replace(query, out_statistics=None, group_by=None, return_geometry=True)
    validate_row_stream_routing(query, normalized_protocol)


def validate_row_stream_routing(query: FeatureQuery, normalized_protocol: str) -> None:
    """Reject incompatible Service URLs and silent ``where``→CQL forwarding.

    Mirrors the rule enforced by :func:`honua_sdk._source_query._feature_query_for_source`
    so the legacy :meth:`HonuaClient.query` / :meth:`HonuaClient.iter_query`
    dispatcher does not quietly route a SQL-style ``where`` clause into a
    CQL2-text ``filter`` slot. The dispatcher operates on
    :class:`FeatureQuery`, whose ``filter`` slot is the CQL2-text channel
    (the equivalent of ``Query.cql_filter`` on the canonical facade); we
    require callers to use that slot (or ``Source.query`` with
    ``where_as_cql=True``) instead.

    Statistics that the SDK computes need a complete read, so a call that streams rows refuses them.
    """
    if normalized_protocol != "feature-server":
        if query.service_url is not None:
            raise HonuaCapabilityNotSupportedError(
                "query",
                normalized_protocol,
                source_id=query.source,
                reason="a Service URL addresses GeoServices FeatureServer sources only.",
            )
        _reject_feature_server_options(query, normalized_protocol)
    if normalized_protocol not in _CQL_FILTER_DISPATCH_PROTOCOLS:
        return
    if query.where is not None and query.filter is None:
        raise ValueError(
            "Query.where is a SQL-style filter; pass `cql_filter=...` "
            "(CQL2-text) when targeting OGC Features. To accept "
            "silent forwarding, pass where_as_cql=True explicitly."
        )


def _reject_feature_server_options(query: FeatureQuery, normalized_protocol: str) -> None:
    requested_options = {
        "spatial_filter": query.spatial_filter,
        "out_statistics": query.out_statistics,
        "group_by": query.group_by,
        "return_distinct_values": query.return_distinct_values,
        "return_count_only": query.return_count_only and normalized_protocol not in _COUNTED_PAGE_PROTOCOLS,
        "geometry omission": not query.return_geometry and not query.return_count_only,
        "bbox": normalized_protocol == "odata" and query.bbox is not None,
    }
    if normalized_protocol == "stac" and query_filter(query) is not None:
        raise stac_items_refusal(query.source, "filter")
    unsupported = [name for name, requested in requested_options.items() if requested]
    if unsupported:
        raise HonuaCapabilityNotSupportedError(
            "query",
            normalized_protocol,
            source_id=query.source,
            reason=f"the protocol cannot carry {', '.join(unsupported)}.",
        )


def merge_idempotency_into_headers(
    extra_headers: Mapping[str, str] | None,
    idempotency_key: str | None,
) -> Mapping[str, str] | None:
    """Fold ``idempotency_key`` into ``extra_headers`` for dispatcher fan-out.

    The query / iter_query dispatcher forwards a single ``extra_headers``
    mapping into each protocol's pagination wrapper, so we merge any
    explicit ``idempotency_key`` here. Returns the original mapping
    unchanged (or ``None``) when no key is supplied so we don't
    needlessly copy.
    """
    if idempotency_key is None:
        return extra_headers
    merged: dict[str, str] = dict(extra_headers) if extra_headers else {}
    merged["Idempotency-Key"] = idempotency_key
    return merged


# Protocol-specific kwarg builders for the wrapper iterators


def _feature_server_layer_id(query: FeatureQuery) -> int:
    """FeatureServer layers default to ``0`` when unspecified on the query."""
    return 0 if query.layer_id is None else query.layer_id


def _feature_server_where_text(query: FeatureQuery) -> str:
    """FeatureServer accepts ``where`` (preferred) or ``filter``; default ``1=1``."""
    return query.where if query.where is not None else (query.filter or "1=1")


def feature_server_pages_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``feature_server(...).query_pages(...)`` (dispatcher fan-out).

    Shared by sync and async queries. The positional
    ``layer_id`` is included as ``layer_id=...`` so callers can ``**spread``
    it without an extra positional.
    """
    return {
        "layer_id": _feature_server_layer_id(query),
        "where": _feature_server_where_text(query),
        "out_fields": field_text(query.fields, wildcard="*") or "*",
        "return_geometry": query.return_geometry,
        "page_size": query_page_size(query, 1000),
        "limit": query.limit,
        "extra_params": feature_server_extra_params(query),
        "timeout": timeout,
        "extra_headers": extra_headers,
    }


def feature_server_items_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``feature_server(...).query_items(...)`` (iter_query fan-out)."""
    return feature_server_pages_kwargs(
        query, timeout=timeout, extra_headers=extra_headers
    )


def ogc_features_pages_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``ogc_features().collection(...).items_pages(...)``."""
    extra_params = dict(query.extra_params)
    offset = int(extra_params.pop("offset", None) or 0)
    if offset < 0:
        raise ValueError("offset must be non-negative")
    return {
        "offset": offset,
        "filter": query_filter(query),
        "bbox": query.bbox,
        "properties": field_list(query.fields),
        "page_size": query.page_size,
        "limit": query.limit,
        "extra_params": extra_params,
        "timeout": timeout,
        "extra_headers": extra_headers,
    }


def ogc_features_items_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``ogc_features().collection(...).iter_items(...)``."""
    return ogc_features_pages_kwargs(
        query, timeout=timeout, extra_headers=extra_headers
    )


def _stac_extra_params(query: FeatureQuery) -> dict[str, Any]:
    """Assemble the STAC ``extra_params`` dict from the canonical query slots.

    Caller-supplied values win. The items request refuses the ones that the
    endpoint does not list, such as ``fields``.
    """
    params = dict(query.extra_params)
    if query.bbox is not None:
        params.setdefault("bbox", format_bbox(query.bbox))
    if field_text(query.fields) is not None:
        params.setdefault("fields", field_text(query.fields))
    return params


def stac_pages_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``stac().item_pages(query.source, ...)``."""
    return {
        "extra_params": _stac_extra_params(query),
        "page_size": query.page_size,
        "limit": query.limit,
        "timeout": timeout,
        "extra_headers": extra_headers,
    }


def stac_items_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``stac().iter_items(query.source, ...)``."""
    return stac_pages_kwargs(query, timeout=timeout, extra_headers=extra_headers)


def odata_pages_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``odata().features_pages(...)`` (dispatcher fan-out)."""
    return {
        "layer_id": odata_layer_id(query),
        "filter": query_filter(query),
        "select": field_list(query.fields),
        "page_size": query.page_size,
        "limit": query.limit,
        "extra_params": query.extra_params,
        "timeout": timeout,
        "extra_headers": extra_headers,
    }


def odata_items_kwargs(
    query: FeatureQuery,
    *,
    timeout: float | httpx.Timeout | None,
    extra_headers: Mapping[str, str] | None,
) -> dict[str, Any]:
    """Kwargs for ``odata().iter_features(...)`` (iter_query fan-out)."""
    return odata_pages_kwargs(query, timeout=timeout, extra_headers=extra_headers)


@dataclass
class QueryPages:
    """Share protocol dispatch and response metadata across sync and async walks."""

    query: FeatureQuery
    protocol: str
    features: list[QueryFeature] = field(default_factory=list, init=False)
    pages_seen: int = field(default=0, init=False)
    exceeded: bool = field(default=False, init=False)
    total_count: int | None = field(default=None, init=False)
    spatial_reference: Mapping[str, Any] | None = field(default=None, init=False)
    _rows_received: int = field(default=0, init=False)
    _statistics: RowStatistics | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        if computes_statistics(self.query, self.protocol):
            self._statistics = RowStatistics(self.query, self.protocol)

    def fetch(
        self,
        client: Any,
        *,
        timeout: float | httpx.Timeout | None,
        extra_headers: Mapping[str, str] | None,
    ) -> Any:
        query = self._requested()
        if self.protocol == "feature-server":
            return client.feature_server(feature_server_service(query)).query_pages(
                **feature_server_pages_kwargs(query, timeout=timeout, extra_headers=extra_headers)
            )
        if self.protocol == "ogc-features":
            return client.ogc_features().collection(query.source).items_pages(
                **ogc_features_pages_kwargs(query, timeout=timeout, extra_headers=extra_headers)
            )
        if self.protocol == "stac":
            return client.stac().item_pages(
                query.source, **stac_pages_kwargs(query, timeout=timeout, extra_headers=extra_headers)
            )
        return client.odata().features_pages(
            **odata_pages_kwargs(query, timeout=timeout, extra_headers=extra_headers)
        )

    def _counts_from_page(self) -> bool:
        return self.query.return_count_only and self.protocol in _COUNTED_PAGE_PROTOCOLS

    def _requested(self) -> FeatureQuery:
        """The query to send: a count needs one row, and an OData page states its total only on request."""
        if self._statistics is not None:
            return self._statistics.rows_query()
        query = self.query
        if self._counts_from_page():
            query = replace(query, limit=1, page_size=1)
        if self.protocol == "odata" and query.limit is not None:
            query = replace(query, extra_params={"$count": "true", **query.extra_params})
        return query

    def _read_page(self, page: Any) -> list[QueryFeature]:
        source = self.query.source
        if self.protocol == "feature-server":
            self.spatial_reference = self.spatial_reference or page.spatial_reference
            self.exceeded = bool(page.exceeded_transfer_limit)
            count = page.raw.get("count")
            self.total_count = count if isinstance(count, int) and not isinstance(count, bool) else None
            return [
                query_feature_from_feature_server(feature, source=source, protocol=self.protocol)
                for feature in page.features
            ]
        if self.protocol == "odata":
            rows = odata_features_from_page(page)
            total, linked = odata_pagination_signals(page)
            self._rows_received += len(rows)
            rows_before = int(self.query.extra_params.get("$skip") or 0) + self._rows_received
            if total is not None:
                self.total_count = total
            self.exceeded = linked or (self.total_count is not None and self.total_count > rows_before)
            return [query_feature_from_mapping(item, source=source, protocol=self.protocol) for item in rows]
        if self.protocol == "ogc-features" and isinstance(page.get("coordRefSys"), str):
            self.spatial_reference = self.spatial_reference or {"uri": page["coordRefSys"]}
        self.total_count, self.exceeded = ogc_pagination_signals(page)
        return [
            query_feature_from_geojson(item, source=source, protocol=self.protocol)
            for item in features_from_geojson_page(page)
        ]

    def add(self, page: Any) -> bool:
        """Append one response and signal when the query limit has been reached."""
        self.pages_seen += 1
        items = self._read_page(page)
        if self._counts_from_page():
            return self._take_count()
        if self._statistics is not None:
            self._statistics.add(items)
            return False
        limit = self.query.limit
        if limit is not None:
            wanted = max(0, limit - len(self.features))
            self.exceeded = self.exceeded or len(items) > wanted
            items = items[:wanted]
        self.features.extend(items)
        return limit is not None and len(self.features) >= limit

    def _take_count(self) -> bool:
        if self.total_count is None:
            raise HonuaCapabilityNotSupportedError(
                "query", self.protocol, source_id=self.query.source, reason="the server stated no total."
            )
        self.exceeded = False
        return True

    def result(self) -> FeatureQueryResult:
        rows = FeatureQueryResult(
            features=tuple(self.features),
            protocol=self.protocol,
            source=self.query.source,
            query=self.query,
            exceeded_transfer_limit=self.exceeded,
            total_count=self.total_count,
            pages_seen=self.pages_seen,
            spatial_reference=self.spatial_reference,
        )
        return rows if self._statistics is None else self._grouped(rows, self._statistics)

    def _grouped(self, rows: FeatureQueryResult, row_statistics: RowStatistics) -> FeatureQueryResult:
        """Replace the rows that were read by the groups that the SDK computed from them."""
        groups, left_out = row_statistics.groups()
        reason = f"The SDK computed the statistics from {row_statistics.rows_read} rows, because the protocol has none."
        return replace(
            rows,
            features=tuple(groups),
            exceeded_transfer_limit=left_out,
            total_count=None,
            spatial_reference=None,
            degraded=(DegradedReason("queryAggregate", self.protocol, self.query.source, reason),),
        )


__all__ = [
    "QueryPages",
    "computes_statistics",
    "feature_server_items_kwargs",
    "feature_server_pages_kwargs",
    "merge_idempotency_into_headers",
    "merge_request_headers",
    "odata_items_kwargs",
    "odata_pages_kwargs",
    "ogc_features_items_kwargs",
    "ogc_features_pages_kwargs",
    "stac_items_kwargs",
    "stac_pages_kwargs",
    "validate_query_routing",
    "validate_row_stream_routing",
]
