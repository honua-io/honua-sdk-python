"""Typed, bounded XML capability and exception parsers for WFS, WMS, and WMTS."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from html import unescape

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._raster_errors import parse_ows_exception, parse_xml_attributes, strip_xml_tags
from honua_sdk.errors import HonuaError

_VERSION_RE = re.compile(
    r"""<(?:[\w.-]+:)?(?:WFS_Capabilities|WMS_Capabilities|WMT_MS_Capabilities|Capabilities)\b[^>]*\bversion=["']([^"']+)["']""",
    re.IGNORECASE,
)
_WFS_FT_RE = re.compile(r"<(?:[\w.-]+:)?FeatureType\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?FeatureType>", re.IGNORECASE)
_WMS_LAYER_TOKEN_RE = re.compile(r"<(/?)(?:[\w.-]+:)?Layer\b[^>]*?(/?)>", re.IGNORECASE)
_WMTS_LAYER_RE = re.compile(r"<(?:[\w.-]+:)?Layer\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?Layer>", re.IGNORECASE)
_STYLE_BLOCK_RE = re.compile(
    r"<(?:[\w.-]+:)?Style\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?Style>",
    re.IGNORECASE,
)
_TIME_DIM_RE = re.compile(
    r"""<(?:[\w.-]+:)?Dimension\b[^>]*\bname=["']time["'][^>]*>([\s\S]*?)</(?:[\w.-]+:)?Dimension>""",
    re.IGNORECASE,
)
_BBOX_WGS84_RE = re.compile(
    r"<(?:[\w.-]+:)?WGS84BoundingBox\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?WGS84BoundingBox>",
    re.IGNORECASE,
)
_GEO_BBOX_RE = re.compile(
    r"<(?:[\w.-]+:)?EX_GeographicBoundingBox\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?EX_GeographicBoundingBox>",
    re.IGNORECASE,
)
_SERVICE_EXC_RE = re.compile(
    r"<(?:[\w.-]+:)?ServiceException\b([^>]*)>([\s\S]*?)</(?:[\w.-]+:)?ServiceException>",
    re.IGNORECASE,
)
_MIN_BBOX_NUMS = 2


class HonuaOwsExceptionError(HonuaError):
    """Typed error raised when a WFS, WMS, or WMTS response is an OWS/ServiceException report."""

    def __init__(self, code: str, message: str, *, locator: str | None = None) -> None:
        super().__init__(f"{code}: {message}")
        self.exception_code = code
        self.locator = locator
        self.message = message


@dataclass(frozen=True, slots=True)
class WfsFeatureType:
    """One advertised WFS feature type."""

    name: str
    title: str | None = None
    abstract: str | None = None
    default_crs: str | None = None
    other_crs: tuple[str, ...] = ()
    bbox: tuple[float, float, float, float] | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WfsCapabilities:
    """Typed WFS GetCapabilities summary."""

    version: str | None
    feature_types: tuple[WfsFeatureType, ...]
    raw_xml: str

    def names(self) -> tuple[str, ...]:
        return tuple(ft.name for ft in self.feature_types)


@dataclass(frozen=True, slots=True)
class WmsLayer:
    """One named WMS layer entry."""

    name: str
    title: str | None = None
    crs: tuple[str, ...] = ()
    bbox: tuple[float, float, float, float] | None = None
    styles: tuple[str, ...] = ()
    time_values: tuple[str, ...] = ()


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WmsCapabilities:
    """Typed WMS GetCapabilities summary."""

    version: str | None
    layers: tuple[WmsLayer, ...]
    raw_xml: str

    def layer(self, name: str) -> WmsLayer:
        for entry in self.layers:
            if entry.name == name:
                return entry
        valid = ", ".join(entry.name for entry in self.layers) or "<none>"
        raise ValueError(f"Unknown WMS layer {name!r}. Valid layers: {valid}.")


