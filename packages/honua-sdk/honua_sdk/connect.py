"""Zero-boilerplate connection front door for Honua servers and standalone geospatial sources."""

from __future__ import annotations

import re
from collections.abc import Callable, Coroutine, Generator, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Generic, TypedDict, TypeVar, Unpack
from urllib.parse import urlsplit, urlunsplit

from ._connect_source_handles import (
    AsyncConnectedSource,
    ConnectedSource,
    _build_standalone_async_client,
    _build_standalone_sync_client,
    _filter_persistent_query_params,
)
from ._connect_source_probe import (
    ConnectedSourceProtocol,
    SourceInspection,
    _classify_json_probe,
    _detect_static_source_hint,
    _validate_source_url,
)
from ._masked_printing import print_without_credentials
from .async_client import AsyncHonuaClient as _AsyncHonuaClient
from .client import HonuaClient as _HonuaClient
from .errors import HonuaHttpError, HonuaResponseError
from .models import DataPlaneCapabilities

if TYPE_CHECKING:
    import httpx

    from .async_client import AsyncHonuaClient
    from .auth import AuthProvider
    from .client import HonuaClient

_CAPABILITIES_PATH = "/api/v1/capabilities"
_CAPABILITIES_MANIFEST_PATH = "/api/v1/capabilities/manifest"
_OGC_FEATURES_LANDING_PATH = "/ogc/features"
_HTTP_NOT_FOUND = 404

_ENDPOINT_SUFFIX_RE = re.compile(
    r"(?:"
    r"/rest/services(?:/.*)?/(?:FeatureServer|MapServer|ImageServer|VectorTileServer)(?:/\d+)?|"
    r"/rest/services|"
    r"/ogc/(?:features|styles|tiles|maps|records|processes|coverages)(?:/.*)?|"
    r"/odata(?:/.*)?|"
    r"/stac(?:/.*)?|"
    r"/wfs|"
    r"/wms|"
    r"/wmts|"
    r"/wcs|"
    r"/api/v1/capabilities(?:/manifest)?"
    r")/?$",
    re.IGNORECASE,
)

_CLIENT_OPTION_KEYS = frozenset(
    {
        "timeout",
        "api_key",
        "bearer_token",
        "auth_provider",
        "follow_redirects",
        "client",
        "transport",
        "max_retries",
        "allow_insecure_http",
        "grpc_target",
    }
)


class _BaseConnectOptions(TypedDict, total=False):
    timeout: float
    api_key: str | None
    bearer_token: str | None
    auth_provider: "AuthProvider | None"
    follow_redirects: bool
    max_retries: int
    allow_insecure_http: bool
    grpc_target: str | None


class ConnectOptions(_BaseConnectOptions, total=False):
    """Keyword options accepted by :func:`connect` and :func:`connect_source`."""

    client: "httpx.Client | None"
    transport: "httpx.BaseTransport | None"


class AsyncConnectOptions(_BaseConnectOptions, total=False):
    """Keyword options accepted by :func:`async_connect` and :func:`async_connect_source`."""

    client: "httpx.AsyncClient | None"
    transport: "httpx.AsyncBaseTransport | None"


def _normalize_connect_url(url: str) -> str:
    """Validate and normalize a server or endpoint URL to its Honua root URL."""
    raw = url.strip()
    if not raw:
        raise ValueError("url must be a non-empty HTTP or HTTPS URL.")
    parts = urlsplit(raw)
    if parts.username is not None or parts.password is not None:
        raise ValueError("connect() url must not embed credentials; pass api_key= or auth_provider= instead.")
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("url must use http:// or https:// with a valid hostname.")
    if parts.query or parts.fragment:
        raise ValueError("connect() url must not include query parameters or fragments.")
    cleaned_path = _ENDPOINT_SUFFIX_RE.sub("", parts.path).rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, cleaned_path, "", ""))


def _checked_connect_options(options: Mapping[str, Any], *, caller: str) -> dict[str, Any]:
    unexpected = sorted(set(options) - _CLIENT_OPTION_KEYS)
    if unexpected:
        raise TypeError(f"{caller}() got an unexpected keyword argument {unexpected[0]!r}")
    return dict(options)


def _capabilities_from_manifest(payload: Mapping[str, Any]) -> DataPlaneCapabilities:
    """Build :class:`DataPlaneCapabilities` from a ``/api/v1/capabilities/manifest`` response."""
    return DataPlaneCapabilities.from_manifest(payload)


def _merge_ogc_discovery(
    capabilities: DataPlaneCapabilities,
    ogc_landing: Mapping[str, Any] | None,
) -> DataPlaneCapabilities:
    return capabilities.with_ogc_landing(ogc_landing)


