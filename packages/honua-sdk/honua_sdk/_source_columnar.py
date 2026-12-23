"""Columnar Arrow/Parquet dispatch and front-door Source helpers."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypedDict
from urllib.parse import urlsplit

from ._arrow_pager import ArrowPager, AsyncArrowPager, ColumnarFormat
from ._source_query import _coerce_query, _feature_query_for_source, _query_layer_id, _split_query_call
from .errors import HonuaHttpError
from .models import Query, ServiceAddress, SourceDescriptor, SourceLocator, normalize_protocol
from .models._sources import _service_reference

if TYPE_CHECKING:
    import pyarrow as pa

_FEATURE_SERVICE_PROTOCOL = "geoservices-feature-service"
_ROW_SOURCES = frozenset({"features", "geojson", "result", "json"})
_COLUMNAR_FORMATS: Mapping[str, ColumnarFormat] = {"arrow": "arrow", "parquet": "parquet"}
_AUTO_FALLBACK_STATUSES = frozenset({400, 404, 406, 415, 501})
_LAYER_SOURCE_OPTION_KEYS = frozenset({"protocol", "transport", "grpc_target"})
_VIZ_OPTION_KEYS = frozenset({"renderer"})


class LayerSourceOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``client.layer(...)``."""

    transport: str | None
    grpc_target: str | None


class QueryOptions(TypedDict, total=False):
    """Typed keyword options forwarded to :class:`Source` / :class:`AsyncSource` analytics helpers."""

    where: str | None
    fields: str | Sequence[str] | None
    include_geometry: bool | None
    crs: int | str | None
    ids: Sequence[int] | None
    order_by: str | Sequence[str] | None
    bbox: str | Sequence[int | float] | None
    spatial_filter: Mapping[str, Any] | None
    limit: int | None
    offset: int | None
    page_size: int | None
    cql_filter: str | None
    where_as_cql: bool | None
    extra_params: Mapping[str, Any] | None
    timeout: float | Any | None
    extra_headers: Mapping[str, str] | None
    idempotency_key: str | None


def _service_id_from_address(address: ServiceAddress) -> str:
    path = urlsplit(address.url).path.rstrip("/")
    parts = [segment for segment in path.split("/") if segment]
    for idx, segment in enumerate(parts):
        if segment.lower() == "services" and idx + 1 < len(parts):
            rest = parts[idx + 1 :]
            if rest and rest[-1].lower() in {"featureserver", "mapserver", "imageserver"}:
                rest = rest[:-1]
            if rest:
                return "/".join(rest)
    return parts[-1] if parts else address.url


def resolve_layer_options(
    client: Any,
    protocol: str | None,
    options: Mapping[str, Any],
) -> dict[str, Any]:
    """Resolve ``client.layer(...)`` options, defaulting to gRPC when discovered."""
    opts = dict(options)
    if protocol is not None:
        opts["protocol"] = protocol
    elif "transport" not in opts:
        caps = getattr(client, "discovered_capabilities", None)
        default_target = getattr(client, "default_grpc_target", None)
        if default_target is not None or (caps is not None and caps.supports("grpc")):
            opts["protocol"] = "grpc"
            if default_target is not None and "grpc_target" not in opts:
                opts["grpc_target"] = default_target
    return opts


def build_layer_descriptor(
    service_id: str | ServiceAddress,
    layer_id: int = 0,
    options: Mapping[str, Any] | None = None,
) -> SourceDescriptor:
    """Build a :class:`SourceDescriptor` for ``client.layer(service_id, layer_id, ...)``."""
    opts = dict(options or {})
    unexpected = sorted(set(opts) - _LAYER_SOURCE_OPTION_KEYS)
    if unexpected:
        raise TypeError(f"layer() got an unexpected keyword argument {unexpected[0]!r}")
    protocol = opts.get("protocol")
    transport = opts.get("transport")
    if protocol is not None and transport is not None:
        raise ValueError("Pass either 'protocol' or 'transport', not both.")
    resolved_protocol = normalize_protocol(protocol or transport or _FEATURE_SERVICE_PROTOCOL)

    if isinstance(service_id, ServiceAddress):
        logical_id = _service_id_from_address(service_id)
        locator = SourceLocator(service_id=logical_id, layer_id=layer_id, url=service_id.url)
    else:
        logical_id = service_id
        locator = SourceLocator(service_id=service_id, layer_id=layer_id)

    raw: dict[str, Any] = {}
    grpc_target = opts.get("grpc_target")
    if isinstance(grpc_target, str) and grpc_target.strip():
        raw["grpc_target"] = grpc_target.strip()
    return SourceDescriptor(id=logical_id, protocol=resolved_protocol, locator=locator, raw=raw)


