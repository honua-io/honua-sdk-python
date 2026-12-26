"""OGC SensorThings API v1.1 protocol clients."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Mapping
from typing import Any
from urllib.parse import urlencode, urljoin, urlsplit

from honua_sdk._client_protocol import client_base_url
from honua_sdk._http import encode_path_segment

from ._base import JsonObject, _AsyncProtocol, _SyncProtocol

_NEXT_LINK_KEY = "@iot.nextLink"
_VALUE_KEY = "value"
_MAX_PAGES_DEFAULT = 1000


_DISALLOWED_ID_CHARS = ("/", "\\", "?", "#")


def _entity_id_text(entity_id: int | str) -> str:
    if isinstance(entity_id, bool):
        raise ValueError("SensorThings entity id cannot be a bool.")
    if isinstance(entity_id, int):
        return str(entity_id)
    cleaned = str(entity_id).strip()
    if not cleaned or cleaned in (".", "..") or any(ch in cleaned for ch in _DISALLOWED_ID_CHARS):
        raise ValueError(f"Invalid SensorThings entity id: {entity_id!r}.")
    return encode_path_segment(cleaned)


def _entity_set_segment(entity_set: str) -> str:
    cleaned = str(entity_set).strip()
    if not cleaned or cleaned in (".", "..") or any(ch in cleaned for ch in _DISALLOWED_ID_CHARS):
        raise ValueError(f"Invalid SensorThings entity set: {entity_set!r}.")
    return encode_path_segment(cleaned)


def _query_params(options: Mapping[str, Any]) -> dict[str, str]:
    mapping = {
        "filter": "$filter",
        "orderby": "$orderby",
        "top": "$top",
        "skip": "$skip",
        "expand": "$expand",
        "select": "$select",
        "count": "$count",
    }
    params: dict[str, str] = {}
    for py_key, wire_key in mapping.items():
        val = options.get(py_key)
        if val is not None:
            params[wire_key] = "true" if val is True else ("false" if val is False else str(val))
    extra = options.get("extra_params")
    if isinstance(extra, Mapping):
        for k, v in extra.items():
            if v is not None:
                params[str(k)] = str(v)
    return params


_DEFAULT_HTTP_PORT = 80
_DEFAULT_HTTPS_PORT = 443


def _origin_key(url: str) -> tuple[str, str, int | None]:
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError(f"Invalid port in SensorThings URL: {url!r}.") from exc
    if (scheme == "https" and port == _DEFAULT_HTTPS_PORT) or (scheme == "http" and port == _DEFAULT_HTTP_PORT):
        port = None
    return scheme, host, port


def _resolve_next_link(base_url: str, next_link: Any) -> str | None:
    if not isinstance(next_link, str) or not next_link.strip():
        return None
    resolved = urljoin(base_url.rstrip("/") + "/", next_link.strip())
    next_parts = urlsplit(resolved)
    if next_parts.scheme and _origin_key(resolved) != _origin_key(base_url):
        raise ValueError(f"SensorThings @iot.nextLink crossed origin boundary: {next_parts.netloc!r}.")
    return resolved


def _canonical_request_url(base_url: str, path: str, params: Mapping[str, str] | None) -> str:
    url = urljoin(base_url.rstrip("/") + "/", path)
    if not params:
        return url
    separator = "&" if "?" in url else "?"
    return f"{url}{separator}{urlencode(sorted(params.items()))}"


def _extract_value(payload: Mapping[str, Any]) -> list[JsonObject]:
    raw = payload.get(_VALUE_KEY)
    if not isinstance(raw, list):
        return []
    return [dict(item) for item in raw if isinstance(item, Mapping)]


class SensorThingsClient(_SyncProtocol):
    """Synchronous OGC SensorThings API v1.1 client rooted at ``/sta/v1.1``."""

    root = "/sta/v1.1"

    def service_root(self) -> JsonObject:
        return self._json("GET", self.root)

    def collection(self, entity_set: str, **options: Any) -> JsonObject:
        return self._json("GET", f"{self.root}/{_entity_set_segment(entity_set)}", params=_query_params(options))

    def entity(self, entity_set: str, entity_id: int | str, **options: Any) -> JsonObject:
        eid = _entity_id_text(entity_id)
        return self._json(
            "GET", f"{self.root}/{_entity_set_segment(entity_set)}({eid})", params=_query_params(options)
        )

    def things(self, **options: Any) -> JsonObject:
        return self.collection("Things", **options)

    def sensors(self, **options: Any) -> JsonObject:
        return self.collection("Sensors", **options)

    def observed_properties(self, **options: Any) -> JsonObject:
        return self.collection("ObservedProperties", **options)

    def datastreams(self, **options: Any) -> JsonObject:
        return self.collection("Datastreams", **options)

    def locations(self, **options: Any) -> JsonObject:
        return self.collection("Locations", **options)

    def features_of_interest(self, **options: Any) -> JsonObject:
        return self.collection("FeaturesOfInterest", **options)

    def observations(self, **options: Any) -> JsonObject:
        return self.collection("Observations", **options)

    def datastream_observations(self, datastream_id: int | str, **options: Any) -> JsonObject:
        eid = _entity_id_text(datastream_id)
        return self._json("GET", f"{self.root}/Datastreams({eid})/Observations", params=_query_params(options))

    def iter_collection(
        self,
        path: str,
        *,
        max_pages: int = _MAX_PAGES_DEFAULT,
        **options: Any,
    ) -> Iterator[JsonObject]:
        """Yield every entity across ``@iot.nextLink`` pages for ``path``."""
        base_url = str(client_base_url(self.client))
        seen_urls: set[str] = set()
        next_url: str | None = path
        params: dict[str, str] | None = _query_params(options) or None
        for _ in range(max_pages):
            if next_url is None:
                return
            canonical = _canonical_request_url(base_url, next_url, params)
            if canonical in seen_urls:
                raise RuntimeError("SensorThings pagination encountered a repeated @iot.nextLink URL.")
            seen_urls.add(canonical)
            payload = self._json("GET", next_url, params=params)
            params = None
            yield from _extract_value(payload)
            next_url = _resolve_next_link(base_url, payload.get(_NEXT_LINK_KEY))
        if next_url is not None:
            raise RuntimeError(f"SensorThings pagination exceeded max_pages={max_pages}.")

    def iter_datastream_observations(
        self,
        datastream_id: int | str,
        *,
        max_pages: int = _MAX_PAGES_DEFAULT,
        **options: Any,
    ) -> Iterator[JsonObject]:
        """Yield every observation for ``datastream_id`` across all pages."""
        eid = _entity_id_text(datastream_id)
        yield from self.iter_collection(f"{self.root}/Datastreams({eid})/Observations", max_pages=max_pages, **options)

    def create_observation(self, payload: Mapping[str, Any]) -> JsonObject:
        return self._json("POST", f"{self.root}/Observations", json_body=dict(payload))

    def create_datastream_observation(self, datastream_id: int | str, payload: Mapping[str, Any]) -> JsonObject:
        eid = _entity_id_text(datastream_id)
        return self._json("POST", f"{self.root}/Datastreams({eid})/Observations", json_body=dict(payload))


class AsyncSensorThingsClient(_AsyncProtocol):
    """Asynchronous OGC SensorThings API v1.1 client rooted at ``/sta/v1.1``."""

    root = "/sta/v1.1"

    async def service_root(self) -> JsonObject:
        return await self._json("GET", self.root)

    async def collection(self, entity_set: str, **options: Any) -> JsonObject:
        return await self._json("GET", f"{self.root}/{_entity_set_segment(entity_set)}", params=_query_params(options))

    async def entity(self, entity_set: str, entity_id: int | str, **options: Any) -> JsonObject:
        eid = _entity_id_text(entity_id)
        return await self._json(
            "GET", f"{self.root}/{_entity_set_segment(entity_set)}({eid})", params=_query_params(options)
        )

    async def things(self, **options: Any) -> JsonObject:
        return await self.collection("Things", **options)

    async def sensors(self, **options: Any) -> JsonObject:
        return await self.collection("Sensors", **options)

    async def observed_properties(self, **options: Any) -> JsonObject:
        return await self.collection("ObservedProperties", **options)

    async def datastreams(self, **options: Any) -> JsonObject:
        return await self.collection("Datastreams", **options)

    async def locations(self, **options: Any) -> JsonObject:
        return await self.collection("Locations", **options)

    async def features_of_interest(self, **options: Any) -> JsonObject:
        return await self.collection("FeaturesOfInterest", **options)

    async def observations(self, **options: Any) -> JsonObject:
        return await self.collection("Observations", **options)

    async def datastream_observations(self, datastream_id: int | str, **options: Any) -> JsonObject:
        eid = _entity_id_text(datastream_id)
        return await self._json("GET", f"{self.root}/Datastreams({eid})/Observations", params=_query_params(options))

    async def iter_collection(
        self,
        path: str,
        *,
        max_pages: int = _MAX_PAGES_DEFAULT,
        **options: Any,
    ) -> AsyncIterator[JsonObject]:
        """Async counterpart to :meth:`SensorThingsClient.iter_collection`."""
        base_url = str(client_base_url(self.client))
        seen_urls: set[str] = set()
        next_url: str | None = path
        params: dict[str, str] | None = _query_params(options) or None
        for _ in range(max_pages):
            if next_url is None:
                return
            canonical = _canonical_request_url(base_url, next_url, params)
            if canonical in seen_urls:
                raise RuntimeError("SensorThings pagination encountered a repeated @iot.nextLink URL.")
            seen_urls.add(canonical)
            payload = await self._json("GET", next_url, params=params)
            params = None
            for item in _extract_value(payload):
                yield item
            next_url = _resolve_next_link(base_url, payload.get(_NEXT_LINK_KEY))
        if next_url is not None:
            raise RuntimeError(f"SensorThings pagination exceeded max_pages={max_pages}.")

    async def iter_datastream_observations(
        self,
        datastream_id: int | str,
        *,
        max_pages: int = _MAX_PAGES_DEFAULT,
        **options: Any,
    ) -> AsyncIterator[JsonObject]:
        """Async counterpart to :meth:`SensorThingsClient.iter_datastream_observations`."""
        eid = _entity_id_text(datastream_id)
        async for item in self.iter_collection(
            f"{self.root}/Datastreams({eid})/Observations", max_pages=max_pages, **options
        ):
            yield item

    async def create_observation(self, payload: Mapping[str, Any]) -> JsonObject:
        return await self._json("POST", f"{self.root}/Observations", json_body=dict(payload))

    async def create_datastream_observation(self, datastream_id: int | str, payload: Mapping[str, Any]) -> JsonObject:
        eid = _entity_id_text(datastream_id)
        return await self._json("POST", f"{self.root}/Datastreams({eid})/Observations", json_body=dict(payload))


__all__ = [
    "AsyncSensorThingsClient",
    "SensorThingsClient",
]
