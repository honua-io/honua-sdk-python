"""Typed models, encodings, and request helpers for OGC API - Styles."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal, TypedDict

import httpx

from honua_sdk._http import encode_path_segment
from honua_sdk._masked_printing import print_without_credentials

from ._base import JsonObject

MAPBOX_STYLE_MEDIA_TYPE = "application/vnd.mapbox.style+json"
SLD_MEDIA_TYPE = "application/vnd.ogc.sld+xml"
SLD_10_MEDIA_TYPE = f"{SLD_MEDIA_TYPE};version=1.0"
SLD_11_MEDIA_TYPE = f"{SLD_MEDIA_TYPE};version=1.1"

StyleHandlingPolicy = Literal["lenient", "strict"]
StyleValidationMode = Literal["none", "validate"]


class StyleCallOptions(TypedDict, total=False):
    """Per-call transport options for read-only OGC Styles requests."""

    timeout: float | httpx.Timeout | None
    extra_headers: Mapping[str, str] | None


class StyleWriteOptions(StyleCallOptions, total=False):
    """Per-call options for OGC Styles write operations (``create_style``, ``update_style``, ``delete_style``)."""

    handling: StyleHandlingPolicy | None
    validation: StyleValidationMode | None
    idempotency_key: str | None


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


@print_without_credentials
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


@print_without_credentials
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


@print_without_credentials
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


@print_without_credentials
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
        """Parse the stylesheet body as a JSON object (for vector style JSON)."""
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


def _prepare_style_write(
    options: Mapping[str, Any],
) -> tuple[dict[str, str] | None, dict[str, str]]:
    handling = options.get("handling")
    if handling is not None and handling not in {"lenient", "strict"}:
        raise ValueError(f"Unsupported handling policy {handling!r}.")
    validation = options.get("validation")
    if validation is not None and validation not in {"none", "validate"}:
        raise ValueError(f"Unsupported validation mode {validation!r}.")
    headers = {"Content-Type": MAPBOX_STYLE_MEDIA_TYPE}
    if handling == "strict":
        headers["Prefer"] = "handling=strict"
    params = {"validate": "yes"} if validation == "validate" else None
    return params, headers


def _extract_media_type(response: httpx.Response) -> str | None:
    raw = response.headers.get("content-type")
    if not raw:
        return None
    return raw.split(";", 1)[0].strip() or None


def _style_path(root: str, style_id: str) -> str:
    return f"{root}/{encode_path_segment(_validate_style_id(style_id))}"
