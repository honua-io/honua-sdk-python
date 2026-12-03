"""Zero-boilerplate connection front door for Honua servers and standalone geospatial sources."""

from __future__ import annotations

import re
from collections.abc import Coroutine, Generator, Mapping, Sequence
from dataclasses import dataclass, field
from types import TracebackType
from typing import TYPE_CHECKING, Any, Literal, TypedDict, Unpack
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from .async_client import AsyncHonuaClient as _AsyncHonuaClient
from .client import HonuaClient as _HonuaClient
from .errors import HonuaHttpError
from .models import DataPlaneCapabilities

if TYPE_CHECKING:
    import httpx

    from .async_client import AsyncHonuaClient
    from .auth import AuthProvider
    from .client import HonuaClient
    from .cog import AsyncCogSession, CogSession
    from .ogc import AsyncHonuaOgcFeatures, HonuaOgcFeatures
    from .protocols.odata import AsyncODataClient, ODataClient
    from .protocols.pmtiles import AsyncPmtilesClient, PmtilesClient
    from .protocols.stac import AsyncStacClient, StacClient
    from .protocols.wfs import AsyncWfsClient, WfsClient
    from .source import AsyncSource, Source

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

_FEATURESERVER_RE = re.compile(
    r"^(?P<prefix>.*?)/rest/services/(?P<service>.+?)/FeatureServer(?:/(?P<layer>\d+))?/?$",
    re.IGNORECASE,
)
_OGC_COLLECTION_RE = re.compile(
    r"^(?P<prefix>.*?)(?:/ogc/features)?/collections/(?P<collection>[^/]+)(?:/items)?/?$",
    re.IGNORECASE,
)
_COG_EXTS = (".tif", ".tiff", ".cog")
_PMTILES_EXTS = (".pmtiles",)
_GEOPARQUET_EXTS = (".parquet", ".geoparquet")

ConnectedSourceProtocol = Literal[
    "honua-server",
    "geoservices-feature-service",
    "ogc-features",
    "stac",
    "odata",
    "wfs",
    "cog",
    "pmtiles",
    "geoparquet",
]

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
    """Keyword options accepted by :func:`connect` and :func:`connect_source`."""

    client: "httpx.Client | None"
    transport: "httpx.BaseTransport | None"


class AsyncConnectOptions(_BaseConnectOptions, total=False):
    """Keyword options accepted by :func:`async_connect` and :func:`async_connect_source`."""

    client: "httpx.AsyncClient | None"
    transport: "httpx.AsyncBaseTransport | None"


@dataclass(frozen=True)
class SourceInspection:
    """Metadata discovered when probing a standalone geospatial URL via :func:`connect_source`."""

    protocol: ConnectedSourceProtocol
    url: str
    base_url: str
    title: str | None = None
    service_id: str | None = None
    layer_id: int | None = None
    collection_id: str | None = None
    capabilities: DataPlaneCapabilities | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)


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


def _validate_source_url(url: str) -> tuple[str, str, str, dict[str, str]]:
    """Validate a standalone source URL (allowing query strings for WFS/signed URLs)."""
    raw = url.strip()
    if not raw:
        raise ValueError("url must be a non-empty HTTP or HTTPS URL.")
    parts = urlsplit(raw)
    if parts.username is not None or parts.password is not None:
        raise ValueError("connect_source() url must not embed credentials; pass api_key= or auth_provider= instead.")
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("url must use http:// or https:// with a valid hostname.")
    if parts.fragment:
        raise ValueError("connect_source() url must not include a URL fragment.")
    origin = urlunsplit((parts.scheme, parts.netloc, "", "", ""))
    query_map = {k.lower(): v for k, v in parse_qsl(parts.query, keep_blank_values=True)}
    return raw, origin, parts.path, query_map


_STATIC_EXT_PROTOCOLS: tuple[tuple[tuple[str, ...], ConnectedSourceProtocol], ...] = (
    (_COG_EXTS, "cog"),
    (_PMTILES_EXTS, "pmtiles"),
    (_GEOPARQUET_EXTS, "geoparquet"),
)