def _extract_grpc_target(capabilities: DataPlaneCapabilities) -> str | None:
    raw = capabilities.raw
    for key in ("grpcTarget", "grpc_target", "grpcEndpoint", "grpc_endpoint"):
        value = raw.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    endpoints = raw.get("endpoints")
    if isinstance(endpoints, Mapping):
        grpc_val = endpoints.get("grpc")
        if isinstance(grpc_val, str) and grpc_val.strip():
            return grpc_val.strip()
    return None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class _ProbeOptions:
    """Per-call HTTP options and policy shared by capability probes."""

    params: Mapping[str, Any] | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None
    require_honua: bool = True


def _get_json_or_none_sync(
    client: HonuaClient,
    path: str,
    options: _ProbeOptions | None = None,
) -> dict[str, Any] | None:
    opts = options or _ProbeOptions()
    try:
        return client._request_json(
            "GET", path, params=opts.params, timeout=opts.timeout, extra_headers=opts.extra_headers
        )
    except HonuaHttpError as exc:
        if exc.status_code == _HTTP_NOT_FOUND:
            return None
        raise


async def _get_json_or_none_async(
    client: AsyncHonuaClient,
    path: str,
    options: _ProbeOptions | None = None,
) -> dict[str, Any] | None:
    opts = options or _ProbeOptions()
    try:
        return await client._request_json(
            "GET", path, params=opts.params, timeout=opts.timeout, extra_headers=opts.extra_headers
        )
    except HonuaHttpError as exc:
        if exc.status_code == _HTTP_NOT_FOUND:
            return None
        raise


def _landing_json_or_none_sync(client: HonuaClient, path: str) -> dict[str, Any] | None:
    """Fetch the resource a user pasted. A web page is a valid answer that says nothing about its protocol."""
    try:
        return _get_json_or_none_sync(client, path)
    except HonuaResponseError:
        return None


async def _landing_json_or_none_async(client: AsyncHonuaClient, path: str) -> dict[str, Any] | None:
    """Async twin of :func:`_landing_json_or_none_sync`."""
    try:
        return await _get_json_or_none_async(client, path)
    except HonuaResponseError:
        return None


def _readiness_or_empty_sync(client: HonuaClient, options: _ProbeOptions | None = None) -> dict[str, Any]:
    opts = options or _ProbeOptions()
    try:
        return client.readiness(timeout=opts.timeout, extra_headers=opts.extra_headers)
    except HonuaHttpError as exc:
        if exc.status_code == _HTTP_NOT_FOUND:
            return {}
        raise


async def _readiness_or_empty_async(client: AsyncHonuaClient, options: _ProbeOptions | None = None) -> dict[str, Any]:
    opts = options or _ProbeOptions()
    try:
        return await client.readiness(timeout=opts.timeout, extra_headers=opts.extra_headers)
    except HonuaHttpError as exc:
        if exc.status_code == _HTTP_NOT_FOUND:
            return {}
        raise


def _not_a_honua_server(base_url: object) -> HonuaResponseError:
    return HonuaResponseError(
        _HTTP_NOT_FOUND,
        f"{base_url} did not answer as a Honua server. "
        f"Asked {_CAPABILITIES_PATH}, {_CAPABILITIES_MANIFEST_PATH}, /healthz/ready, "
        f"/rest/services?f=json, and {_OGC_FEATURES_LANDING_PATH}?f=json, and got HTTP 404 from each. "
        "Check the server URL, any base path prefix, and that the host is running Honua.",
    )


def _is_honua_discovery(
    readiness: Mapping[str, Any],
    catalog: Mapping[str, Any],
    ogc_landing: Mapping[str, Any] | None,
) -> bool:
    if readiness:
        return True
    services = catalog.get("services")
    if isinstance(services, Sequence) and not isinstance(services, str):
        return True
    return isinstance(ogc_landing, Mapping) and any(
        key in ogc_landing for key in ("links", "collections", "conformsTo", "title")
    )


def _merge_manifest_and_discovery(
    manifest: Mapping[str, Any],
    readiness: Mapping[str, Any],
    catalog: Mapping[str, Any],
) -> DataPlaneCapabilities:
    base = _capabilities_from_manifest(manifest)
    if not readiness and not catalog:
        return base
    discovered = DataPlaneCapabilities.from_discovery(readiness=readiness, catalog=catalog)
    merged_features = {**dict(discovered.features), **dict(base.features)}
    merged_protocols = frozenset(
        (*discovered.protocols, *(p for p in base.protocols if merged_features.get(p) is not False))
    )
    return DataPlaneCapabilities(
        server_version=base.server_version or discovered.server_version,
        release_channel=base.release_channel or discovered.release_channel,
        protocols=merged_protocols,
        features=merged_features,
        raw={**dict(base.raw), "readiness": dict(readiness), "catalog": dict(catalog)},
    )


