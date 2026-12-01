"""Zero-boilerplate connection front door for Honua servers."""

from __future__ import annotations

import re
from collections.abc import Coroutine, Generator, Mapping, Sequence
from typing import TYPE_CHECKING, Any, TypedDict, Unpack
from urllib.parse import urlsplit, urlunsplit

from .async_client import AsyncHonuaClient as _AsyncHonuaClient
from .client import HonuaClient as _HonuaClient
from .errors import HonuaHttpError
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
    r"/rest/services(?:/.*)?/(?:FeatureServer|MapServer|ImageServer)(?:/\d+)?|"
    r"/rest/services|"
    r"/ogc/features(?:/collections(?:/.*)?)?|"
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
    }
)
_CONNECT_OPTION_KEYS = _CLIENT_OPTION_KEYS | {"grpc_target"}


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
    """Keyword options accepted by :func:`connect`."""

    client: "httpx.Client | None"
    transport: "httpx.BaseTransport | None"


class AsyncConnectOptions(_BaseConnectOptions, total=False):
    """Keyword options accepted by :func:`async_connect`."""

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


def _split_connect_options(
    options: Mapping[str, Any],
    *,
    caller: str,
) -> tuple[dict[str, Any], str | None]:
    unexpected = sorted(set(options) - _CONNECT_OPTION_KEYS)
    if unexpected:
        raise TypeError(f"{caller}() got an unexpected keyword argument {unexpected[0]!r}")
    client_kwargs = {key: value for key, value in options.items() if key in _CLIENT_OPTION_KEYS}
    raw_target = options.get("grpc_target")
    grpc_target = str(raw_target).strip() if isinstance(raw_target, str) and raw_target.strip() else None
    return client_kwargs, grpc_target


def _capabilities_from_manifest(payload: Mapping[str, Any]) -> DataPlaneCapabilities:
    """Build :class:`DataPlaneCapabilities` from a ``/api/v1/capabilities/manifest`` response."""
    raw_caps = payload.get("capabilities")
    protocols: list[str] = []
    features: dict[str, bool] = {}
    if isinstance(raw_caps, Sequence) and not isinstance(raw_caps, str):
        for entry in raw_caps:
            if isinstance(entry, str):
                protocols.append(entry)
            elif isinstance(entry, Mapping):
                key = entry.get("key") or entry.get("name") or entry.get("id")
                enabled = bool(entry.get("enabled", True))
                if isinstance(key, str) and key:
                    features[key] = enabled
                    if enabled:
                        protocols.append(key)
    synthesized: dict[str, Any] = dict(payload)
    if protocols and "protocols" not in synthesized:
        synthesized["protocols"] = protocols
    if features and "features" not in synthesized:
        synthesized["features"] = features
    return DataPlaneCapabilities.from_dict(synthesized)


def _merge_ogc_discovery(
    capabilities: DataPlaneCapabilities,
    ogc_landing: Mapping[str, Any] | None,
) -> DataPlaneCapabilities:
    if not ogc_landing:
        return capabilities
    merged_protocols = frozenset((*capabilities.protocols, "ogc-features"))
    merged_features = {**dict(capabilities.features), "ogc-features": True}
    merged_raw = {**dict(capabilities.raw), "ogc": dict(ogc_landing)}
    return DataPlaneCapabilities(
        server_version=capabilities.server_version,
        release_channel=capabilities.release_channel,
        protocols=merged_protocols,
        features=merged_features,
        raw=merged_raw,
    )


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


