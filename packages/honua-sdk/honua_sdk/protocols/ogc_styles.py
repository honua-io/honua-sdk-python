"""OGC API - Styles protocol clients (sync and async)."""

# ruff: noqa: PLR0913

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import httpx

from honua_sdk._http import _encode_path_segment

from ._base import JsonObject, _AsyncProtocol, _per_call_kwargs, _SyncProtocol

__all__ = [
    "MAPBOX_STYLE_MEDIA_TYPE",
    "SLD_10_MEDIA_TYPE",
    "SLD_11_MEDIA_TYPE",
    "SLD_MEDIA_TYPE",
    "AsyncOgcStylesClient",
    "OgcStyleEncoding",
    "OgcStyleEntry",
    "OgcStyleLink",
    "OgcStyleMetadata",
    "OgcStylesClient",
    "OgcStylesList",
    "OgcStylesheet",
]

MAPBOX_STYLE_MEDIA_TYPE = "application/vnd.mapbox.style+json"
SLD_MEDIA_TYPE = "application/vnd.ogc.sld+xml"
SLD_10_MEDIA_TYPE = f"{SLD_MEDIA_TYPE};version=1.0"
SLD_11_MEDIA_TYPE = f"{SLD_MEDIA_TYPE};version=1.1"


class OgcStyleEncoding(StrEnum):
    """Canonical stylesheet encodings supported by OGC API - Styles."""

    MAPBOX_STYLE = "mapbox-style"
    SLD_10 = "sld-1.0.0"
    SLD_11 = "sld-1.1.0"

    @property
    def accept_header(self) -> str:
        """HTTP ``Accept`` header value for this stylesheet encoding."""
        if self is OgcStyleEncoding.SLD_10:
            return SLD_10_MEDIA_TYPE
        if self is OgcStyleEncoding.SLD_11:
            return SLD_11_MEDIA_TYPE
        return MAPBOX_STYLE_MEDIA_TYPE


@dataclass(frozen=True)
class OgcStyleLink:
    """Hypermedia link inside OGC API - Styles responses."""

    href: str
    rel: str = ""
    type: str | None = None
    title: str | None = None

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OgcStyleLink:
        raw_type = data.get("type")
        raw_title = data.get("title")
        return cls(
            href=str(data.get("href", "")),
            rel=str(data.get("rel", "")),
            type=str(raw_type) if isinstance(raw_type, str) else None,
            title=str(raw_title) if isinstance(raw_title, str) else None,
        )


def _parse_links(raw: Any) -> tuple[OgcStyleLink, ...]:
    if not isinstance(raw, list):
        return ()
    return tuple(OgcStyleLink.from_dict(item) for item in raw if isinstance(item, Mapping))