def build_collection_descriptor(collection_id: str, *, protocol: str = "ogc-features") -> SourceDescriptor:
    """Build a :class:`SourceDescriptor` for ``client.collection(collection_id)``."""
    return SourceDescriptor(
        id=collection_id,
        protocol=normalize_protocol(protocol),
        locator=SourceLocator(collection_id=collection_id),
    )


def _requested_columnar_format(mode: str | None, *, owner: str) -> ColumnarFormat | None:
    """Validate ``to_geodataframe(..., format=...|source=...)``; ``None`` means a row format."""
    if mode is None or mode in _ROW_SOURCES:
        return None
    if mode not in _COLUMNAR_FORMATS:
        raise ValueError(
            f"Unsupported {owner}.to_geodataframe source {mode!r}. "
            "Expected one of: 'auto', 'arrow', 'parquet', 'json', 'features', 'geojson', 'result'."
        )
    return _COLUMNAR_FORMATS[mode]


def _resolve_requested_format(options: Mapping[str, Any]) -> tuple[str | None, dict[str, Any]]:
    remaining = dict(options)
    fmt = remaining.pop("format", None)
    legacy_source = remaining.pop("source", None)
    if fmt is not None and legacy_source is not None:
        raise ValueError("Pass either 'format' or 'source', not both.")
    return (fmt if fmt is not None else legacy_source), remaining


def _can_try_auto_arrow(source_obj: Any) -> bool:
    if source_obj.descriptor.protocol != _FEATURE_SERVICE_PROTOCOL:
        return False
    try:
        from .arrow import ensure_pyarrow

        ensure_pyarrow()
    except ImportError:
        return False
    return True


def build_columnar_source_call(
    descriptor: SourceDescriptor,
    query: Query | Mapping[str, Any] | None,
    query_kwargs: Mapping[str, Any],
) -> tuple[str | ServiceAddress, int, str, dict[str, Any]]:
    """Build ``(service_ref, layer_id, where, options)`` for a paged Arrow or Parquet read."""
    from ._query import feature_server_extra_params
    if descriptor.protocol != _FEATURE_SERVICE_PROTOCOL:
        raise ValueError(
            "Columnar Arrow/Parquet queries are only supported on 'geoservices-feature-service' sources; "
            f"got protocol {descriptor.protocol!r}."
        )
    kw = dict(query_kwargs)
    timeout = kw.pop("timeout", None)
    extra_headers = kw.pop("extra_headers", None)
    kw.pop("idempotency_key", None)
    resolved = _coerce_query(query, **kw)
    feature_query = _feature_query_for_source(descriptor, resolved)
    service_ref = _service_reference(
        descriptor.locator.service_id or descriptor.id,
        descriptor.locator.url,
        descriptor.protocol,
    )
    options: dict[str, Any] = {
        "out_fields": resolved.fields if resolved.fields is not None else "*",
        "return_geometry": resolved.include_geometry,
    }
    for key, value in (
        ("out_sr", resolved.crs),
        ("extra_params", feature_server_extra_params(feature_query) or None),
        ("page_size", resolved.page_size),
        ("limit", resolved.limit),
        ("offset", resolved.offset),
        ("timeout", timeout),
        ("extra_headers", extra_headers),
    ):
        if value is not None:
            options[key] = value
    return service_ref, _query_layer_id(descriptor) or 0, feature_query.where or "1=1", options


def _read_columnar_table(
    source_obj: Any, response_format: ColumnarFormat, query: Any, query_kwargs: Mapping[str, Any]
) -> "pa.Table":
    service_ref, layer_id, where, options = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
    pager = ArrowPager(source_obj._client, service_ref, layer_id, response_format)
    return pager.read_table(where=where, options=options)


async def _read_columnar_table_async(
    source_obj: Any, response_format: ColumnarFormat, query: Any, query_kwargs: Mapping[str, Any]
) -> "pa.Table":
    service_ref, layer_id, where, options = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
    pager = AsyncArrowPager(source_obj._client, service_ref, layer_id, response_format)
    return await pager.read_table(where=where, options=options)