@dataclass(frozen=True, slots=True)
class WmtsLayer:
    """One advertised WMTS layer entry."""

    identifier: str
    title: str | None = None
    tile_matrix_sets: tuple[str, ...] = ()
    styles: tuple[str, ...] = ()
    formats: tuple[str, ...] = ()
    bbox: tuple[float, float, float, float] | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class WmtsCapabilities:
    """Typed WMTS GetCapabilities summary."""

    version: str | None
    layers: tuple[WmtsLayer, ...]
    raw_xml: str

    def layer(self, identifier: str) -> WmtsLayer:
        for entry in self.layers:
            if entry.identifier == identifier:
                return entry
        valid = ", ".join(entry.identifier for entry in self.layers) or "<none>"
        raise ValueError(f"Unknown WMTS layer {identifier!r}. Valid layers: {valid}.")


def _check_exception(xml_text: str) -> None:
    ows = parse_ows_exception(xml_text)
    if ows is not None:
        raise HonuaOwsExceptionError(ows.code, ows.message, locator=ows.locator)
    svc = _SERVICE_EXC_RE.search(xml_text)
    if svc is not None:
        attrs = parse_xml_attributes(svc.group(1))
        code = attrs.get("code") or "ServiceException"
        locator = attrs.get("locator")
        message = unescape(strip_xml_tags(svc.group(2)).strip()) or code
        raise HonuaOwsExceptionError(code, message, locator=locator)


def _tag_text(block: str, tag: str) -> str | None:
    match = re.search(rf"<(?:[\w.-]+:)?{tag}\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?{tag}>", block, re.IGNORECASE)
    if match is None:
        return None
    text = unescape(strip_xml_tags(match.group(1)).strip())
    return text or None


def _tag_texts(block: str, tag: str) -> tuple[str, ...]:
    matches = re.findall(rf"<(?:[\w.-]+:)?{tag}\b[^>]*>([\s\S]*?)</(?:[\w.-]+:)?{tag}>", block, re.IGNORECASE)
    return tuple(dict.fromkeys(text for raw in matches if (text := unescape(strip_xml_tags(raw).strip()))))


def _parse_wgs84_bbox(block: str) -> tuple[float, float, float, float] | None:
    match = _BBOX_WGS84_RE.search(block)
    if match is None:
        return None
    lower = (_tag_text(match.group(1), "LowerCorner") or "").split()
    upper = (_tag_text(match.group(1), "UpperCorner") or "").split()
    if len(lower) < _MIN_BBOX_NUMS or len(upper) < _MIN_BBOX_NUMS:
        return None
    try:
        coords = (float(lower[0]), float(lower[1]), float(upper[0]), float(upper[1]))
    except ValueError:
        return None
    return coords if all(math.isfinite(c) for c in coords) else None


def _parse_geo_bbox(block: str) -> tuple[float, float, float, float] | None:
    match = _GEO_BBOX_RE.search(block)
    if match is None:
        return None
    inner = match.group(1)
    vals = (
        _tag_text(inner, "westBoundLongitude"),
        _tag_text(inner, "southBoundLatitude"),
        _tag_text(inner, "eastBoundLongitude"),
        _tag_text(inner, "northBoundLatitude"),
    )
    if any(v is None for v in vals):
        return None
    try:
        coords = (float(vals[0] or 0), float(vals[1] or 0), float(vals[2] or 0), float(vals[3] or 0))
    except ValueError:
        return None
    return coords if all(math.isfinite(c) for c in coords) else None


def _extract_version(xml_text: str) -> str | None:
    match = _VERSION_RE.search(xml_text)
    return unescape(match.group(1).strip()) if match else None