def _get_json_or_none_sync(
    client: HonuaClient,
    path: str,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        return client._request_json("GET", path, params=params)
    except HonuaHttpError as exc:
        if exc.status_code == _HTTP_NOT_FOUND:
            return None
        raise


async def _get_json_or_none_async(
    client: AsyncHonuaClient,
    path: str,
    params: Mapping[str, Any] | None = None,
) -> dict[str, Any] | None:
    try:
        return await client._request_json("GET", path, params=params)
    except HonuaHttpError as exc:
        if exc.status_code == _HTTP_NOT_FOUND:
            return None
        raise


def _probe_capabilities_sync(client: HonuaClient) -> DataPlaneCapabilities:
    payload = _get_json_or_none_sync(client, _CAPABILITIES_PATH)
    if payload is not None:
        return DataPlaneCapabilities.from_dict(payload)
    manifest = _get_json_or_none_sync(client, _CAPABILITIES_MANIFEST_PATH)
    if manifest is not None:
        return _capabilities_from_manifest(manifest)
    readiness = _get_json_or_none_sync(client, "/healthz/ready") or {}
    catalog = _get_json_or_none_sync(client, "/rest/services", {"f": "json"}) or {}
    ogc_landing = _get_json_or_none_sync(client, _OGC_FEATURES_LANDING_PATH, {"f": "json"})
    caps = DataPlaneCapabilities.from_discovery(readiness=readiness, catalog=catalog)
    return _merge_ogc_discovery(caps, ogc_landing)


async def _probe_capabilities_async(client: AsyncHonuaClient) -> DataPlaneCapabilities:
    payload = await _get_json_or_none_async(client, _CAPABILITIES_PATH)
    if payload is not None:
        return DataPlaneCapabilities.from_dict(payload)
    manifest = await _get_json_or_none_async(client, _CAPABILITIES_MANIFEST_PATH)
    if manifest is not None:
        return _capabilities_from_manifest(manifest)
    readiness = await _get_json_or_none_async(client, "/healthz/ready") or {}
    catalog = await _get_json_or_none_async(client, "/rest/services", {"f": "json"}) or {}
    ogc_landing = await _get_json_or_none_async(client, _OGC_FEATURES_LANDING_PATH, {"f": "json"})
    caps = DataPlaneCapabilities.from_discovery(readiness=readiness, catalog=catalog)
    return _merge_ogc_discovery(caps, ogc_landing)


def connect(url: str, **options: Unpack[ConnectOptions]) -> "HonuaClient":
    """Connect to a Honua server, probe capabilities, and return a configured :class:`HonuaClient`."""
    server_url = _normalize_connect_url(url)
    client_kwargs, grpc_target = _split_connect_options(options, caller="connect")
    client = _HonuaClient(server_url, **client_kwargs)
    succeeded = False
    try:
        capabilities = _probe_capabilities_sync(client)
        client._discovered_capabilities = capabilities
        client._default_grpc_target = grpc_target or _extract_grpc_target(capabilities)
        succeeded = True
        return client
    finally:
        if not succeeded:
            client.close()


class _AsyncConnectHandle(Coroutine[Any, Any, "_AsyncHonuaClient"]):
    """Dual coroutine and async context manager returned by :func:`async_connect`."""

    def __init__(self, url: str, options: AsyncConnectOptions) -> None:
        self._url = url
        self._options = options
        self._client: _AsyncHonuaClient | None = None
        self._coro: Coroutine[Any, Any, _AsyncHonuaClient] | None = None

    async def _open(self) -> "_AsyncHonuaClient":
        server_url = _normalize_connect_url(self._url)
        client_kwargs, grpc_target = _split_connect_options(self._options, caller="async_connect")
        client = _AsyncHonuaClient(server_url, **client_kwargs)
        succeeded = False
        try:
            capabilities = await _probe_capabilities_async(client)
            client._discovered_capabilities = capabilities
            client._default_grpc_target = grpc_target or _extract_grpc_target(capabilities)
            succeeded = True
            return client
        finally:
            if not succeeded:
                await client.close()

    def _get_coro(self) -> Coroutine[Any, Any, "_AsyncHonuaClient"]:
        if self._coro is None:
            self._coro = self._open()
        return self._coro

    def send(self, value: Any) -> Any:
        return self._get_coro().send(value)

    def throw(self, *args: Any) -> Any:
        return self._get_coro().throw(*args)

    def close(self) -> None:
        if self._coro is not None:
            self._coro.close()

    def __await__(self) -> Generator[Any, None, "_AsyncHonuaClient"]:
        return self._get_coro().__await__()

    async def __aenter__(self) -> "_AsyncHonuaClient":
        self._client = await self._open()
        return self._client

    async def __aexit__(self, *_exc_info: object) -> None:
        if self._client is not None:
            client = self._client
            self._client = None
            await client.close()


def async_connect(url: str, **options: Unpack[AsyncConnectOptions]) -> "_AsyncConnectHandle":
    """Connect asynchronously to a Honua server, returning an awaitable async context manager."""
    return _AsyncConnectHandle(url, options)


__all__ = [
    "AsyncConnectOptions",
    "ConnectOptions",
    "async_connect",
    "connect",
]
