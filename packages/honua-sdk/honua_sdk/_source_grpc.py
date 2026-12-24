"""gRPC source dispatch helpers wiring ``HonuaGrpcClient`` behind ``Source`` / ``AsyncSource``."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncGenerator, Generator, Iterator, Mapping, Sequence
from contextlib import aclosing, closing
from dataclasses import replace
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .source import AsyncSourceClientProtocol, SourceClientProtocol

from ._async_page_walker import walk_pages_async
from ._bbox import FLAT_RULE, parse_bbox
from ._grpc_calls import GrpcAttempts, GrpcCallOptions, call_async, call_sync, retry_budget
from ._page_walk import PagePosition, PageReading
from ._page_walker import walk_pages
from ._query import require_one_spatial_filter
from ._selection_batches import SelectionBatches
from ._source_grpc_filters import build_grpc_spatial_filter, coerce_grpc_spatial_ref, extract_grpc_aggregation
from ._source_grpc_pages import (
    CollectedRows,
    StreamWindow,
    UnaryPageRequests,
    _grpc_extent_dict,
    _grpc_feature_to_query_feature,
    _result_from_grpc_response,
    join_unary_pages,
    read_unary_page,
    requested_stream_limit,
    unary_window,
    without_refused_limit,
)
from ._source_query import selects_no_ids
from .errors import HonuaCapabilityNotSupportedError, HonuaGrpcError, HonuaGrpcTransportError
from .models import (
    Extent,
    Field,
    LayerSchema,
    Query,
    QueryFeature,
    Result,
    SourceDescriptor,
)

_WGS84_SRID = 4326


def _parse_bbox_envelope(bbox: str | Sequence[int | float]) -> dict[str, Any]:
    xmin, ymin, xmax, ymax = (float(value) for value in parse_bbox(bbox, FLAT_RULE))
    return {"xmin": xmin, "ymin": ymin, "xmax": xmax, "ymax": ymax}


def _coerce_out_fields(out_fields: str | Sequence[str] | None) -> list[str] | None:
    if out_fields is None:
        return None
    if isinstance(out_fields, str):
        items = [part.strip() for part in out_fields.split(",") if part.strip()]
        return items or None
    return [str(field) for field in out_fields]


def _coerce_order_by(order_by: str | Sequence[str] | None) -> str:
    if order_by is None:
        return ""
    if isinstance(order_by, str):
        return order_by
    return ",".join(str(item) for item in order_by)


def _grpc_layer_id(descriptor: SourceDescriptor) -> int:
    layer_id = 0 if descriptor.locator.layer_id is None else descriptor.locator.layer_id
    if isinstance(layer_id, bool) or not isinstance(layer_id, int):
        raise HonuaCapabilityNotSupportedError(
            "query", descriptor.protocol, source_id=descriptor.id, reason=f"a layer is a number, not {layer_id!r}."
        )
    return layer_id


def _build_grpc_request(descriptor: SourceDescriptor, query: Query, *, limit: int) -> Any:
    from .grpc import QueryFeaturesRequest, SpatialFilter, SpatialReference, SpatialRelationship  # noqa: PLC0415

    if query.limit is not None and query.limit < 0:
        raise ValueError("limit must be non-negative")
    if query.offset is not None and query.offset < 0:
        raise ValueError("offset must be non-negative")
    if query.cql_filter is not None:
        raise HonuaCapabilityNotSupportedError(
            "query", descriptor.protocol, reason="cql_filter is only valid for CQL-based protocols"
        )
    if query.extra_params:
        raise HonuaCapabilityNotSupportedError(
            "query", descriptor.protocol, reason="extra_params are query-string parameters and apply to HTTP protocols."
        )
    require_one_spatial_filter(query.bbox, query.spatial_filter)
    spatial_filter = None
    if query.spatial_filter is not None:
        spatial_filter = build_grpc_spatial_filter(query.spatial_filter)
    elif query.bbox is not None:
        envelope = _parse_bbox_envelope(query.bbox)
        spatial_filter = SpatialFilter(
            geometry=envelope,
            spatial_relationship=SpatialRelationship.INTERSECTS,
            spatial_reference=SpatialReference(wkid=_WGS84_SRID),
        )
    aggregation_fields = extract_grpc_aggregation(query.aggregation)
    service_id = descriptor.locator.service_id or descriptor.id
    layer_id = _grpc_layer_id(descriptor)
    return QueryFeaturesRequest(
        service_id=service_id,
        layer_id=layer_id,
        where=query.where or "1=1",
        ids=list(query.ids) if query.ids is not None else None,
        fields=_coerce_out_fields(query.fields),
        include_geometry=query.include_geometry,
        crs=coerce_grpc_spatial_ref(query.crs),
        offset=query.offset or 0,
        limit=limit,
        order_by=_coerce_order_by(query.order_by),
        spatial_filter=spatial_filter,
        **aggregation_fields,
    )


def open_grpc_client(
    client: SourceClientProtocol | AsyncSourceClientProtocol,
    descriptor: SourceDescriptor,
    options: GrpcCallOptions | None = None,
) -> Any:
    """Open a gRPC client from a bound :class:`SourceClientProtocol` / :class:`AsyncSourceClientProtocol`."""
    raw_target = descriptor.raw.get("grpc_target") or getattr(client, "default_grpc_target", None)
    kwargs = (options or GrpcCallOptions()).client_arguments()
    if isinstance(raw_target, str) and raw_target.strip():
        kwargs["target"] = raw_target.strip()
    return client.grpc(**kwargs)


def _requires_unary(query: Query) -> bool:
    aggregation = extract_grpc_aggregation(query.aggregation)
    return bool(aggregation.get("return_count_only") or aggregation.get("out_statistics"))


def _reject_streaming_aggregation(request: Any) -> None:
    if request.return_count_only or request.out_statistics:
        raise ValueError("Use Source.query() rather than Source.stream() for count-only or statistics aggregations.")


def _answer_without_request(source_obj: Any, query: Query, request: Any) -> Result[QueryFeature] | None:
    if selects_no_ids(query):
        return replace(CollectedRows(source_obj.descriptor, query).result(), total_count=0)
    if query.limit == 0 and not request.return_count_only:
        return CollectedRows(source_obj.descriptor, query).result()
    return None


def _read_attempts(client: Any) -> GrpcAttempts:
    return GrpcAttempts(retry_budget(client))


def _query_batch_sync(
    source_obj: Any,
    query: Query,
    options: GrpcCallOptions | None,
) -> Result[QueryFeature]:
    request = _build_grpc_request(source_obj.descriptor, query, limit=query.limit or query.page_size or 0)
    empty = _answer_without_request(source_obj, query, request)
    if empty is not None:
        return empty
    with open_grpc_client(source_obj._client, source_obj.descriptor, options) as grpc_client:

        def read(page_request: Any) -> Any:
            return call_sync(grpc_client.query_features, page_request, _read_attempts(source_obj._client))

        if request.return_count_only:
            return _result_from_grpc_response(read(request), source_obj.descriptor, query)

        requests = UnaryPageRequests(request)

        def fetch(position: PagePosition) -> PageReading[Any]:
            try:
                return read_unary_page(read(requests.page(position)))
            except HonuaGrpcError as error:
                if not requests.leave_size_to_server(error):
                    raise
            return read_unary_page(read(requests.page(position)))

        response = join_unary_pages(list(walk_pages(fetch, unary_window(query))), query.limit)
    return _result_from_grpc_response(response, source_obj.descriptor, query)


async def _query_batch_async(
    source_obj: Any,
    query: Query,
    options: GrpcCallOptions | None,
) -> Result[QueryFeature]:
    request = _build_grpc_request(source_obj.descriptor, query, limit=query.limit or query.page_size or 0)
    empty = _answer_without_request(source_obj, query, request)
    if empty is not None:
        return empty
    async with open_grpc_client(source_obj._client, source_obj.descriptor, options) as grpc_client:

        async def read(page_request: Any) -> Any:
            return await call_async(grpc_client.query_features, page_request, _read_attempts(source_obj._client))

        if request.return_count_only:
            return _result_from_grpc_response(await read(request), source_obj.descriptor, query)

        requests = UnaryPageRequests(request)

        async def fetch(position: PagePosition) -> PageReading[Any]:
            try:
                return read_unary_page(await read(requests.page(position)))
            except HonuaGrpcError as error:
                if not requests.leave_size_to_server(error):
                    raise
            return read_unary_page(await read(requests.page(position)))

        pages = [page async for page in walk_pages_async(fetch, unary_window(query))]
        response = join_unary_pages(pages, query.limit)
    return _result_from_grpc_response(response, source_obj.descriptor, query)


def grpc_query_sync(source_obj: Any, query: Query, options: GrpcCallOptions | None = None) -> Result[QueryFeature]:
    """Read every page of a unary gRPC feature query into one :class:`Result`.

    Raises:
        HonuaIncompleteResultError: The server stopped advancing before the
            last row.
    """
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        batches.add(_query_batch_sync(source_obj, batch, options))
    return batches.result()


async def grpc_query_async(
    source_obj: Any, query: Query, options: GrpcCallOptions | None = None
) -> Result[QueryFeature]:
    """Read every page of a unary gRPC feature query into one :class:`Result`.

    Raises:
        HonuaIncompleteResultError: The server stopped advancing before the
            last row.
    """
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        batches.add(await _query_batch_async(source_obj, batch, options))
    return batches.result()


def _stream_window_sync(grpc_client: Any, request: Any, window: StreamWindow) -> Generator[Any, None]:
    """Yield the pages of a stream, which is opened again as long as it fails before its first page."""
    while True:
        try:
            with closing(grpc_client.query_features_stream(request)) as stream:
                for page in stream:
                    yield window.take(page)
                    if window.done:
                        return
            window.check_ended()
            return
        except HonuaGrpcTransportError as error:
            delay = window.delay_after(error)
            if delay is None:
                raise
        time.sleep(delay)


def _grpc_pages_sync(source_obj: Any, query: Query, options: GrpcCallOptions | None) -> Generator[Any, None]:
    request = _build_grpc_request(source_obj.descriptor, query, limit=requested_stream_limit(query))
    _reject_streaming_aggregation(request)
    window = StreamWindow(query, _read_attempts(source_obj._client))
    if window.done:
        return
    with open_grpc_client(source_obj._client, source_obj.descriptor, options) as grpc_client:
        try:
            yield from _stream_window_sync(grpc_client, request, window)
        except HonuaGrpcError as error:
            retry = without_refused_limit(request, error)
            if retry is None:
                raise
        else:
            return
        yield from _stream_window_sync(grpc_client, retry, window)


def grpc_stream_sync(
    source_obj: Any,
    query: Query,
    options: GrpcCallOptions | None = None,
) -> Iterator[QueryFeature]:
    """Stream normalized features from a synchronous gRPC source."""
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        with closing(_grpc_pages_sync(source_obj, batch, options)) as pages:
            for page in pages:
                for feat in page.features:
                    batches.count_rows(1)
                    yield _grpc_feature_to_query_feature(feat, source_obj.descriptor)


def grpc_collect_sync(source_obj: Any, query: Query, options: GrpcCallOptions | None) -> Result[QueryFeature]:
    """Materialize the complete row stream. Count and statistics use the unary RPC."""
    if _requires_unary(query):
        return grpc_query_sync(source_obj, query, options)
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        rows = CollectedRows(source_obj.descriptor, batch)
        with closing(_grpc_pages_sync(source_obj, batch, options)) as pages:
            for page in pages:
                rows.add(page)
        batches.add(rows.result())
    return batches.result()


async def _stream_window_async(grpc_client: Any, request: Any, window: StreamWindow) -> AsyncGenerator[Any, None]:
    """Yield the pages of a stream, which is opened again as long as it fails before its first page."""
    while True:
        try:
            async with aclosing(grpc_client.query_features_stream(request)) as stream:
                async for page in stream:
                    yield window.take(page)
                    if window.done:
                        return
            window.check_ended()
            return
        except HonuaGrpcTransportError as error:
            delay = window.delay_after(error)
            if delay is None:
                raise
        await asyncio.sleep(delay)


async def _grpc_pages_async(
    source_obj: Any, query: Query, options: GrpcCallOptions | None
) -> AsyncGenerator[Any, None]:
    request = _build_grpc_request(source_obj.descriptor, query, limit=requested_stream_limit(query))
    _reject_streaming_aggregation(request)
    window = StreamWindow(query, _read_attempts(source_obj._client))
    if window.done:
        return
    async with open_grpc_client(source_obj._client, source_obj.descriptor, options) as grpc_client:
        try:
            async with aclosing(_stream_window_async(grpc_client, request, window)) as pages:
                async for page in pages:
                    yield page
        except HonuaGrpcError as error:
            retry = without_refused_limit(request, error)
            if retry is None:
                raise
        else:
            return
        async with aclosing(_stream_window_async(grpc_client, retry, window)) as pages:
            async for page in pages:
                yield page


async def grpc_stream_async(
    source_obj: Any,
    query: Query,
    options: GrpcCallOptions | None = None,
) -> AsyncGenerator[QueryFeature, None]:
    """Stream normalized features from an asynchronous gRPC source."""
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        async with aclosing(_grpc_pages_async(source_obj, batch, options)) as pages:
            async for page in pages:
                for feat in page.features:
                    batches.count_rows(1)
                    yield _grpc_feature_to_query_feature(feat, source_obj.descriptor)


async def grpc_collect_async(source_obj: Any, query: Query, options: GrpcCallOptions | None) -> Result[QueryFeature]:
    """Materialize the complete row stream. Count and statistics use the unary RPC."""
    if _requires_unary(query):
        return await grpc_query_async(source_obj, query, options)
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        rows = CollectedRows(source_obj.descriptor, batch)
        async with aclosing(_grpc_pages_async(source_obj, batch, options)) as pages:
            async for page in pages:
                rows.add(page)
        batches.add(rows.result())
    return batches.result()


_GRPC_GEOMETRY_LABELS: Mapping[str, str | None] = {
    "POINT": "Point",
    "MULTI_POINT": "MultiPoint",
    "LINE_STRING": "Polyline",
    "MULTI_LINE_STRING": "Polyline",
    "POLYGON": "Polygon",
    "MULTI_POLYGON": "Polygon",
    "NONE": None,
    "UNSPECIFIED": None,
}


def _schema_from_grpc_response(response: Any, descriptor: SourceDescriptor) -> LayerSchema:
    geom_label = _GRPC_GEOMETRY_LABELS.get(response.geometry_type.name, response.geometry_type.name)
    sr = response.spatial_reference
    sr_dict: dict[str, Any] | None = None
    srid: int | None = None
    if sr is not None:
        sr_dict = {"wkid": sr.wkid, "latestWkid": sr.latest_wkid, "wkt": sr.wkt}
        srid = sr.latest_wkid or sr.wkid or None
    extent = Extent.from_dict(_grpc_extent_dict(response.extent))
    from .models import normalize_field_type  # noqa: PLC0415

    fields = tuple(
        Field(
            name=f.name,
            type=normalize_field_type(f.field_type.name),
            length=f.length or None,
            nullable=bool(f.nullable),
            raw_type=f.field_type.name,
        )
        for f in response.fields
    )
    return LayerSchema(
        name=descriptor.id,
        layer_id=_grpc_layer_id(descriptor),
        geometry_type=geom_label,
        fields=fields,
        srid=srid,
        extent=extent,
        object_id_field=response.object_id_field_name or None,
        spatial_reference=sr_dict,
        raw={"object_id_field_name": response.object_id_field_name},
    )


def _schema_request(descriptor: SourceDescriptor) -> Any:
    from .grpc import QueryFeaturesRequest  # noqa: PLC0415

    return QueryFeaturesRequest(
        service_id=descriptor.locator.service_id or descriptor.id,
        layer_id=_grpc_layer_id(descriptor),
        where="1=0",
        include_geometry=False,
        limit=0,
    )


def grpc_schema_sync(
    client: Any, descriptor: SourceDescriptor, options: GrpcCallOptions | None = None
) -> LayerSchema:
    """Fetch a typed :class:`LayerSchema` over gRPC via a zero-row metadata query."""
    with open_grpc_client(client, descriptor, options) as grpc_client:
        request = _schema_request(descriptor)
        response = call_sync(grpc_client.query_features, request, _read_attempts(client))
    return _schema_from_grpc_response(response, descriptor)


async def grpc_schema_async(
    client: Any, descriptor: SourceDescriptor, options: GrpcCallOptions | None = None
) -> LayerSchema:
    """Fetch a typed :class:`LayerSchema` asynchronously over gRPC."""
    async with open_grpc_client(client, descriptor, options) as grpc_client:
        request = _schema_request(descriptor)
        response = await call_async(grpc_client.query_features, request, _read_attempts(client))
    return _schema_from_grpc_response(response, descriptor)


def _page_result(page: Any, descriptor: SourceDescriptor, query: Query) -> Result[QueryFeature]:
    rows = CollectedRows(descriptor, query)
    rows.add(page)
    return rows.result()


def grpc_iter_arrow_sync(source_obj: Any, query: Query, options: GrpcCallOptions | None = None) -> Generator[Any, None]:
    """Stream Arrow tables directly from gRPC ``QueryFeaturesStream`` pages, all with one schema."""
    from ._declared_arrow import DeclaredColumns  # noqa: PLC0415

    columns = DeclaredColumns()
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        with closing(_grpc_pages_sync(source_obj, batch, options)) as pages:
            for page in pages:
                batches.count_rows(len(page.features))
                yield columns.table(_page_result(page, source_obj.descriptor, query))


async def grpc_iter_arrow_async(
    source_obj: Any, query: Query, options: GrpcCallOptions | None = None
) -> AsyncGenerator[Any, None]:
    """Stream Arrow tables asynchronously from gRPC ``QueryFeaturesStream`` pages, all with one schema."""
    from ._declared_arrow import DeclaredColumns  # noqa: PLC0415

    columns = DeclaredColumns()
    batches = SelectionBatches(query, "grpc")
    for batch in batches:
        async with aclosing(_grpc_pages_async(source_obj, batch, options)) as pages:
            async for page in pages:
                batches.count_rows(len(page.features))
                yield columns.table(_page_result(page, source_obj.descriptor, query))
