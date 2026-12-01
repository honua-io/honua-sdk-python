"""Columnar Arrow/Parquet dispatch and front-door Source helpers."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypedDict, cast
from urllib.parse import urlsplit

from ._arrow_pager import ArrowPager, AsyncArrowPager
from .errors import HonuaHttpError
from .models import Query, ServiceAddress, SourceDescriptor, SourceLocator, normalize_protocol
from .models._sources import _service_reference

if TYPE_CHECKING:
    import pyarrow as pa

_FEATURE_SERVICE_PROTOCOL = "geoservices-feature-service"
_ROW_SOURCES = frozenset({"features", "geojson", "result", "json"})
_COLUMNAR_SOURCES = frozenset({"arrow", "parquet"})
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
    max_pages: int | None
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
        caps = getattr(client, "_discovered_capabilities", None)
        default_target = getattr(client, "_default_grpc_target", None)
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


def resolve_columnar_dispatch(
    client: Any,
    source_mode: str | None,
    *,
    owner: str,
) -> Callable[..., Any] | None:
    """Validate ``to_geodataframe(..., format=...|source=...)`` and return the bound client method or ``None``."""
    if source_mode is None:
        return None
    mode = source_mode.strip().lower()
    if mode in _ROW_SOURCES:
        return None
    if mode not in _COLUMNAR_SOURCES:
        raise ValueError(
            f"Unsupported {owner}.to_geodataframe source {source_mode!r}. "
            "Expected one of: 'auto', 'arrow', 'parquet', 'json', 'features', 'geojson', 'result'."
        )
    method_name = "query_arrow" if mode == "arrow" else "query_parquet"
    method = getattr(client, method_name, None)
    if not callable(method):
        client_hint = "AsyncHonuaClient" if owner == "AsyncSource" else "HonuaClient"
        raise TypeError(
            f"Bound client does not expose {method_name}(); use {client_hint} for format={mode!r}."
        )
    return cast(Callable[..., Any], method)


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
    if not callable(getattr(source_obj._client, "query_arrow", None)):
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
    """Build ``(service_ref, layer_id, where, options)`` for ``query_arrow`` / ``query_parquet``."""
    from ._query import feature_server_extra_params
    from .source import _coerce_query, _feature_query_for_source, _query_layer_id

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
    layer_id = _query_layer_id(descriptor) or 0
    where = feature_query.where or "1=1"
    extra_params = feature_server_extra_params(feature_query)
    if resolved.limit is not None:
        extra_params.setdefault("resultRecordCount", resolved.limit)
    options: dict[str, Any] = {
        "out_fields": resolved.fields if resolved.fields is not None else "*",
        "return_geometry": resolved.include_geometry,
    }
    if resolved.crs is not None:
        options["out_sr"] = resolved.crs
    if extra_params:
        options["extra_params"] = extra_params
    if timeout is not None:
        options["timeout"] = timeout
    if extra_headers is not None:
        options["extra_headers"] = extra_headers
    return service_ref, layer_id, where, options


def _plan_gdf_dispatch(
    source_obj: Any,
    query: Any,
    options: Mapping[str, Any],
) -> tuple[str, Callable[..., Any] | None, tuple[Any, ...] | None, dict[str, Any]]:
    owner = type(source_obj).__name__
    mode, query_kwargs = _resolve_requested_format(options)
    normalized = mode.strip().lower() if mode is not None else None
    if normalized == "auto":
        if _can_try_auto_arrow(source_obj):
            call = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
            return "auto_arrow", source_obj._client.query_arrow, call, query_kwargs
        return "row", None, None, query_kwargs
    if source_obj.descriptor.protocol == "grpc" and normalized == "arrow":
        return "grpc_arrow", None, None, query_kwargs
    method = resolve_columnar_dispatch(source_obj._client, mode, owner=owner)
    if method is not None:
        return "columnar", method, build_columnar_source_call(source_obj.descriptor, query, query_kwargs), query_kwargs
    return "row", None, None, query_kwargs


def source_to_geodataframe(source_obj: Any, query: Any, options: Mapping[str, Any]) -> Any:
    """Execute ``Source.to_geodataframe`` with ``format='auto'|'arrow'|'parquet'|'json'``."""
    kind, method, call, query_kwargs = _plan_gdf_dispatch(source_obj, query, options)
    if kind == "grpc_arrow":
        from .geopandas import arrow_to_geodataframe

        return arrow_to_geodataframe(source_to_arrow(source_obj, query, query_kwargs))
    if kind in {"auto_arrow", "columnar"} and method is not None and call is not None:
        service_ref, layer_id, where, call_opts = call
        try:
            table = method(service_ref, layer_id, where=where, **call_opts)
        except HonuaHttpError as exc:
            if kind != "auto_arrow" or exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
        else:
            from .geopandas import arrow_to_geodataframe

            return arrow_to_geodataframe(table)
    return source_obj.query(query, **query_kwargs).to_geodataframe()


async def async_source_to_geodataframe(source_obj: Any, query: Any, options: Mapping[str, Any]) -> Any:
    """Execute ``AsyncSource.to_geodataframe`` with ``format='auto'|'arrow'|'parquet'|'json'``."""
    kind, method, call, query_kwargs = _plan_gdf_dispatch(source_obj, query, options)
    if kind == "grpc_arrow":
        from .geopandas import arrow_to_geodataframe

        return arrow_to_geodataframe(await async_source_to_arrow(source_obj, query, query_kwargs))
    if kind in {"auto_arrow", "columnar"} and method is not None and call is not None:
        service_ref, layer_id, where, call_opts = call
        try:
            table = await method(service_ref, layer_id, where=where, **call_opts)
        except HonuaHttpError as exc:
            if kind != "auto_arrow" or exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
        else:
            from .geopandas import arrow_to_geodataframe

            return arrow_to_geodataframe(table)
    return (await source_obj.query(query, **query_kwargs)).to_geodataframe()


def source_to_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> "pa.Table":
    """Fetch a :class:`pyarrow.Table` from a sync :class:`Source`."""
    from .arrow import result_to_arrow

    if source_obj.descriptor.protocol == _FEATURE_SERVICE_PROTOCOL and callable(
        getattr(source_obj._client, "query_arrow", None)
    ):
        service_ref, layer_id, where, call_opts = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
        try:
            return cast("pa.Table", source_obj._client.query_arrow(service_ref, layer_id, where=where, **call_opts))
        except HonuaHttpError as exc:
            if exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
    return result_to_arrow(source_obj.query(query, **query_kwargs))


async def async_source_to_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> "pa.Table":
    """Fetch a :class:`pyarrow.Table` from an :class:`AsyncSource`."""
    from .arrow import result_to_arrow

    if source_obj.descriptor.protocol == _FEATURE_SERVICE_PROTOCOL and callable(
        getattr(source_obj._client, "query_arrow", None)
    ):
        service_ref, layer_id, where, call_opts = build_columnar_source_call(source_obj.descriptor, query, query_kwargs)
        try:
            return cast(
                "pa.Table", await source_obj._client.query_arrow(service_ref, layer_id, where=where, **call_opts)
            )
        except HonuaHttpError as exc:
            if exc.status_code not in _AUTO_FALLBACK_STATUSES:
                raise
    return result_to_arrow(await source_obj.query(query, **query_kwargs))


def _source_iter_arrow_args(
    descriptor: SourceDescriptor,
    query: Any,
    query_kwargs: Mapping[str, Any],
) -> tuple[str | ServiceAddress, int, str, dict[str, Any]]:
    from .source import _coerce_query

    kw = dict(query_kwargs)
    page_size = kw.pop("page_size", None)
    max_pages = kw.pop("max_pages", None)
    limit = kw.pop("limit", None)
    offset = kw.pop("offset", None)
    timeout = kw.pop("timeout", None)
    extra_headers = kw.pop("extra_headers", None)
    kw.pop("idempotency_key", None)
    resolved = _coerce_query(query, **kw)
    call_kwargs = {
        key: val
        for key, val in (("timeout", timeout), ("extra_headers", extra_headers))
        if val is not None
    }
    service_ref, layer_id, where, options = build_columnar_source_call(descriptor, resolved, call_kwargs)
    extra = dict(options.get("extra_params") or {})
    extra.pop("resultRecordCount", None)
    extra.pop("resultOffset", None)
    if extra:
        options["extra_params"] = extra
    else:
        options.pop("extra_params", None)
    for key, val in (
        ("page_size", page_size if page_size is not None else resolved.page_size),
        ("max_pages", max_pages if max_pages is not None else resolved.max_pages),
        ("limit", limit if limit is not None else resolved.limit),
        ("offset", offset if offset is not None else resolved.offset),
    ):
        if val is not None:
            options[key] = val
    return service_ref, layer_id, where, options


def source_iter_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> Iterator["pa.Table"]:
    """Yield paginated GeoArrow tables from a synchronous :class:`Source`."""
    if source_obj.descriptor.protocol == "grpc":
        from ._source_grpc import grpc_iter_arrow_sync
        from .source import _coerce_query

        kw = dict(query_kwargs)
        timeout = kw.pop("timeout", None)
        kw.pop("extra_headers", None)
        kw.pop("idempotency_key", None)
        return grpc_iter_arrow_sync(source_obj, _coerce_query(query, **kw), timeout=timeout)
    service_ref, layer_id, where, options = _source_iter_arrow_args(source_obj.descriptor, query, query_kwargs)
    return ArrowPager(source_obj._client, service_ref, layer_id).iter_pages(where=where, options=options)


def async_source_iter_arrow(source_obj: Any, query: Any, query_kwargs: Mapping[str, Any]) -> AsyncIterator["pa.Table"]:
    """Yield paginated GeoArrow tables from an :class:`AsyncSource`."""
    if source_obj.descriptor.protocol == "grpc":
        from ._source_grpc import grpc_iter_arrow_async
        from .source import _coerce_query

        kw = dict(query_kwargs)
        timeout = kw.pop("timeout", None)
        kw.pop("extra_headers", None)
        kw.pop("idempotency_key", None)
        return grpc_iter_arrow_async(source_obj, _coerce_query(query, **kw), timeout=timeout)
    service_ref, layer_id, where, options = _source_iter_arrow_args(source_obj.descriptor, query, query_kwargs)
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