def parse_wfs_capabilities(xml_text: str) -> WfsCapabilities:
    """Parse a WFS ``GetCapabilities`` XML document into :class:`WfsCapabilities`."""
    _check_exception(xml_text)
    feature_types: list[WfsFeatureType] = []
    for match in _WFS_FT_RE.finditer(xml_text):
        block = match.group(1)
        name = _tag_text(block, "Name")
        if not name:
            continue
        feature_types.append(
            WfsFeatureType(
                name=name,
                title=_tag_text(block, "Title"),
                abstract=_tag_text(block, "Abstract"),
                default_crs=_tag_text(block, "DefaultCRS") or _tag_text(block, "DefaultSRS"),
                other_crs=_tag_texts(block, "OtherCRS") or _tag_texts(block, "OtherSRS"),
                bbox=_parse_wgs84_bbox(block),
            )
        )
    return WfsCapabilities(version=_extract_version(xml_text), feature_types=tuple(feature_types), raw_xml=xml_text)


def _style_names(block: str) -> tuple[str, ...]:
    names: list[str] = []
    for match in _STYLE_BLOCK_RE.finditer(block):
        inner = match.group(1)
        name = _tag_text(inner, "Name") or _tag_text(inner, "Identifier")
        if name:
            names.append(name)
    return tuple(dict.fromkeys(names))


def _iter_wms_layer_blocks(xml_text: str) -> list[str]:
    """Yield inner XML for each innermost ``<Layer>`` (skipping outer group wrappers)."""
    stack: list[tuple[int, bool]] = []
    blocks: list[str] = []
    for match in _WMS_LAYER_TOKEN_RE.finditer(xml_text):
        is_close = match.group(1) == "/"
        is_self_closing = match.group(2) == "/"
        if is_self_closing and not is_close:
            if stack:
                start, _ = stack[-1]
                stack[-1] = (start, True)
            continue
        if not is_close:
            if stack:
                start, _ = stack[-1]
                stack[-1] = (start, True)
            stack.append((match.end(), False))
        elif stack:
            start, has_child = stack.pop()
            if not has_child:
                blocks.append(xml_text[start : match.start()])
    return blocks


def parse_wms_capabilities(xml_text: str) -> WmsCapabilities:
    """Parse a WMS ``GetCapabilities`` XML document into :class:`WmsCapabilities`."""
    _check_exception(xml_text)
    layers: list[WmsLayer] = []
    for block in _iter_wms_layer_blocks(xml_text):
        name = _tag_text(block, "Name")
        if not name:
            continue
        styles = _style_names(block)
        time_match = _TIME_DIM_RE.search(block)
        time_values = (
            tuple(part.strip() for part in unescape(time_match.group(1)).split(",") if part.strip())
            if time_match
            else ()
        )
        layers.append(
            WmsLayer(
                name=name,
                title=_tag_text(block, "Title"),
                crs=_tag_texts(block, "CRS") or _tag_texts(block, "SRS"),
                bbox=_parse_geo_bbox(block),
                styles=styles,
                time_values=time_values,
            )
        )
    return WmsCapabilities(version=_extract_version(xml_text), layers=tuple(layers), raw_xml=xml_text)


def parse_wmts_capabilities(xml_text: str) -> WmtsCapabilities:
    """Parse a WMTS ``GetCapabilities`` XML document into :class:`WmtsCapabilities`."""
    _check_exception(xml_text)
    layers: list[WmtsLayer] = []
    for match in _WMTS_LAYER_RE.finditer(xml_text):
        block = match.group(1)
        identifier = _tag_text(block, "Identifier")
        if not identifier:
            continue
        styles = _style_names(block)
        layers.append(
            WmtsLayer(
                identifier=identifier,
                title=_tag_text(block, "Title"),
                tile_matrix_sets=_tag_texts(block, "TileMatrixSet"),
                styles=styles,
                formats=_tag_texts(block, "Format"),
                bbox=_parse_wgs84_bbox(block),
            )
        )
    return WmtsCapabilities(version=_extract_version(xml_text), layers=tuple(layers), raw_xml=xml_text)


__all__ = [
    "HonuaOwsExceptionError",
    "WfsCapabilities",
    "WfsFeatureType",
    "WmsCapabilities",
    "WmsLayer",
    "WmtsCapabilities",
    "WmtsLayer",
    "parse_wfs_capabilities",
    "parse_wms_capabilities",
    "parse_wmts_capabilities",
]
