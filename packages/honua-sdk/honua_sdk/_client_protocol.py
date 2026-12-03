"""Typed structural protocols for the host-client transport surface.

Facade clients (for example :mod:`honua_sdk.geoprocessing`) need only a thin
slice of the bound :class:`~honua_sdk.client.HonuaClient` /
:class:`~honua_sdk.async_client.AsyncHonuaClient`: the low-level request
methods. Depending on these :class:`typing.Protocol` contracts instead of
``Any`` documents exactly what a facade requires from its host client and lets
the type checker verify it -- without leaking the full concrete client surface
or its private internals into the facade.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager, AbstractContextManager
from typing import Any, Protocol, TypedDict, Unpack, runtime_checkable

import httpx

from .models import ServiceAddress

Params = Mapping[str, Any] | None


def client_base_url(client: SupportsSyncRequest | SupportsAsyncRequest) -> httpx.URL:
    """Return the host client's public ``base_url`` property, falling back to ``_base_url``."""
    public = getattr(client, "base_url", None)
    if isinstance(public, httpx.URL):
        return public
    if isinstance(public, str):
        return httpx.URL(public)
    return client._base_url


class SupportsSyncRequest(Protocol):
    """The synchronous request surface a facade client depends on."""

    _base_url: httpx.URL

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]: ...

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        content: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response: ...


class SupportsAsyncRequest(Protocol):
    """The asynchronous request surface a facade client depends on."""

    _base_url: httpx.URL

    async def _request_json(
        self,
        method: str,
        path: str,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]: ...

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: Params = None,
        json_body: Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        data: Mapping[str, Any] | None = None,
        content: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> httpx.Response: ...


class ClientEventHookOptions(TypedDict, total=False):
    """Optional extensibility keyword arguments for client construction."""

    event_hooks: Mapping[str, Sequence[Callable[..., Any]]] | None


class ClientGrpcOptions(TypedDict, total=False):
    """Optional extensibility keyword arguments for ``client.grpc()``."""

    interceptors: Sequence[Any] | None


def extract_event_hooks(
    options: Mapping[str, Any],
    *,
    external_client: object | None,
) -> dict[str, tuple[Callable[..., Any], ...]] | None:
    """Validate and freeze caller-supplied ``event_hooks`` kwargs for client init."""
    unexpected = sorted(set(options) - {"event_hooks"})
    if unexpected:
        raise TypeError(f"Unexpected keyword argument {unexpected[0]!r}")
    raw = options.get("event_hooks")
    if raw is None:
        return None
    if external_client is not None:
        raise ValueError("Provide `event_hooks` only when not passing a pre-built `client`.")
    normalized: dict[str, tuple[Callable[..., Any], ...]] = {}
    for hook_name, callbacks in raw.items():
        if hook_name not in ("request", "response"):
            raise ValueError(f"Unsupported event_hooks key {hook_name!r}; expected 'request' or 'response'.")
        normalized[hook_name] = tuple(callbacks)
    return normalized


def merge_event_hooks(
    sdk_request_hook: Callable[..., Any],
    user_hooks: Mapping[str, Sequence[Callable[..., Any]]] | None,
) -> dict[str, list[Callable[..., Any]]]:
    """Merge SDK auth request hook ahead of any user-supplied httpx event hooks."""
    merged: dict[str, list[Callable[..., Any]]] = {"request": [sdk_request_hook]}
    if user_hooks:
        for hook_name, callbacks in user_hooks.items():
            merged.setdefault(hook_name, []).extend(callbacks)
    return merged


class StreamRequestOptions(TypedDict, total=False):
    """Optional keyword arguments accepted by ``stream_request(...)``."""

    params: Params
    headers: Mapping[str, str] | None
    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None
    follow_redirects: bool | None
    extensions: Mapping[str, Any] | None


@runtime_checkable
class SupportsSyncStream(SupportsSyncRequest, Protocol):
    """Sync host surface supporting bounded streaming HTTP responses."""

    def stream_request(
        self,
        method: str,
        path: str,
        **options: Unpack[StreamRequestOptions],
    ) -> AbstractContextManager[httpx.Response]: ...


@runtime_checkable
class SupportsAsyncStream(SupportsAsyncRequest, Protocol):
    """Async host surface supporting bounded streaming HTTP responses."""

    def stream_request(
        self,
        method: str,
        path: str,
        **options: Unpack[StreamRequestOptions],
    ) -> AbstractAsyncContextManager[httpx.Response]: ...


class SupportsSyncFeatureService(SupportsSyncRequest, Protocol):
    """Sync host surface a GeoServices FeatureServer facade depends on.

    Extends the bare request surface with the high-level FeatureServer
    convenience methods (``query_features`` / ``apply_edits``) that the
    facade delegates to on its bound client.
    """

    def query_features(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        *,
        where: str = "1=1",
        out_fields: str | Sequence[str] = "*",
        return_geometry: bool = True,
        extra_params: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]: ...

    def apply_edits(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        *,
        adds: Sequence[Mapping[str, Any]] | None = None,
        updates: Sequence[Mapping[str, Any]] | None = None,
        deletes: Sequence[int] | str | None = None,
        rollback_on_failure: bool = True,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]: ...


class SupportsSyncMapService(SupportsSyncRequest, Protocol):
    """Sync host surface a GeoServices MapServer facade depends on.

    Extends the bare request surface with the high-level ``export_map``
    convenience method the facade delegates to on its bound client.
    """

    def export_map(
        self,
        service_id: str | ServiceAddress,
        bbox: Sequence[float] | str,
        *,
        size: tuple[int, int] = (400, 400),
        image_format: str = "png",
        transparent: bool = True,
        dpi: int = 96,
        extra_params: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> bytes: ...


class SupportsAsyncFeatureService(SupportsAsyncRequest, Protocol):
    """Async host surface a GeoServices FeatureServer facade depends on.

    Extends the bare request surface with the high-level FeatureServer
    convenience methods (``query_features`` / ``apply_edits``) that the
    facade delegates to on its bound client.
    """

    async def query_features(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        *,
        where: str = "1=1",
        out_fields: str | Sequence[str] = "*",
        return_geometry: bool = True,
        extra_params: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]: ...

    async def apply_edits(
        self,
        service_id: str | ServiceAddress,
        layer_id: int,
        *,
        adds: Sequence[Mapping[str, Any]] | None = None,
        updates: Sequence[Mapping[str, Any]] | None = None,
        deletes: Sequence[int] | str | None = None,
        rollback_on_failure: bool = True,
        idempotency_key: str | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> dict[str, Any]: ...


class SupportsAsyncMapService(SupportsAsyncRequest, Protocol):
    """Async host surface a GeoServices MapServer facade depends on.

    Extends the bare request surface with the high-level ``export_map``
    convenience method the facade delegates to on its bound client.
    """

    async def export_map(
        self,
        service_id: str | ServiceAddress,
        bbox: Sequence[float] | str,
        *,
        size: tuple[int, int] = (400, 400),
        image_format: str = "png",
        transparent: bool = True,
        dpi: int = 96,
        extra_params: Mapping[str, Any] | None = None,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> bytes: ...
