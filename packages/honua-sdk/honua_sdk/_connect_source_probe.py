"""URL parsing, protocol detection, and standalone OGC transport adapters for ``connect_source``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import parse_qsl, unquote, urljoin, urlsplit, urlunsplit

from ._masked_printing import print_without_credentials

if TYPE_CHECKING:
    import httpx

    from .async_client import AsyncHonuaClient
    from .client import HonuaClient
    from .models import DataPlaneCapabilities

_FEATURESERVER_RE = re.compile(
    r"^(?P<prefix>.*?)/rest/services/(?P<service>.+?)/FeatureServer(?:/(?P<layer>\d+))?/?$",
    re.IGNORECASE,
)
_OGC_COLLECTION_RE = re.compile(
    r"^(?P<prefix>.*?)(?:/ogc/features)?/collections/(?P<collection>[^/]+)(?:/items)?/?$",
    re.IGNORECASE,
)
_VERSION_SEGMENTS = r"(?:/v?\d+(?:\.\d+)*(?:-[\w.]+)?)?"
_ODATA_RE = re.compile(
    rf"^(?P<root>.*?/odata{_VERSION_SEGMENTS})"
    r"(?:/(?:\$\w+|(?:Layers|Features)(?:\([^/]*\))?(?:/.*)?))?$",
    re.IGNORECASE,
)
_STAC_RESOURCE = r"(?:/(?:search|conformance|collections(?:/(?P<collection>[^/]+)(?:/.*)?)?))?$"
_STAC_RE = re.compile(rf"^(?P<root>.*?/stac{_VERSION_SEGMENTS}){_STAC_RESOURCE}", re.IGNORECASE)
_STAC_API_RE = re.compile(rf"^(?P<root>.*?){_STAC_RESOURCE}", re.IGNORECASE)
_SERVICE_SEGMENT_RE = re.compile(r"/(?:odata|stac)(?=/|$)", re.IGNORECASE)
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

_STATIC_EXT_PROTOCOLS: tuple[tuple[tuple[str, ...], ConnectedSourceProtocol], ...] = (
    (_COG_EXTS, "cog"),
    (_PMTILES_EXTS, "pmtiles"),
    (_GEOPARQUET_EXTS, "geoparquet"),
)


@print_without_credentials
@dataclass(frozen=True)
class SourceInspection:
    """Metadata discovered when probing a standalone geospatial URL via :func:`connect_source`."""

    protocol: ConnectedSourceProtocol
    url: str
    base_url: str
    title: str | None = None
    service_id: str | None = None
    service_url: str | None = None
    layer_id: int | None = None
    collection_id: str | None = None
    endpoint_root: str | None = None
    capabilities: DataPlaneCapabilities | None = None
    raw: Mapping[str, Any] = field(default_factory=dict, repr=False)


@print_without_credentials
@dataclass(frozen=True)
class _ParsedSourceUrl:
    raw: str
    origin: str
    path: str
    lower_path: str
    query_map: Mapping[str, str]
    query_params: Mapping[str, str] = field(default_factory=dict)

    @property
    def base_url(self) -> str:
        trimmed = self.path.rstrip("/")
        return f"{self.origin}{trimmed}" if trimmed else self.origin


def _validate_source_url(url: str) -> _ParsedSourceUrl:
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
    raw_pairs = parse_qsl(parts.query, keep_blank_values=True)
    query_map = {k.lower(): v for k, v in raw_pairs}
    query_params = dict(raw_pairs)
    return _ParsedSourceUrl(
        raw=raw,
        origin=origin,
        path=parts.path,
        lower_path=parts.path.rstrip("/").lower(),
        query_map=query_map,
        query_params=query_params,
    )


def _rooted_inspection(
    parsed: _ParsedSourceUrl, protocol: Literal["odata", "stac"], address: re.Match[str]
) -> SourceInspection:
    """Describe the service at the root of *address*, by the default root of *protocol* when it is that one."""
    root, collection = address["root"], address.groupdict().get("collection")
    default_root = f"/{protocol}"
    at_default_root = root.endswith(default_root)
    return SourceInspection(
        protocol=protocol,
        url=parsed.raw,
        base_url=f"{parsed.origin}{root.removesuffix(default_root)}" if at_default_root else parsed.origin,
        collection_id=None if collection is None else unquote(collection),
        endpoint_root=None if at_default_root else root,
    )


def _odata_root(parsed: _ParsedSourceUrl, context: str) -> str:
    """Return the path of the service whose metadata the *context* of an answer names."""
    names_entity_set = "#" in context
    metadata_url = urljoin(parsed.base_url if names_entity_set else f"{parsed.base_url}/", context)
    root, found, _ = metadata_url.partition("/$metadata")
    same_origin = root == parsed.origin or root.startswith(f"{parsed.origin}/")
    return urlsplit(root).path if found and same_origin else parsed.path.rstrip("/")


def _detect_service_root(parsed: _ParsedSourceUrl, path: str) -> SourceInspection | None:
    """Return the service at *path*, or ``None`` when the service must be asked where its root is."""
    odata_match = _ODATA_RE.match(path)
    if odata_match:
        return _rooted_inspection(parsed, "odata", odata_match)
    stac_match = _STAC_RE.match(path)
    if stac_match:
        return _rooted_inspection(parsed, "stac", stac_match)
    return None


def _detect_protocol_path_hint(parsed: _ParsedSourceUrl) -> SourceInspection | None:
    lower_path = parsed.lower_path
    trimmed_path = parsed.path.rstrip("/")
    origin = parsed.origin
    if parsed.query_map.get("service", "").lower() == "wfs" or lower_path.endswith("/wfs"):
        base = f"{origin}{trimmed_path[: -len('/wfs')].rstrip('/')}" if lower_path.endswith("/wfs") else parsed.base_url
        ep_root = None if lower_path.endswith("/wfs") else ""
        return SourceInspection(protocol="wfs", url=parsed.raw, base_url=base, endpoint_root=ep_root)
    if _SERVICE_SEGMENT_RE.search(trimmed_path):
        return _detect_service_root(parsed, trimmed_path)
    ogc_match = _OGC_COLLECTION_RE.match(trimmed_path)
    if ogc_match:
        prefix = ogc_match.group("prefix").rstrip("/")
        before_collections = trimmed_path[: trimmed_path.lower().index("/collections/")].rstrip("/").lower()
        has_honua_ogc = before_collections.endswith("/ogc/features")
        return SourceInspection(
            protocol="ogc-features",
            url=parsed.raw,
            base_url=f"{origin}{prefix}",
            collection_id=unquote(ogc_match.group("collection")),
            endpoint_root=None if has_honua_ogc else "",
        )
    if lower_path.endswith("/ogc/features"):
        prefix = trimmed_path[: -len("/ogc/features")].rstrip("/")
        return SourceInspection(protocol="ogc-features", url=parsed.raw, base_url=f"{origin}{prefix}")
    return None


def _detect_static_source_hint(parsed: _ParsedSourceUrl) -> SourceInspection | None:
    for exts, proto in _STATIC_EXT_PROTOCOLS:
        if parsed.lower_path.endswith(exts):
            return SourceInspection(protocol=proto, url=parsed.raw, base_url=parsed.origin)

    fs_match = _FEATURESERVER_RE.match(parsed.path)
    if fs_match:
        prefix = fs_match.group("prefix").rstrip("/")
        raw_service = fs_match.group("service")
        layer_str = fs_match.group("layer")
        return SourceInspection(
            protocol="geoservices-feature-service",
            url=parsed.raw,
            base_url=f"{parsed.origin}{prefix}",
            service_id="/".join(unquote(seg) for seg in raw_service.split("/")),
            service_url=f"{parsed.origin}{prefix}/rest/services/{raw_service}/FeatureServer",
            layer_id=int(layer_str) if layer_str is not None else None,
        )

    return _detect_protocol_path_hint(parsed)


def _classify_json_probe(parsed: _ParsedSourceUrl, payload: Mapping[str, Any]) -> SourceInspection | None:
    title = str(payload["title"]) if isinstance(payload.get("title"), str) else None
    ep_root = parsed.path.rstrip("/")
    if isinstance(payload.get("stac_version"), str):
        resource = _STAC_API_RE.match(ep_root)
        collection = resource["collection"] if resource else None
        return SourceInspection(
            protocol="stac",
            url=parsed.raw,
            base_url=parsed.origin,
            title=title,
            collection_id=None if collection is None else unquote(collection),
            endpoint_root=resource["root"] if resource else ep_root,
            raw=dict(payload),
        )
    if isinstance(payload.get("@odata.context"), str):
        return SourceInspection(
            protocol="odata",
            url=parsed.raw,
            base_url=parsed.origin,
            title=title,
            endpoint_root=_odata_root(parsed, payload["@odata.context"]),
            raw=dict(payload),
        )
    links = payload.get("links")
    if isinstance(links, list) and any(
        isinstance(link, Mapping) and link.get("rel") in {"data", "conformance", "items"}
        for link in links
    ):
        return SourceInspection(
            protocol="ogc-features",
            url=parsed.raw,
            base_url=parsed.origin,
            title=title,
            endpoint_root=ep_root,
            raw=dict(payload),
        )
    return None


def _rewrite_standalone_ogc_path(path: str, endpoint_root: str) -> str:
    if path == "/ogc/features":
        return endpoint_root or "/"
    if path.startswith("/ogc/features/"):
        suffix = path[len("/ogc/features") :]
        return f"{endpoint_root}{suffix}" if endpoint_root else suffix
    return path


class _SyncStandaloneOgcTransport:
    """Adapter rewriting ``/ogc/features`` paths to a standalone OGC API Features root."""

    def __init__(self, inner: HonuaClient, endpoint_root: str) -> None:
        self._inner = inner
        self._endpoint_root = endpoint_root
        self._base_url: httpx.URL = inner._base_url

    def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return self._inner._request(method, _rewrite_standalone_ogc_path(path, self._endpoint_root), **kwargs)

    def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        return self._inner._request_json(method, _rewrite_standalone_ogc_path(path, self._endpoint_root), **kwargs)


class _AsyncStandaloneOgcTransport:
    """Async adapter rewriting ``/ogc/features`` paths to a standalone OGC API Features root."""

    def __init__(self, inner: AsyncHonuaClient, endpoint_root: str) -> None:
        self._inner = inner
        self._endpoint_root = endpoint_root
        self._base_url: httpx.URL = inner._base_url

    async def _request(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        return await self._inner._request(method, _rewrite_standalone_ogc_path(path, self._endpoint_root), **kwargs)

    async def _request_json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        return await self._inner._request_json(
            method, _rewrite_standalone_ogc_path(path, self._endpoint_root), **kwargs
        )
