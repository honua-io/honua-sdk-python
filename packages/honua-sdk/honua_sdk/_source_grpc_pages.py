"""Normalize native gRPC responses and apply one row limit to every consumer."""

from __future__ import annotations

from collections.abc import Hashable, Iterator, Mapping, Sequence
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from ._grpc_calls import GrpcAttempts
from ._page_walk import PagePosition, PageReading, PageWindow, row_key_set
from ._result_crs import UNKNOWN_REFERENCE
from ._source_grpc_filters import extract_grpc_aggregation
from .errors import HonuaGrpcError, HonuaGrpcTransportError, HonuaIncompleteResultError
from .models import Query, QueryFeature, Result, SourceDescriptor
from .models._geometry import geometry_to_geo_interface

if TYPE_CHECKING:
    from .grpc import FeaturePage, QueryFeaturesRequest, QueryFeaturesResponse


_DEFAULT_UNARY_PAGE_SIZE = 1000
#: A server refuses a limit above its page maximum, which is higher than this by default.
_LARGEST_REQUESTED_STREAM_LIMIT = _DEFAULT_UNARY_PAGE_SIZE


def unary_window(query: Query) -> PageWindow:
    """Return the rows that a read of unary responses has to cover."""
    return PageWindow(query.page_size or _DEFAULT_UNARY_PAGE_SIZE, query.limit, query.offset or 0)


class UnaryPageRequests:
    """Requests for the pages of one read. A caller who set no size leaves it to the server."""

    def __init__(self, first: QueryFeaturesRequest) -> None:
        self._first = first
        self._server_sized = not first.limit

    def page(self, position: PagePosition) -> QueryFeaturesRequest:
        return replace(self._first, offset=position.offset, limit=0 if self._server_sized else position.record_count)

    def leave_size_to_server(self, error: HonuaGrpcError) -> bool:
        """Ask for no size from now on when *error* refuses the one asked for. Return whether that can help."""
        if self._server_sized or not _refuses_page_size(error):
            return False
        self._server_sized = True
        return True


def _refuses_page_size(error: HonuaGrpcError) -> bool:
    return getattr(error.code, "name", error.code) == "INVALID_ARGUMENT" and "resultRecordCount" in error.message


def read_unary_page(response: QueryFeaturesResponse) -> PageReading[QueryFeaturesResponse]:
    return PageReading(
        page=response,
        row_count=len(response.features),
        row_keys=row_key_set(_row_key(feature) for feature in response.features),
        more=response.exceeded_transfer_limit,
    )


def _row_key(feature: Any) -> Hashable:
    """Identify a row by its id, which is zero when the server sent none, or else by its content."""
    return feature.id or repr((feature.attributes, feature.geometry))


def join_unary_pages(pages: Sequence[QueryFeaturesResponse], limit: int | None) -> QueryFeaturesResponse:
    """Return the rows of every page under the metadata of the first one."""
    features = tuple(feature for page in pages for feature in page.features)
    return replace(
        pages[0],
        features=features[:limit],
        exceeded_transfer_limit=pages[-1].exceeded_transfer_limit or len(features) > len(features[:limit]),
    )


def requested_stream_limit(query: Query) -> int:
    """Return the limit to request for a stream, or zero to stream every row.

    :class:`StreamWindow` ends the stream at a limit that is too large to request.
    """
    limit = query.limit or 0
    return limit if limit <= _LARGEST_REQUESTED_STREAM_LIMIT else 0


def without_refused_limit(request: QueryFeaturesRequest, error: HonuaGrpcError) -> QueryFeaturesRequest | None:
    """Return the request that streams every row, when *error* refuses only the limit of *request*."""
    return replace(request, limit=0) if request.limit and _refuses_page_size(error) else None


class StreamWindow:
    """Apply the row limit to a feature stream and check that the stream finished."""

    def __init__(self, query: Query, attempts: GrpcAttempts) -> None:
        self._attempts = attempts
        self._remaining = query.limit
        self._start_offset = query.offset or 0
        self._rows_read = 0
        self._last_page_seen: bool | None = None
        self._reference: Any = None

    @property
    def done(self) -> bool:
        return bool(self._last_page_seen) or self._remaining == 0

    def delay_after(self, error: HonuaGrpcTransportError) -> float | None:
        """Return the seconds to wait before the stream is opened again, or ``None`` when it may not be."""
        return self._attempts.delay_after(error) if self._last_page_seen is None else None

    def take(self, page: FeaturePage) -> FeaturePage:
        self._last_page_seen = page.is_last_page
        if page.spatial_reference is not None:
            self._reference = page.spatial_reference
        elif self._reference is not None:
            page = replace(page, spatial_reference=self._reference)
        if self._remaining is not None:
            if len(page.features) > self._remaining:
                page = replace(page, features=page.features[: self._remaining], is_last_page=False)
            self._remaining -= len(page.features)
        self._rows_read += len(page.features)
        return page

    def check_ended(self) -> None:
        """Raise when the stream closed after a page that was not the last one."""
        if self._last_page_seen is False and not self.done:
            raise HonuaIncompleteResultError(
                "the stream ended before its last page",
                rows_read=self._rows_read,
                resume_offset=self._start_offset + self._rows_read,
            )