def _detect_protocol_path_hint(
    raw_url: str,
    origin: str,
    path: str,
    lower_path: str,
    query_map: Mapping[str, str],
) -> SourceInspection | None:
    if query_map.get("service", "").lower() == "wfs" or lower_path.endswith("/wfs"):
        prefix = path[: -len("/wfs")].rstrip("/") if lower_path.endswith("/wfs") else ""
        return SourceInspection(protocol="wfs", url=raw_url, base_url=f"{origin}{prefix}")
    if "/odata" in lower_path:
        prefix = path[: lower_path.index("/odata")].rstrip("/")
        return SourceInspection(protocol="odata", url=raw_url, base_url=f"{origin}{prefix}")
    if "/stac" in lower_path:
        prefix = path[: lower_path.index("/stac")].rstrip("/")
        return SourceInspection(protocol="stac", url=raw_url, base_url=f"{origin}{prefix}")
    ogc_match = _OGC_COLLECTION_RE.match(path)
    if ogc_match:
        prefix = ogc_match.group("prefix").rstrip("/")
        return SourceInspection(
            protocol="ogc-features",
            url=raw_url,
            base_url=f"{origin}{prefix}",
            collection_id=ogc_match.group("collection"),
        )
    if lower_path.endswith("/ogc/features"):
        prefix = path[: -len("/ogc/features")].rstrip("/")
        return SourceInspection(protocol="ogc-features", url=raw_url, base_url=f"{origin}{prefix}")
    return None


def _detect_static_source_hint(
    raw_url: str,
    origin: str,
    path: str,
    query_map: Mapping[str, str],
) -> SourceInspection | None:
    lower_path = path.rstrip("/").lower()
    for exts, proto in _STATIC_EXT_PROTOCOLS:
        if lower_path.endswith(exts):
            return SourceInspection(protocol=proto, url=raw_url, base_url=origin)

    fs_match = _FEATURESERVER_RE.match(path)
    if fs_match:
        prefix = fs_match.group("prefix").rstrip("/")
        layer_str = fs_match.group("layer")
        return SourceInspection(
            protocol="geoservices-feature-service",
            url=raw_url,
            base_url=f"{origin}{prefix}",
            service_id=fs_match.group("service"),
            layer_id=int(layer_str) if layer_str is not None else None,
        )

    return _detect_protocol_path_hint(raw_url, origin, path, lower_path, query_map)


def _classify_json_probe(
    raw_url: str,
    origin: str,
    path: str,
    payload: Mapping[str, Any],
) -> SourceInspection | None:
    title = str(payload["title"]) if isinstance(payload.get("title"), str) else None
    if isinstance(payload.get("stac_version"), str):
        base = f"{origin}{path.rstrip('/')}" if path.rstrip("/") else origin
        return SourceInspection(protocol="stac", url=raw_url, base_url=base, title=title, raw=dict(payload))
    if isinstance(payload.get("@odata.context"), str):
        base = f"{origin}{path.rstrip('/')}" if path.rstrip("/") else origin
        return SourceInspection(protocol="odata", url=raw_url, base_url=base, title=title, raw=dict(payload))
    links = payload.get("links")
    if isinstance(links, list) and any(
        isinstance(link, Mapping) and link.get("rel") in {"data", "conformance", "items"}
        for link in links
    ):
        base = f"{origin}{path.rstrip('/')}" if path.rstrip("/") else origin
        return SourceInspection(protocol="ogc-features", url=raw_url, base_url=base, title=title, raw=dict(payload))
    return None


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