def _requests_no_rows(query: Query | Mapping[str, Any] | None, query_kwargs: Mapping[str, Any]) -> bool:
    return _split_query_call(query, query_kwargs)[0].limit == 0


def _plan_gdf_dispatch(
    source_obj: Any, query: Any, options: Mapping[str, Any]
) -> tuple[ColumnarFormat | None, bool, dict[str, Any]]:
    """Return the columnar format to read, whether rows may replace it, and the query options."""
    requested, query_kwargs = _resolve_requested_format(options)
    mode = requested.strip().lower() if requested is not None else None
    rows_may_replace = mode == "auto"
    if rows_may_replace:
        columnar_format: ColumnarFormat | None = "arrow" if _can_try_auto_arrow(source_obj) else None
    else:
        columnar_format = _requested_columnar_format(mode, owner=type(source_obj).__name__)
    if _requests_no_rows(query, query_kwargs):
        columnar_format = None
    return columnar_format, rows_may_replace, query_kwargs


def source_to_geodataframe(source_obj: Any, query: Any, options: Mapping[str, Any]) -> Any:
    """Execute ``Source.to_geodataframe`` with ``format='auto'|'arrow'|'parquet'|'json'``."""
    columnar_format, rows_may_replace, query_kwargs = _plan_gdf_dispatch(source_obj, query, options)
    if columnar_format is not None:
        from .geopandas import arrow_to_geodataframe

        if source_obj.descriptor.protocol == "grpc" and columnar_format == "arrow":
            return arrow_to_geodataframe(source_to_arrow(source_obj, query, query_kwargs))
        try:
            return arrow_to_geodataframe(_read_columnar_table(source_obj, columnar_format, query, query_kwargs))
        except HonuaHttpError as exc:
            if not rows_may_replace or exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
    return source_obj._collect(query, **query_kwargs).to_geodataframe()


async def async_source_to_geodataframe(source_obj: Any, query: Any, options: Mapping[str, Any]) -> Any:
    """Execute ``AsyncSource.to_geodataframe`` with ``format='auto'|'arrow'|'parquet'|'json'``."""
    columnar_format, rows_may_replace, query_kwargs = _plan_gdf_dispatch(source_obj, query, options)
    if columnar_format is not None:
        from .geopandas import arrow_to_geodataframe

        if source_obj.descriptor.protocol == "grpc" and columnar_format == "arrow":
            return arrow_to_geodataframe(await async_source_to_arrow(source_obj, query, query_kwargs))
        try:
            table = await _read_columnar_table_async(source_obj, columnar_format, query, query_kwargs)
            return arrow_to_geodataframe(table)
        except HonuaHttpError as exc:
            if not rows_may_replace or exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
    return (await source_obj._collect(query, **query_kwargs)).to_geodataframe()


def source_to_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> "pa.Table":
    """Fetch a :class:`pyarrow.Table` from a sync :class:`Source`."""
    from .arrow import result_to_arrow

    if source_obj.descriptor.protocol == _FEATURE_SERVICE_PROTOCOL and not _requests_no_rows(query, query_kwargs):
        try:
            return _read_columnar_table(source_obj, "arrow", query, query_kwargs)
        except HonuaHttpError as exc:
            if exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
    return result_to_arrow(source_obj._collect(query, **query_kwargs))


async def async_source_to_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> "pa.Table":
    """Fetch a :class:`pyarrow.Table` from an :class:`AsyncSource`."""
    from .arrow import result_to_arrow

    if source_obj.descriptor.protocol == _FEATURE_SERVICE_PROTOCOL and not _requests_no_rows(query, query_kwargs):
        try:
            return await _read_columnar_table_async(source_obj, "arrow", query, query_kwargs)
        except HonuaHttpError as exc:
            if exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
    return result_to_arrow(await source_obj._collect(query, **query_kwargs))


def source_iter_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> Iterator["pa.Table"]:
    """Yield paginated GeoArrow tables from a synchronous :class:`Source`."""
    if source_obj.descriptor.protocol == "grpc":
        from ._source_grpc import grpc_iter_arrow_sync

        resolved, timeout, _, _ = _split_query_call(query, query_kwargs)
        return grpc_iter_arrow_sync(source_obj, resolved, timeout=timeout)
    service_ref, layer_id, where, options = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
    if options.get("limit") == 0:
        return iter(())
    return ArrowPager(source_obj._client, service_ref, layer_id).iter_pages(where=where, options=options)


