"""Columnar Arrow/Parquet dispatch helpers shared by ``Source`` and ``AsyncSource``."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, cast

from .models import Query, ServiceAddress, SourceDescriptor
from .models._sources import _service_reference

_FEATURE_SERVICE_PROTOCOL = "geoservices-feature-service"
_ROW_SOURCES = frozenset({"features", "geojson", "result"})
_COLUMNAR_SOURCES = frozenset({"arrow", "parquet"})


def resolve_columnar_dispatch(
    client: Any,
    source_mode: str | None,
    *,
    owner: str,
) -> Callable[..., Any] | None:
    """Validate ``to_geodataframe(..., source=...)`` and return the bound client method or ``None``."""
    if source_mode is None:
        return None
    mode = source_mode.strip().lower()
    if mode in _ROW_SOURCES:
        return None
    if mode not in _COLUMNAR_SOURCES:
        raise ValueError(
            f"Unsupported {owner}.to_geodataframe source {source_mode!r}. "
            "Expected one of: 'arrow', 'parquet', 'features', 'geojson', 'result'."
        )
    method_name = "query_arrow" if mode == "arrow" else "query_parquet"
    method = getattr(client, method_name, None)
    if not callable(method):
        client_hint = "AsyncHonuaClient" if owner == "AsyncSource" else "HonuaClient"
        raise TypeError(
            f"Bound client does not expose {method_name}(); use {client_hint} for source={mode!r}."
        )
    return cast(Callable[..., Any], method)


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
        "out_fields": resolved.out_fields if resolved.out_fields is not None else "*",
        "return_geometry": resolved.return_geometry,
    }
    if resolved.out_sr is not None:
        options["out_sr"] = resolved.out_sr
    if extra_params:
        options["extra_params"] = extra_params
    if timeout is not None:
        options["timeout"] = timeout
    if extra_headers is not None:
        options["extra_headers"] = extra_headers
    return service_ref, layer_id, where, options