def _probe_capabilities_sync(client: HonuaClient, options: _ProbeOptions | None = None) -> DataPlaneCapabilities:
    opts = options or _ProbeOptions()
    payload = _get_json_or_none_sync(client, _CAPABILITIES_PATH, options=opts)
    if payload is not None:
        return DataPlaneCapabilities.from_dict(payload)
    manifest = _get_json_or_none_sync(client, _CAPABILITIES_MANIFEST_PATH, options=opts)
    readiness = _readiness_or_empty_sync(client, options=opts)
    json_opts = replace(opts, params={"f": "json"})
    catalog = _get_json_or_none_sync(client, "/rest/services", json_opts) or {}
    if manifest is not None:
        return _merge_manifest_and_discovery(manifest, readiness, catalog)
    ogc_landing = _get_json_or_none_sync(client, _OGC_FEATURES_LANDING_PATH, json_opts)
    if opts.require_honua and not _is_honua_discovery(readiness, catalog, ogc_landing):
        raise _not_a_honua_server(client._base_url)
    caps = DataPlaneCapabilities.from_discovery(readiness=readiness, catalog=catalog)
    return _merge_ogc_discovery(caps, ogc_landing)


async def _probe_capabilities_async(
    client: AsyncHonuaClient,
    options: _ProbeOptions | None = None,
) -> DataPlaneCapabilities:
    opts = options or _ProbeOptions()
    payload = await _get_json_or_none_async(client, _CAPABILITIES_PATH, options=opts)
    if payload is not None:
        return DataPlaneCapabilities.from_dict(payload)
    manifest = await _get_json_or_none_async(client, _CAPABILITIES_MANIFEST_PATH, options=opts)
    readiness = await _readiness_or_empty_async(client, options=opts)
    json_opts = replace(opts, params={"f": "json"})
    catalog = await _get_json_or_none_async(client, "/rest/services", json_opts) or {}
    if manifest is not None:
        return _merge_manifest_and_discovery(manifest, readiness, catalog)
    ogc_landing = await _get_json_or_none_async(client, _OGC_FEATURES_LANDING_PATH, json_opts)
    if opts.require_honua and not _is_honua_discovery(readiness, catalog, ogc_landing):
        raise _not_a_honua_server(client._base_url)
    caps = DataPlaneCapabilities.from_discovery(readiness=readiness, catalog=catalog)
    return _merge_ogc_discovery(caps, ogc_landing)


def connect(url: str, **options: Unpack[ConnectOptions]) -> "HonuaClient":
    """Connect to a Honua server, probe capabilities, and return a configured :class:`HonuaClient`."""
    server_url = _normalize_connect_url(url)
    client_kwargs = _checked_connect_options(options, caller="connect")
    client = _HonuaClient(server_url, **client_kwargs)
    succeeded = False
    try:
        capabilities = _probe_capabilities_sync(client)
        client._discovered_capabilities = capabilities
        client._default_grpc_target = client._configured_grpc_target or _extract_grpc_target(capabilities)
        succeeded = True
        return client
    finally:
        if not succeeded:
            client.close()


def connect_source(url: str, **options: Unpack[ConnectOptions]) -> ConnectedSource:
    """Connect to any Honua server or standalone STAC/COG/PMTiles/GeoParquet/WFS/OData/OGC URL."""
    parsed = _validate_source_url(url)
    client_kwargs = _checked_connect_options(options, caller="connect_source")
    hint = _detect_static_source_hint(parsed)
    if hint is not None:
        hint_opts = {
            **client_kwargs,
            "_default_params": _filter_persistent_query_params(
                parsed.query_params, protocol=hint.protocol
            ),
        }
        hint_client = _build_standalone_sync_client(hint.base_url, hint_opts, hint.endpoint_root)
        hint_client._default_grpc_target = hint_client._configured_grpc_target
        return ConnectedSource(hint_client, hint)

    probe_opts = {**client_kwargs, "_default_params": _filter_persistent_query_params(parsed.query_params)}
    origin_client = _build_standalone_sync_client(parsed.origin, probe_opts)
    try:
        landing = _landing_json_or_none_sync(origin_client, parsed.path or "/")
        if isinstance(landing, Mapping):
            classified = _classify_json_probe(parsed, landing)
            if classified is not None:
                origin_client._endpoint_root = classified.endpoint_root
                origin_client._default_grpc_target = origin_client._configured_grpc_target
                return ConnectedSource(origin_client, classified)
    except BaseException:
        origin_client.close()
        raise
    origin_client.close()

    base_url = parsed.base_url
    client = _HonuaClient(base_url, **client_kwargs)
    succeeded = False
    try:
        capabilities = _probe_capabilities_sync(client)
        client._discovered_capabilities = capabilities
        client._default_grpc_target = client._configured_grpc_target or _extract_grpc_target(capabilities)
        inspection = SourceInspection(
            protocol="honua-server",
            url=parsed.raw,
            base_url=base_url,
            capabilities=capabilities,
        )
        succeeded = True
        return ConnectedSource(client, inspection)
    finally:
        if not succeeded:
            client.close()


