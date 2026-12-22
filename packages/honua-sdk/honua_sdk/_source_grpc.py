"""gRPC source dispatch helpers wiring ``HonuaGrpcClient`` behind ``Source`` / ``AsyncSource``."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterator, Generator, Iterator, Mapping, Sequence
from contextlib import aclosing, closing
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .source import AsyncSourceClientProtocol, SourceClientProtocol

from ._source_grpc_filters import build_grpc_spatial_filter, coerce_grpc_spatial_ref, extract_grpc_aggregation
from .models import (
    ApplyEditsResult,
    EditOperationResult,
    Extent,
    Field,
    LayerSchema,
    Query,
    QueryFeature,
    Result,
    SourceDescriptor,
)
from .models._edits import _object_id_field
from .models._geometry import geometry_to_geo_interface

_BBOX_LEN = 4
_WGS84_SRID = 4326


def _parse_bbox_envelope(bbox: str | Sequence[int | float]) -> dict[str, Any]:
    if isinstance(bbox, str):
        parts = [float(item.strip()) for item in bbox.split(",") if item.strip()]
    else:
        parts = [float(item) for item in bbox]
    if len(parts) != _BBOX_LEN:
        raise ValueError(f"bbox must contain 4 coordinates (minx, miny, maxx, maxy); got {len(parts)}.")
    return {
        "xmin": parts[0],
        "ymin": parts[1],
        "xmax": parts[2],
        "ymax": parts[3],
    }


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


def _build_grpc_request(descriptor: SourceDescriptor, query: Query, *, limit: int) -> Any:
    from .grpc import QueryFeaturesRequest, SpatialFilter, SpatialReference, SpatialRelationship  # noqa: PLC0415

    if query.cql_filter is not None:
        raise ValueError("cql_filter is only valid for CQL-based protocols")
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
    layer_id = descriptor.locator.layer_id or 0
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
    if extent.spatial_reference is not None and extent.spatial_reference.wkid:
        payload["spatialReference"] = {"wkid": extent.spatial_reference.wkid}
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


def open_grpc_client(
    client: SourceClientProtocol | AsyncSourceClientProtocol,
    descriptor: SourceDescriptor,
    *,
    timeout: Any = None,
) -> Any:
    """Open a gRPC client from a bound :class:`SourceClientProtocol` / :class:`AsyncSourceClientProtocol`."""
    raw_target = descriptor.raw.get("grpc_target") or getattr(client, "default_grpc_target", None)
    kwargs: dict[str, Any] = {}
    if isinstance(raw_target, str) and raw_target.strip():
        kwargs["target"] = raw_target.strip()
    if isinstance(timeout, (int, float)):
        kwargs["timeout"] = float(timeout)
    return client.grpc(**kwargs)


def _result_from_grpc_response(
    response: Any,
    descriptor: SourceDescriptor,
    query: Query,
) -> Result[QueryFeature]:
    agg = extract_grpc_aggregation(query.aggregation)
    features = tuple(_grpc_feature_to_query_feature(feat, descriptor) for feat in response.features)
    aggregate_rows = tuple(dict(feat.properties) for feat in features) if agg.get("out_statistics") else ()
    if agg.get("return_count_only"):
        total_count: int | None = int(response.count)
    else:
        total_count = response.count if response.count else len(features)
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
        raw={"object_id_field_name": response.object_id_field_name},
    )


def _reject_streaming_aggregation(request: Any) -> None:
    if request.return_count_only or request.out_statistics:
        raise ValueError("Use Source.query() rather than Source.stream() for count-only or statistics aggregations.")


def grpc_query_sync(
    source_obj: Any,
    query: Query,
    *,
    timeout: Any = None,
) -> Result[QueryFeature]:
    """Execute a synchronous unary gRPC feature query and return a canonical :class:`Result`."""
    request = _build_grpc_request(source_obj.descriptor, query, limit=query.limit or query.page_size or 0)
    with open_grpc_client(source_obj._client, source_obj.descriptor, timeout=timeout) as grpc_client:
        response = grpc_client.query_features(request)
    return _result_from_grpc_response(response, source_obj.descriptor, query)


async def grpc_query_async(
    source_obj: Any,
    query: Query,
    *,
    timeout: Any = None,
) -> Result[QueryFeature]:
    """Execute an asynchronous unary gRPC feature query and return a canonical :class:`Result`."""
    request = _build_grpc_request(source_obj.descriptor, query, limit=query.limit or query.page_size or 0)
    async with open_grpc_client(source_obj._client, source_obj.descriptor, timeout=timeout) as grpc_client:
        response = await grpc_client.query_features(request)
    return _result_from_grpc_response(response, source_obj.descriptor, query)


def _grpc_pages_sync(source_obj: Any, query: Query, timeout: Any) -> Generator[Any, None]:
    request = _build_grpc_request(source_obj.descriptor, query, limit=query.limit or 0)
    _reject_streaming_aggregation(request)
    if query.limit == 0:
        return
    max_pages = query.max_pages
    if max_pages is not None and max_pages <= 0:
        return
    yielded_pages = 0
    with open_grpc_client(source_obj._client, source_obj.descriptor, timeout=timeout) as grpc_client:
        for page in grpc_client.query_features_stream(request):
            yield page
            yielded_pages += 1
            if max_pages is not None and yielded_pages >= max_pages:
                return


def grpc_stream_sync(
    source_obj: Any,
    query: Query,
    *,
    timeout: Any = None,
) -> Iterator[QueryFeature]:
    """Stream normalized features from a synchronous gRPC source."""
    yielded = 0
    with closing(_grpc_pages_sync(source_obj, query, timeout)) as pages:
        for page in pages:
            for feat in page.features:
                yield _grpc_feature_to_query_feature(feat, source_obj.descriptor)
                yielded += 1
                if query.limit is not None and yielded >= query.limit:
                    return


async def _grpc_pages_async(source_obj: Any, query: Query, timeout: Any) -> AsyncGenerator[Any, None]:
    request = _build_grpc_request(source_obj.descriptor, query, limit=query.limit or 0)
    _reject_streaming_aggregation(request)
    if query.limit == 0:
        return
    max_pages = query.max_pages
    if max_pages is not None and max_pages <= 0:
        return
    yielded_pages = 0
    async with open_grpc_client(source_obj._client, source_obj.descriptor, timeout=timeout) as grpc_client:
        async for page in grpc_client.query_features_stream(request):
            yield page
            yielded_pages += 1
            if max_pages is not None and yielded_pages >= max_pages:
                return


async def grpc_stream_async(
    source_obj: Any,
    query: Query,
    *,
    timeout: Any = None,
) -> AsyncIterator[QueryFeature]:
    """Stream normalized features from an asynchronous gRPC source."""
    yielded = 0
    async with aclosing(_grpc_pages_async(source_obj, query, timeout)) as pages:
        async for page in pages:
            for feat in page.features:
                yield _grpc_feature_to_query_feature(feat, source_obj.descriptor)
                yielded += 1
                if query.limit is not None and yielded >= query.limit:
                    return


def _coerce_grpc_feature(item: Mapping[str, Any]) -> Any:
    from .grpc import Feature as GrpcFeature  # noqa: PLC0415

    raw_attrs = item.get("attributes")
    attrs: dict[str, Any] = dict(raw_attrs) if isinstance(raw_attrs, Mapping) else {}
    raw_geom = item.get("geometry")
    if isinstance(raw_geom, Mapping):
        geom: Any = dict(raw_geom)
    elif hasattr(raw_geom, "__geo_interface__"):
        geom = raw_geom
    else:
        geom = None
    field = _object_id_field(attrs)
    raw_id = item.get("id", attrs[field] if field is not None else 0)
    return GrpcFeature(id=int(raw_id or 0), attributes=attrs, geometry=geom)


def _coerce_deletes(deletes: Sequence[int] | str | None) -> list[int]:
    if deletes is None:
        return []
    if isinstance(deletes, str):
        return [int(part.strip()) for part in deletes.split(",") if part.strip()]
    return [int(value) for value in deletes]


def _build_grpc_edits_request(descriptor: SourceDescriptor, edit_kwargs: Mapping[str, Any]) -> Any:
    from .grpc import ApplyEditsRequest  # noqa: PLC0415

    adds = edit_kwargs.get("adds") or ()
    updates = edit_kwargs.get("updates") or ()
    return ApplyEditsRequest(
        service_id=descriptor.locator.service_id or descriptor.id,
        layer_id=descriptor.locator.layer_id or 0,
        adds=[_coerce_grpc_feature(item) for item in adds],
        updates=[_coerce_grpc_feature(item) for item in updates],
        deletes=_coerce_deletes(edit_kwargs.get("deletes")),
        rollback_on_failure=bool(edit_kwargs.get("rollback_on_failure", True)),
        idempotency_key=str(edit_kwargs.get("idempotency_key") or ""),
    )


def _map_edit_results(items: Sequence[Any]) -> tuple[EditOperationResult, ...]:
    mapped: list[EditOperationResult] = []
    for entry in items:
        error_dict = {"code": entry.error.code, "message": entry.error.message} if entry.error is not None else None
        mapped.append(EditOperationResult(success=bool(entry.success), object_id=entry.object_id, error=error_dict))
    return tuple(mapped)


def _apply_edits_result_from_grpc(response: Any) -> ApplyEditsResult:
    error: dict[str, Any] | None = None
    raw: dict[str, Any] = {}
    if response.error is not None:
        error = {"code": response.error.code, "message": response.error.message}
        raw["error"] = dict(error)
    return ApplyEditsResult(
        add_results=_map_edit_results(response.add_results),
        update_results=_map_edit_results(response.update_results),
        delete_results=_map_edit_results(response.delete_results),
        raw=raw,
        error=error,
    )


def grpc_apply_edits_sync(
    client: Any,
    descriptor: SourceDescriptor,
    edit_kwargs: Mapping[str, Any],
) -> ApplyEditsResult:
    """Apply edits synchronously over gRPC and return a normalized :class:`ApplyEditsResult`."""
    request = _build_grpc_edits_request(descriptor, edit_kwargs)
    with open_grpc_client(client, descriptor, timeout=edit_kwargs.get("timeout")) as grpc_client:
        response = grpc_client.apply_edits(request)
    return _apply_edits_result_from_grpc(response)


async def grpc_apply_edits_async(
    client: Any,
    descriptor: SourceDescriptor,
    edit_kwargs: Mapping[str, Any],
) -> ApplyEditsResult:
    """Apply edits asynchronously over gRPC and return a normalized :class:`ApplyEditsResult`."""
    request = _build_grpc_edits_request(descriptor, edit_kwargs)
    async with open_grpc_client(client, descriptor, timeout=edit_kwargs.get("timeout")) as grpc_client:
        response = await grpc_client.apply_edits(request)
    return _apply_edits_result_from_grpc(response)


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


def _schema_from_grpc_response(response: Any, descriptor: SourceDescriptor, layer_id: int) -> LayerSchema:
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
        layer_id=layer_id,
        geometry_type=geom_label,
        fields=fields,
        srid=srid,
        extent=extent,
        object_id_field=response.object_id_field_name or None,
        spatial_reference=sr_dict,
        raw={"object_id_field_name": response.object_id_field_name},
    )


def grpc_schema_sync(client: Any, descriptor: SourceDescriptor, layer_id: int) -> LayerSchema:
    """Fetch a typed :class:`LayerSchema` over gRPC via a zero-row metadata query."""
    from .grpc import QueryFeaturesRequest  # noqa: PLC0415

    req = QueryFeaturesRequest(
        service_id=descriptor.locator.service_id or descriptor.id,
        layer_id=layer_id,
        where="1=0",
        include_geometry=False,
        limit=0,
    )
    with open_grpc_client(client, descriptor) as grpc_client:
        response = grpc_client.query_features(req)
    return _schema_from_grpc_response(response, descriptor, layer_id)


async def grpc_schema_async(client: Any, descriptor: SourceDescriptor, layer_id: int) -> LayerSchema:
    """Fetch a typed :class:`LayerSchema` asynchronously over gRPC."""
    from .grpc import QueryFeaturesRequest  # noqa: PLC0415

    req = QueryFeaturesRequest(
        service_id=descriptor.locator.service_id or descriptor.id,
        layer_id=layer_id,
        where="1=0",
        include_geometry=False,
        limit=0,
    )
    async with open_grpc_client(client, descriptor) as grpc_client:
        response = await grpc_client.query_features(req)
    return _schema_from_grpc_response(response, descriptor, layer_id)


def _page_to_arrow(page: Any, descriptor: SourceDescriptor, query: Query) -> Any:
    from .arrow import result_to_arrow  # noqa: PLC0415

    features = tuple(_grpc_feature_to_query_feature(feat, descriptor) for feat in page.features)
    return result_to_arrow(
        Result(
            features=features,
            exceeded_transfer_limit=not bool(page.is_last_page),
            total_count=len(features),
            fields=_grpc_fields_tuple(page.fields),
            protocol="grpc",
            source_id=descriptor.id,
            query=query,
            raw={"object_id_field_name": page.object_id_field_name},
        )
    )


def grpc_iter_arrow_sync(source_obj: Any, query: Query, *, timeout: Any = None) -> Iterator[Any]:
    """Stream Arrow tables directly from gRPC ``QueryFeaturesStream`` pages."""
    with closing(_grpc_pages_sync(source_obj, query, timeout)) as pages:
        for page in pages:
            yield _page_to_arrow(page, source_obj.descriptor, query)


async def grpc_iter_arrow_async(source_obj: Any, query: Query, *, timeout: Any = None) -> AsyncIterator[Any]:
    """Stream Arrow tables asynchronously from gRPC ``QueryFeaturesStream`` pages."""
    async with aclosing(_grpc_pages_async(source_obj, query, timeout)) as pages:
        async for page in pages:
            yield _page_to_arrow(page, source_obj.descriptor, query)