class ConnectedSource:
    """Synchronous connection handle returned by :func:`connect_source`."""

    def __init__(self, client: HonuaClient, inspection: SourceInspection) -> None:
        self._client = client
        self._inspection = inspection

    @property
    def client(self) -> HonuaClient:
        """Underlying :class:`HonuaClient` configured for this source."""
        return self._client

    @property
    def inspection(self) -> SourceInspection:
        """Auto-discovered protocol and metadata for the connected URL."""
        return self._inspection

    @property
    def protocol(self) -> ConnectedSourceProtocol:
        """Canonical protocol detected for the connected URL."""
        return self._inspection.protocol

    @property
    def url(self) -> str:
        """Original URL passed to :func:`connect_source`."""
        return self._inspection.url

    def source(self) -> Source:
        """Return a unified :class:`Source` when the URL targets a FeatureServer layer or OGC collection."""
        if self._inspection.service_id is not None and self._inspection.layer_id is not None:
            return self._client.layer(self._inspection.service_id, self._inspection.layer_id)
        if self._inspection.collection_id is not None:
            return self._client.collection(self._inspection.collection_id)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not identify a specific layer or collection."
        )

    def stac(self) -> StacClient:
        return self._client.stac()

    def odata(self) -> ODataClient:
        return self._client.odata()

    def wfs(self) -> WfsClient:
        return self._client.wfs()

    def ogc_features(self) -> HonuaOgcFeatures:
        return self._client.ogc_features()

    def pmtiles(self) -> PmtilesClient:
        return self._client.pmtiles()

    def open_cog(self) -> CogSession:
        """Open a direct COG range-reading session for a COG URL."""
        return self._client.cog().open_url(self._inspection.url)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> ConnectedSource:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()


class AsyncConnectedSource:
    """Asynchronous connection handle returned by :func:`async_connect_source`."""

    def __init__(self, client: AsyncHonuaClient, inspection: SourceInspection) -> None:
        self._client = client
        self._inspection = inspection

    @property
    def client(self) -> AsyncHonuaClient:
        """Underlying :class:`AsyncHonuaClient` configured for this source."""
        return self._client

    @property
    def inspection(self) -> SourceInspection:
        """Auto-discovered protocol and metadata for the connected URL."""
        return self._inspection

    @property
    def protocol(self) -> ConnectedSourceProtocol:
        """Canonical protocol detected for the connected URL."""
        return self._inspection.protocol

    @property
    def url(self) -> str:
        """Original URL passed to :func:`async_connect_source`."""
        return self._inspection.url

    def source(self) -> AsyncSource:
        """Return a unified :class:`AsyncSource` when the URL targets a FeatureServer layer or OGC collection."""
        if self._inspection.service_id is not None and self._inspection.layer_id is not None:
            return self._client.layer(self._inspection.service_id, self._inspection.layer_id)
        if self._inspection.collection_id is not None:
            return self._client.collection(self._inspection.collection_id)
        raise ValueError(
            f"Connected {self.protocol!r} URL does not identify a specific layer or collection."
        )

    def stac(self) -> AsyncStacClient:
        return self._client.stac()

    def odata(self) -> AsyncODataClient:
        return self._client.odata()

    def wfs(self) -> AsyncWfsClient:
        return self._client.wfs()

    def ogc_features(self) -> AsyncHonuaOgcFeatures:
        return self._client.ogc_features()

    def pmtiles(self) -> AsyncPmtilesClient:
        return self._client.pmtiles()

    def open_cog(self) -> AsyncCogSession:
        """Open a direct COG range-reading session for a COG URL."""
        return self._client.cog().open_url(self._inspection.url)

    async def aclose(self) -> None:
        await self._client.close()

    async def close(self) -> None:
        await self._client.close()

    async def __aenter__(self) -> AsyncConnectedSource:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.close()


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