_OpenT = TypeVar("_OpenT")


class _DualAsyncHandle(Coroutine[Any, Any, _OpenT], Generic[_OpenT]):
    """Dual coroutine and async context manager shared by async connect front doors."""

    def __init__(self, opener: Callable[[], Coroutine[Any, Any, _OpenT]]) -> None:
        self._opener = opener
        self._value: _OpenT | None = None
        self._coro: Coroutine[Any, Any, _OpenT] | None = None

    def _get_coro(self) -> Coroutine[Any, Any, _OpenT]:
        if self._coro is None:
            self._coro = self._opener()
        return self._coro

    def send(self, value: Any) -> Any:
        return self._get_coro().send(value)

    def throw(self, *args: Any) -> Any:
        return self._get_coro().throw(*args)

    def close(self) -> None:
        if self._coro is not None:
            self._coro.close()

    def __await__(self) -> Generator[Any, None, _OpenT]:
        return self._get_coro().__await__()

    async def __aenter__(self) -> _OpenT:
        self._value = await self._opener()
        return self._value

    async def __aexit__(self, *_exc_info: object) -> None:
        if self._value is not None:
            value = self._value
            self._value = None
            await value.close()  # type: ignore[attr-defined]


async def _async_open_client(url: str, options: AsyncConnectOptions) -> "_AsyncHonuaClient":
    server_url = _normalize_connect_url(url)
    client_kwargs = _checked_connect_options(options, caller="async_connect")
    client = _AsyncHonuaClient(server_url, **client_kwargs)
    succeeded = False
    try:
        capabilities = await _probe_capabilities_async(client)
        client._discovered_capabilities = capabilities
        client._default_grpc_target = client._configured_grpc_target or _extract_grpc_target(capabilities)
        succeeded = True
        return client
    finally:
        if not succeeded:
            await client.close()


async def _async_open_source(url: str, options: AsyncConnectOptions) -> AsyncConnectedSource:
    parsed = _validate_source_url(url)
    client_kwargs = _checked_connect_options(options, caller="async_connect_source")
    hint = _detect_static_source_hint(parsed)
    if hint is not None:
        hint_opts = {
            **client_kwargs,
            "_default_params": _filter_persistent_query_params(parsed.query_params, protocol=hint.protocol),
        }
        hint_client = _build_standalone_async_client(hint.base_url, hint_opts, hint.endpoint_root)
        hint_client._default_grpc_target = hint_client._configured_grpc_target
        return AsyncConnectedSource(hint_client, hint)

    probe_opts = {**client_kwargs, "_default_params": _filter_persistent_query_params(parsed.query_params)}
    origin_client = _build_standalone_async_client(parsed.origin, probe_opts)
    try:
        landing = await _landing_json_or_none_async(origin_client, parsed.path or "/")
        if isinstance(landing, Mapping):
            classified = _classify_json_probe(parsed, landing)
            if classified is not None:
                origin_client._endpoint_root = classified.endpoint_root
                origin_client._default_grpc_target = origin_client._configured_grpc_target
                return AsyncConnectedSource(origin_client, classified)
    except BaseException:
        await origin_client.close()
        raise
    await origin_client.close()

    base_url = parsed.base_url
    client = _AsyncHonuaClient(base_url, **client_kwargs)
    succeeded = False
    try:
        capabilities = await _probe_capabilities_async(client)
        client._discovered_capabilities = capabilities
        client._default_grpc_target = client._configured_grpc_target or _extract_grpc_target(capabilities)
        inspection = SourceInspection(
            protocol="honua-server",
            url=parsed.raw,
            base_url=base_url,
            capabilities=capabilities,
        )
        succeeded = True
        return AsyncConnectedSource(client, inspection)
    finally:
        if not succeeded:
            await client.close()


def async_connect(url: str, **options: Unpack[AsyncConnectOptions]) -> _DualAsyncHandle["_AsyncHonuaClient"]:
    """Connect asynchronously to a Honua server, returning an awaitable async context manager."""
    return _DualAsyncHandle(lambda: _async_open_client(url, options))


def async_connect_source(url: str, **options: Unpack[AsyncConnectOptions]) -> _DualAsyncHandle[AsyncConnectedSource]:
    """Connect asynchronously to any Honua server or standalone geospatial source URL."""
    return _DualAsyncHandle(lambda: _async_open_source(url, options))


__all__ = [
    "AsyncConnectOptions",
    "AsyncConnectedSource",
    "ConnectOptions",
    "ConnectedSource",
    "ConnectedSourceProtocol",
    "SourceInspection",
    "async_connect",
    "async_connect_source",
    "connect",
    "connect_source",
]
