"""Protocol dispatch and page collection shared by the sync and async clients."""

from __future__ import annotations

import warnings
from collections.abc import Mapping
from dataclasses import dataclass, field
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
)
from .errors import HonuaCapabilityNotSupportedError
from .models import FeatureQuery, FeatureQueryResult, QueryFeature

# Protocols whose ``filter`` slot expects CQL2-text; rejecting silent
# ``where``→CQL forwarding here keeps the legacy dispatcher honest.
_CQL_FILTER_DISPATCH_PROTOCOLS = frozenset(("ogc-features", "stac"))


def validate_query_routing(query: FeatureQuery, normalized_protocol: str) -> None:
    """Reject incompatible Service URLs and silent ``where``→CQL forwarding.

    Mirrors the rule enforced by :func:`honua_sdk._source_query._feature_query_for_source`
    so the legacy :meth:`HonuaClient.query` / :meth:`HonuaClient.iter_query`
    dispatcher does not quietly route a SQL-style ``where`` clause into a
    CQL2-text ``filter`` slot. The dispatcher operates on
    :class:`FeatureQuery`, whose ``filter`` slot is the CQL2-text channel
    (the equivalent of ``Query.cql_filter`` on the canonical facade); we
    require callers to use that slot (or ``Source.query`` with
    ``where_as_cql=True``) instead.
    """
    if normalized_protocol != "feature-server":
        if query.service_url is not None:
            raise ValueError("A Service URL is supported only for FeatureServer queries.")
        _reject_feature_server_options(query, normalized_protocol)
    if normalized_protocol not in _CQL_FILTER_DISPATCH_PROTOCOLS:
        return
    if query.where is not None and query.filter is None:
        raise ValueError(
            "Query.where is a SQL-style filter; pass `cql_filter=...` "
            "(CQL2-text) when targeting OGC Features or STAC. To accept "
            "silent forwarding, pass where_as_cql=True explicitly."
        )


def _reject_feature_server_options(query: FeatureQuery, normalized_protocol: str) -> None:
    requested_options = {
        "spatial_filter": query.spatial_filter,
        "out_statistics": query.out_statistics,
        "group_by": query.group_by,
        "return_distinct_values": query.return_distinct_values,
        "return_count_only": query.return_count_only,
        "geometry omission": not query.return_geometry,
        "bbox": normalized_protocol == "odata" and query.bbox is not None,
    }
    unsupported = [name for name, requested in requested_options.items() if requested]
    if unsupported:
        raise HonuaCapabilityNotSupportedError(
            "query",
            normalized_protocol,
            source_id=query.source,
            reason=f"the protocol cannot carry {', '.join(unsupported)}.",
        )


def warn_if_truncated(query: FeatureQuery, *, exceeded: bool, pages_seen: int) -> None:
    """Warn when a bounded page walk stopped with more features still available.

    A million-feature iterate that silently halts at the page cap is a footgun.
    When ``query.max_pages`` is a finite cap, the walk reached it
    (``pages_seen >= max_pages``), and the server still advertises more
    (``exceeded`` is its ``exceededTransferLimit`` / next-link signal), we emit
    a :class:`ResourceWarning` so the truncation is visible. Pass
    ``max_pages=None`` for an unbounded walk to suppress the cap entirely; a
    ``limit`` (the caller's own ceiling) also suppresses it.
    """
    if query.limit is not None:
        return
    max_pages = query.max_pages
    if not exceeded or max_pages is None or pages_seen < max_pages:
        return
    warnings.warn(
        f"Query stopped after the max_pages={max_pages} cap with more features "
        "still available on the server (exceededTransferLimit). Increase "
        "max_pages, set max_pages=None for an unbounded walk, or pass a limit "
        "to acknowledge the truncation.",
        ResourceWarning,
        stacklevel=4,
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
        # ``query.max_pages`` is passed through verbatim: ``None`` means
        # *unbounded* (walk every page the server advertises) rather than the
        # old silent 100-page cap. The canonical ``query``/``iter_query`` and
        # ``Source`` methods default the cap to 100 at their own signatures, so
        # ``None`` here only ever arrives when a caller explicitly opted in.
        "max_pages": query.max_pages,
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
        "max_pages": query.max_pages,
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

    STAC's search endpoint encodes ``bbox`` / ``filter`` / ``fields`` as
    query-string params rather than dedicated kwargs on the iterator, so
    we splice them into ``extra_params`` (preserving any caller-supplied
    values via ``setdefault``).
    """
    params = dict(query.extra_params)
    if query.bbox is not None:
        params.setdefault("bbox", format_bbox(query.bbox))
    if query_filter(query) is not None:
        params.setdefault("filter", query_filter(query))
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
        "max_pages": query.max_pages,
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
        "max_pages": query.max_pages,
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

    def fetch(
        self,
        client: Any,
        *,
        timeout: float | httpx.Timeout | None,
        extra_headers: Mapping[str, str] | None,
    ) -> Any:
        query = self.query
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
            self.total_count, self.exceeded = odata_pagination_signals(page)
            return [
                query_feature_from_mapping(item, source=source, protocol=self.protocol)
                for item in odata_features_from_page(page)
            ]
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
        limit = self.query.limit
        if limit is not None:
            items = items[:max(0, limit - len(self.features))]
        self.features.extend(items)
        return limit is not None and len(self.features) >= limit

    def result(self) -> FeatureQueryResult:
        warn_if_truncated(self.query, exceeded=self.exceeded, pages_seen=self.pages_seen)
        return FeatureQueryResult(
            features=tuple(self.features),
            protocol=self.protocol,
            source=self.query.source,
            query=self.query,
            exceeded_transfer_limit=self.exceeded,
            total_count=self.total_count,
            pages_seen=self.pages_seen,
            spatial_reference=self.spatial_reference,
        )


__all__ = [
    "QueryPages",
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
    "warn_if_truncated",
]