@dataclass(frozen=True)
class OgcStyleEntry:
    """One style summary in ``GET /ogc/styles``."""

    id: str
    title: str | None = None
    links: tuple[OgcStyleLink, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OgcStyleEntry:
        raw_title = data.get("title")
        return cls(
            id=str(data.get("id", "")),
            title=str(raw_title) if isinstance(raw_title, str) else None,
            links=_parse_links(data.get("links")),
        )


@dataclass(frozen=True)
class OgcStylesList:
    """Typed response from ``GET /ogc/styles``."""

    styles: tuple[OgcStyleEntry, ...] = ()
    default: str | None = None
    links: tuple[OgcStyleLink, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OgcStylesList:
        raw_styles = data.get("styles")
        styles = (
            tuple(OgcStyleEntry.from_dict(item) for item in raw_styles if isinstance(item, Mapping))
            if isinstance(raw_styles, list)
            else ()
        )
        raw_default = data.get("default")
        return cls(
            styles=styles,
            default=str(raw_default) if isinstance(raw_default, str) and raw_default else None,
            links=_parse_links(data.get("links")),
        )


@dataclass(frozen=True)
class OgcStyleMetadata:
    """Typed response from ``GET /ogc/styles/{styleId}/metadata``."""

    id: str
    title: str | None = None
    description: str | None = None
    keywords: tuple[str, ...] = ()
    license: str | None = None
    version: str | None = None
    links: tuple[OgcStyleLink, ...] = ()

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> OgcStyleMetadata:
        raw_keywords = data.get("keywords")
        keywords = (
            tuple(str(item) for item in raw_keywords if isinstance(item, str))
            if isinstance(raw_keywords, list)
            else ()
        )
        return cls(
            id=str(data.get("id", "")),
            title=str(data["title"]) if isinstance(data.get("title"), str) else None,
            description=str(data["description"]) if isinstance(data.get("description"), str) else None,
            keywords=keywords,
            license=str(data["license"]) if isinstance(data.get("license"), str) else None,
            version=str(data["version"]) if isinstance(data.get("version"), str) else None,
            links=_parse_links(data.get("links")),
        )


@dataclass(frozen=True)
class OgcStylesheet:
    """Stylesheet document fetched from ``GET /ogc/styles/{styleId}``."""

    style_id: str
    encoding: OgcStyleEncoding
    media_type: str | None
    content: str

    def as_json(self) -> JsonObject:
        """Parse the stylesheet body as a JSON object (for MapLibre/vector style JSON)."""
        parsed = json.loads(self.content)
        if not isinstance(parsed, Mapping):
            raise ValueError("Stylesheet content is not a JSON object.")
        return dict(parsed)


def _validate_style_id(style_id: str) -> str:
    if not isinstance(style_id, str) or not style_id.strip():
        raise ValueError("style_id must be a non-empty string.")
    return style_id.strip()


def _serialize_style_payload(style: str | Mapping[str, Any]) -> bytes:
    if isinstance(style, Mapping):
        return json.dumps(style, separators=(",", ":")).encode("utf-8")
    if isinstance(style, str):
        if not style.strip():
            raise ValueError("style document must be non-empty.")
        return style.encode("utf-8")
    raise TypeError("style must be a JSON string or mapping.")


def _style_write_headers(*, strict: bool, content_type: str = MAPBOX_STYLE_MEDIA_TYPE) -> dict[str, str]:
    headers = {"Content-Type": content_type}
    if strict:
        headers["Prefer"] = "handling=strict"
    return headers


def _extract_media_type(response: httpx.Response) -> str | None:
    raw = response.headers.get("content-type")
    if not raw:
        return None
    return raw.split(";", 1)[0].strip() or None


def _style_path(root: str, style_id: str) -> str:
    return f"{root}/{_encode_path_segment(_validate_style_id(style_id))}"


# gen_sync: begin OgcStylesClient from AsyncOgcStylesClient
# AUTO-GENERATED from AsyncOgcStylesClient by scripts/gen_sync.py — do not edit by hand.
class OgcStylesClient(_SyncProtocol):
    """Synchronous client for Honua Server's OGC API - Styles surface."""

    root = "/ogc/styles"

    def list_styles(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStylesList:
        """List available styles via ``GET /ogc/styles?f=json``."""
        payload = self._json(
            "GET",
            self.root,
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return OgcStylesList.from_dict(payload)

    def conformance(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """Fetch OGC API - Styles conformance classes via ``GET /ogc/styles/conformance``."""
        return self._json(
            "GET",
            f"{self.root}/conformance",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=timeout,
            extra_headers=extra_headers,
        )

    def get_stylesheet(
        self,
        style_id: str,
        *,
        encoding: OgcStyleEncoding = OgcStyleEncoding.MAPBOX_STYLE,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStylesheet:
        """Fetch a content-negotiated stylesheet via ``GET /ogc/styles/{styleId}``."""
        cleaned_id = _validate_style_id(style_id)
        response = self.client._request(
            "GET",
            _style_path(self.root, cleaned_id),
            headers={"Accept": encoding.accept_header},
            **_per_call_kwargs(timeout=timeout, extra_headers=extra_headers),
        )
        return OgcStylesheet(
            style_id=cleaned_id,
            encoding=encoding,
            media_type=_extract_media_type(response),
            content=response.text,
        )

    def get_style_metadata(
        self,
        style_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStyleMetadata:
        """Fetch descriptive style metadata via ``GET /ogc/styles/{styleId}/metadata``."""
        payload = self._json(
            "GET",
            f"{_style_path(self.root, style_id)}/metadata",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return OgcStyleMetadata.from_dict(payload)

    def create_style(
        self,
        style: str | Mapping[str, Any],
        *,
        strict: bool = False,
        validate: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> str | None:
        """Create a standalone style via ``POST /ogc/styles`` and return its ``Location`` header when present."""
        body = _serialize_style_payload(style)
        params = {"validate": "yes"} if validate else None
        response = self.client._request(
            "POST",
            self.root,
            params=params,
            content=body,
            headers=_style_write_headers(strict=strict),
            **_per_call_kwargs(
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            ),
        )
        location = response.headers.get("location")
        return str(location) if isinstance(location, str) else None

    def update_style(
        self,
        style_id: str,
        style: str | Mapping[str, Any],
        *,
        strict: bool = False,
        validate: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Update an existing style via ``PUT /ogc/styles/{styleId}``."""
        body = _serialize_style_payload(style)
        params = {"validate": "yes"} if validate else None
        self.client._request(
            "PUT",
            _style_path(self.root, style_id),
            params=params,
            content=body,
            headers=_style_write_headers(strict=strict),
            **_per_call_kwargs(
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            ),
        )

    def delete_style(
        self,
        style_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete a standalone style via ``DELETE /ogc/styles/{styleId}``."""
        self.client._request(
            "DELETE",
            _style_path(self.root, style_id),
            **_per_call_kwargs(
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            ),
        )
# gen_sync: end OgcStylesClient


class AsyncOgcStylesClient(_AsyncProtocol):
    """Asynchronous client for Honua Server's OGC API - Styles surface."""

    root = "/ogc/styles"

    async def list_styles(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStylesList:
        """List available styles via ``GET /ogc/styles?f=json``."""
        payload = await self._json(
            "GET",
            self.root,
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return OgcStylesList.from_dict(payload)

    async def conformance(
        self,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> JsonObject:
        """Fetch OGC API - Styles conformance classes via ``GET /ogc/styles/conformance``."""
        return await self._json(
            "GET",
            f"{self.root}/conformance",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=timeout,
            extra_headers=extra_headers,
        )

    async def get_stylesheet(
        self,
        style_id: str,
        *,
        encoding: OgcStyleEncoding = OgcStyleEncoding.MAPBOX_STYLE,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStylesheet:
        """Fetch a content-negotiated stylesheet via ``GET /ogc/styles/{styleId}``."""
        cleaned_id = _validate_style_id(style_id)
        response = await self.client._request(
            "GET",
            _style_path(self.root, cleaned_id),
            headers={"Accept": encoding.accept_header},
            **_per_call_kwargs(timeout=timeout, extra_headers=extra_headers),
        )
        return OgcStylesheet(
            style_id=cleaned_id,
            encoding=encoding,
            media_type=_extract_media_type(response),
            content=response.text,
        )

    async def get_style_metadata(
        self,
        style_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
    ) -> OgcStyleMetadata:
        """Fetch descriptive style metadata via ``GET /ogc/styles/{styleId}/metadata``."""
        payload = await self._json(
            "GET",
            f"{_style_path(self.root, style_id)}/metadata",
            params={"f": "json"},
            headers={"Accept": "application/json"},
            timeout=timeout,
            extra_headers=extra_headers,
        )
        return OgcStyleMetadata.from_dict(payload)

    async def create_style(
        self,
        style: str | Mapping[str, Any],
        *,
        strict: bool = False,
        validate: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> str | None:
        """Create a standalone style via ``POST /ogc/styles`` and return its ``Location`` header when present."""
        body = _serialize_style_payload(style)
        params = {"validate": "yes"} if validate else None
        response = await self.client._request(
            "POST",
            self.root,
            params=params,
            content=body,
            headers=_style_write_headers(strict=strict),
            **_per_call_kwargs(
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            ),
        )
        location = response.headers.get("location")
        return str(location) if isinstance(location, str) else None

    async def update_style(
        self,
        style_id: str,
        style: str | Mapping[str, Any],
        *,
        strict: bool = False,
        validate: bool = False,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Update an existing style via ``PUT /ogc/styles/{styleId}``."""
        body = _serialize_style_payload(style)
        params = {"validate": "yes"} if validate else None
        await self.client._request(
            "PUT",
            _style_path(self.root, style_id),
            params=params,
            content=body,
            headers=_style_write_headers(strict=strict),
            **_per_call_kwargs(
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            ),
        )

    async def delete_style(
        self,
        style_id: str,
        *,
        timeout: float | httpx.Timeout | None = None,
        extra_headers: Mapping[str, str] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        """Delete a standalone style via ``DELETE /ogc/styles/{styleId}``."""
        await self.client._request(
            "DELETE",
            _style_path(self.root, style_id),
            **_per_call_kwargs(
                timeout=timeout,
                extra_headers=extra_headers,
                idempotency_key=idempotency_key,
            ),
        )