def _response_metadata(response: Any) -> dict[str, Any]:
    raw = {"object_id_field_name": response.object_id_field_name}
    if reference := _stated_reference(response):
        raw["spatialReference"] = reference
    return raw


def _stated_reference(message: Any) -> dict[str, Any] | None:
    """Return the spatial reference of a response, page or extent, with each of its members that is set."""
    reference = message.spatial_reference
    if reference is None:
        return None
    members = {"wkid": reference.wkid, "latestWkid": reference.latest_wkid, "wkt": reference.wkt}
    return {name: value for name, value in members.items() if value} or None


def features_of_page(
    page: QueryFeaturesResponse | FeaturePage, descriptor: SourceDescriptor, query: Query
) -> Iterator[QueryFeature]:
    """Yield the rows of *page*, each with the reference that the page states for its coordinates."""
    reference = _stated_reference(page) or (UNKNOWN_REFERENCE if query.crs is not None else None)
    for feature in page.features:
        yield replace(_grpc_feature_to_query_feature(feature, descriptor), spatial_reference=reference)


def _grpc_feature_to_query_feature(feature: Any, descriptor: SourceDescriptor) -> QueryFeature:
    attributes = dict(feature.attributes) if isinstance(feature.attributes, Mapping) else {}
    raw_geom = dict(feature.geometry) if isinstance(feature.geometry, Mapping) else None
    return QueryFeature(
        id=feature.id,
        properties=attributes,
        geometry=geometry_to_geo_interface(raw_geom),
        protocol="grpc",
        source=descriptor.id,
        raw={"id": feature.id, "attributes": attributes, "geometry": raw_geom},
    )


def _grpc_extent_dict(extent: Any) -> dict[str, Any] | None:
    if extent is None:
        return None
    payload: dict[str, Any] = {
        "xmin": extent.xmin,
        "ymin": extent.ymin,
        "xmax": extent.xmax,
        "ymax": extent.ymax,
    }
    if reference := _stated_reference(extent):
        payload["spatialReference"] = reference
    return payload


def _grpc_fields_tuple(fields: Sequence[Any]) -> tuple[dict[str, Any], ...]:
    return tuple(
        {
            "name": field.name,
            "type": field.field_type.name,
            "length": field.length,
            "nullable": field.nullable,
        }
        for field in fields
    )


def _result_from_grpc_response(
    response: Any,
    descriptor: SourceDescriptor,
    query: Query,
) -> Result[QueryFeature]:
    agg = extract_grpc_aggregation(query.aggregation)
    features = tuple(features_of_page(response, descriptor, query))
    aggregate_rows = tuple(dict(feat.properties) for feat in features) if agg.get("out_statistics") else ()
    if agg.get("return_count_only"):
        total_count: int | None = int(response.count)
    else:
        # Proto3 scalar count defaults to zero even when the server omitted it.
        total_count = response.count or None
    return Result(
        features=features,
        exceeded_transfer_limit=bool(response.exceeded_transfer_limit),
        total_count=total_count,
        aggregate_rows=aggregate_rows,
        extent=_grpc_extent_dict(response.extent),
        fields=_grpc_fields_tuple(response.fields),
        protocol="grpc",
        source_id=descriptor.id,
        query=query,
        raw=_response_metadata(response),
    )


class CollectedRows:
    """Keep schema from the first page, even when later pages omit it."""

    def __init__(self, descriptor: SourceDescriptor, query: Query) -> None:
        self.descriptor = descriptor
        self.query = query
        self._first: FeaturePage | None = None
        self._more = False
        self._features: list[QueryFeature] = []

    def add(self, page: FeaturePage) -> None:
        if self._first is None:
            self._first = page
        self._more = not page.is_last_page
        self._features.extend(features_of_page(page, self.descriptor, self.query))

    def result(self) -> Result[QueryFeature]:
        first = self._first
        return Result(
            features=tuple(self._features),
            exceeded_transfer_limit=self._more,
            fields=_grpc_fields_tuple(first.fields) if first else (),
            protocol="grpc",
            source_id=self.descriptor.id,
            query=self.query,
            raw=_response_metadata(first) if first else {},
        )
