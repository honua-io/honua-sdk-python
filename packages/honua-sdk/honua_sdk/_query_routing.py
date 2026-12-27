"""Which queries a protocol can answer."""

from __future__ import annotations

from dataclasses import replace

from ._query import query_filter, stac_items_refusal
from .errors import HonuaCapabilityNotSupportedError
from .models import FeatureQuery

# Protocols whose ``filter`` slot expects CQL2-text; rejecting silent
# ``where``→CQL forwarding here keeps the legacy dispatcher honest.
_CQL_FILTER_DISPATCH_PROTOCOLS = frozenset(("ogc-features",))
# Protocols that answer a count-only query with the total next to a one-row page.
COUNTED_PAGE_PROTOCOLS = frozenset(("ogc-features", "odata"))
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
        "return_count_only": query.return_count_only and normalized_protocol not in COUNTED_PAGE_PROTOCOLS,
        "include_geometry=False (leave include_geometry=True or omit it)": (
            not query.return_geometry and not query.return_count_only
        ),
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


__all__ = ["COUNTED_PAGE_PROTOCOLS", "computes_statistics", "validate_query_routing", "validate_row_stream_routing"]