def connect_source(url: str, **options: Unpack[ConnectOptions]) -> ConnectedSource:
    """Connect to any Honua server or standalone STAC/COG/PMTiles/GeoParquet/WFS/OData/OGC URL.

    Detects the source protocol from URL structure or lightweight JSON probing
    and returns a :class:`ConnectedSource` context manager with typed accessors.
    """
    raw_url, origin, path, query_map = _validate_source_url(url)
    client_kwargs, grpc_target = _split_connect_options(options, caller="connect_source")
    hint = _detect_static_source_hint(raw_url, origin, path, query_map)
    if hint is not None:
        client = _HonuaClient(hint.base_url, **client_kwargs)
        client._default_grpc_target = grpc_target
        return ConnectedSource(client, hint)

    base_url = f"{origin}{path.rstrip('/')}" if path.rstrip("/") else origin
    client = _HonuaClient(base_url, **client_kwargs)
    succeeded = False
    try:
        # Probe direct JSON landing first (works for standalone STAC/OGC/OData roots).
        landing = _get_json_or_none_sync(client, path or "/")
        if isinstance(landing, Mapping):
            classified = _classify_json_probe(raw_url, origin, path, landing)
            if classified is not None:
                client._default_grpc_target = grpc_target
                succeeded = True
                return ConnectedSource(client, classified)
        capabilities = _probe_capabilities_sync(client)
        client._discovered_capabilities = capabilities
        client._default_grpc_target = grpc_target or _extract_grpc_target(capabilities)
        inspection = SourceInspection(
            protocol="honua-server",
            url=raw_url,
            base_url=base_url,
            capabilities=capabilities,
        )
        succeeded = True
        return ConnectedSource(client, inspection)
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


class _AsyncConnectSourceHandle(Coroutine[Any, Any, AsyncConnectedSource]):
    """Dual coroutine and async context manager returned by :func:`async_connect_source`."""

    def __init__(self, url: str, options: AsyncConnectOptions) -> None:
        self._url = url
        self._options = options
        self._connected: AsyncConnectedSource | None = None
        self._coro: Coroutine[Any, Any, AsyncConnectedSource] | None = None

    async def _open(self) -> AsyncConnectedSource:
        raw_url, origin, path, query_map = _validate_source_url(self._url)
        client_kwargs, grpc_target = _split_connect_options(self._options, caller="async_connect_source")
        hint = _detect_static_source_hint(raw_url, origin, path, query_map)
        if hint is not None:
            client = _AsyncHonuaClient(hint.base_url, **client_kwargs)
            client._default_grpc_target = grpc_target
            return AsyncConnectedSource(client, hint)

        base_url = f"{origin}{path.rstrip('/')}" if path.rstrip("/") else origin
        client = _AsyncHonuaClient(base_url, **client_kwargs)
        succeeded = False
        try:
            landing = await _get_json_or_none_async(client, path or "/")
            if isinstance(landing, Mapping):
                classified = _classify_json_probe(raw_url, origin, path, landing)
                if classified is not None:
                    client._default_grpc_target = grpc_target
                    succeeded = True
                    return AsyncConnectedSource(client, classified)
            capabilities = await _probe_capabilities_async(client)
            client._discovered_capabilities = capabilities
            client._default_grpc_target = grpc_target or _extract_grpc_target(capabilities)
            inspection = SourceInspection(
                protocol="honua-server",
                url=raw_url,
                base_url=base_url,
                capabilities=capabilities,
            )
            succeeded = True
            return AsyncConnectedSource(client, inspection)
        finally:
            if not succeeded:
                await client.close()

    def _get_coro(self) -> Coroutine[Any, Any, AsyncConnectedSource]:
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

    def __await__(self) -> Generator[Any, None, AsyncConnectedSource]:
        return self._get_coro().__await__()

    async def __aenter__(self) -> AsyncConnectedSource:
        self._connected = await self._open()
        return self._connected

    async def __aexit__(self, *_exc_info: object) -> None:
        if self._connected is not None:
            connected = self._connected
            self._connected = None
            await connected.close()


def async_connect(url: str, **options: Unpack[AsyncConnectOptions]) -> "_AsyncConnectHandle":
    """Connect asynchronously to a Honua server, returning an awaitable async context manager."""
    return _AsyncConnectHandle(url, options)


def async_connect_source(url: str, **options: Unpack[AsyncConnectOptions]) -> _AsyncConnectSourceHandle:
    """Connect asynchronously to any Honua server or standalone geospatial source URL."""
    return _AsyncConnectSourceHandle(url, options)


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