async def _no_tables() -> AsyncGenerator["pa.Table", None]:
    nothing: tuple["pa.Table", ...] = ()
    for table in nothing:
        yield table


def async_source_iter_arrow(
    source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]
) -> AsyncGenerator["pa.Table", None]:
    """Yield paginated GeoArrow tables from an :class:`AsyncSource`."""
    if source_obj.descriptor.protocol == "grpc":
        from ._source_grpc import grpc_iter_arrow_async

        resolved, timeout, _, _ = _split_query_call(query, query_kwargs)
        return grpc_iter_arrow_async(source_obj, resolved, timeout=timeout)
    service_ref, layer_id, where, options = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
    if options.get("limit") == 0:
        return _no_tables()
    return AsyncArrowPager(source_obj._client, service_ref, layer_id).iter_pages(where=where, options=options)


def source_to_polars(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> Any:
    """Fetch features from a sync :class:`Source` as a Polars ``DataFrame``."""
    from .arrow import arrow_to_polars

    return arrow_to_polars(source_to_arrow(source_obj, query, query_kwargs))


async def async_source_to_polars(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> Any:
    """Fetch features from an :class:`AsyncSource` as a Polars ``DataFrame``."""
    from .arrow import arrow_to_polars

    return arrow_to_polars(await async_source_to_arrow(source_obj, query, query_kwargs))


def source_to_duckdb(source_obj: Any, query: Any, options: Mapping[str, Any]) -> Any:
    """Fetch features from a sync :class:`Source` as a DuckDB relation."""
    from .arrow import arrow_to_duckdb

    kw = dict(options)
    connection = kw.pop("connection", None)
    table_name = kw.pop("table_name", None)
    return arrow_to_duckdb(source_to_arrow(source_obj, query, kw), connection=connection, table_name=table_name)


async def async_source_to_duckdb(source_obj: Any, query: Any, options: Mapping[str, Any]) -> Any:
    """Fetch features from an :class:`AsyncSource` as a DuckDB relation."""
    from .arrow import arrow_to_duckdb

    kw = dict(options)
    connection = kw.pop("connection", None)
    table_name = kw.pop("table_name", None)
    return arrow_to_duckdb(
        await async_source_to_arrow(source_obj, query, kw), connection=connection, table_name=table_name
    )


def _split_explore_kwargs(kwargs: Mapping[str, Any]) -> tuple[dict[str, Any], str, dict[str, Any]]:
    query_keys = set(QueryOptions.__annotations__) | {"format", "source"}
    query_kw: dict[str, Any] = {}
    viz_kw: dict[str, Any] = {}
    renderer = "auto"
    for key, value in kwargs.items():
        if key in _VIZ_OPTION_KEYS:
            renderer = str(value)
        elif key in query_keys:
            query_kw[key] = value
        else:
            viz_kw[key] = value
    return query_kw, renderer, viz_kw


def source_explore(source_obj: Any, query: Any, kwargs: Mapping[str, Any]) -> Any:
    """Query a sync :class:`Source` and render an interactive map preview."""
    from ._notebook import _VIZ_INSTALL_MESSAGE, explore_geodataframe

    query_kw, renderer, viz_kw = _split_explore_kwargs(kwargs)
    try:
        gdf = source_to_geodataframe(source_obj, query, query_kw)
    except ImportError as exc:
        raise ImportError(_VIZ_INSTALL_MESSAGE) from exc
    return explore_geodataframe(gdf, renderer=renderer, viz_kwargs=viz_kw)


async def async_source_explore(source_obj: Any, query: Any, kwargs: Mapping[str, Any]) -> Any:
    """Query an :class:`AsyncSource` and render an interactive map preview."""
    from ._notebook import _VIZ_INSTALL_MESSAGE, explore_geodataframe

    query_kw, renderer, viz_kw = _split_explore_kwargs(kwargs)
    try:
        gdf = await async_source_to_geodataframe(source_obj, query, query_kw)
    except ImportError as exc:
        raise ImportError(_VIZ_INSTALL_MESSAGE) from exc
    return explore_geodataframe(gdf, renderer=renderer, viz_kwargs=viz_kw)
