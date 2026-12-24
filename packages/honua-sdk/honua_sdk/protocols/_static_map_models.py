"""Data models, validation, and request builders for Honua static map rendering."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

import httpx

from honua_sdk._bbox import format_bbox, format_coordinate
from honua_sdk._http import encode_path_segment
from honua_sdk._masked_printing import print_without_credentials
from honua_sdk._stream_bounds import validate_positive_byte_budget
from honua_sdk.errors import HonuaError

StaticMapFormat = Literal["png", "jpeg", "jpg", "webp"]
StaticMapDpi = Literal[72, 150, 300]

DEFAULT_STATIC_MAP_MAX_BYTES = 16 * 1024 * 1024

_SUPPORTED_FORMATS = frozenset({"png", "jpeg", "jpg", "webp"})
_SUPPORTED_DPIS = frozenset({72, 150, 300})
_MIN_LON = -180.0
_MAX_LON = 180.0
_MIN_LAT = -90.0
_MAX_LAT = 90.0
_MIN_ZOOM = 0
_MAX_ZOOM = 22
_MIN_DIMENSION = 1
_MIN_PATH_VERTICES = 2
_COORD_PAIR_LEN = 2
_DEFAULT_PATH_COLOR = "#FF0000"
_DEFAULT_PATH_STROKE_WIDTH = 2.0


class HonuaStaticMapError(HonuaError):
    """Typed client-boundary validation error for static map requests."""


@dataclass(frozen=True, slots=True)
class StaticMapCenter:
    """Center coordinate and integer zoom level for a static map image."""

    lon: float
    lat: float
    zoom: int


@dataclass(frozen=True, slots=True)
class StaticMapBbox:
    """Geographic bounding box in EPSG:4326 for a static map image."""

    xmin: float
    ymin: float
    xmax: float
    ymax: float


@dataclass(frozen=True, slots=True)
class StaticMapMarker:
    """Point marker overlay rendered at ``(lon, lat)`` with an optional color."""

    lon: float
    lat: float
    color: str | None = None


@dataclass(frozen=True, slots=True)
class StaticMapPath:
    """Polyline overlay defined by two or more ``(lon, lat)`` vertices."""

    vertices: Sequence[tuple[float, float]]
    color: str | None = None
    stroke_width: float | None = None


@dataclass(frozen=True, slots=True)
class StaticMapRequest:
    """Parameters for a static map image request by center+zoom or bounding box."""

    service_id: str
    center: StaticMapCenter | None = None
    bbox: StaticMapBbox | None = None
    width: int = 600
    height: int = 400
    format: StaticMapFormat = "png"
    dpi: StaticMapDpi | None = None
    layers: Sequence[int] | None = None
    markers: Sequence[StaticMapMarker] = ()
    path: StaticMapPath | None = None
    filter: str | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class StaticMapFetchOptions:
    """Per-call transport limits and HTTP overrides for static map fetches."""

    max_bytes: int | None = None
    timeout: float | httpx.Timeout | None = None
    extra_headers: Mapping[str, str] | None = None


@print_without_credentials
@dataclass(frozen=True, slots=True)
class StaticMapImage:
    """Rendered static map image payload and selected HTTP response metadata."""

    content: bytes
    content_type: str | None
    url: str
    etag: str | None = None
    cache_control: str | None = None
    status_code: int = 200


def validate_max_bytes(value: int, field_name: str = "max_bytes") -> int:
    """Validate that a byte budget is a strict positive integer."""
    return validate_positive_byte_budget(value, field_name, HonuaStaticMapError)


def _validate_lon_lat(lon: float, lat: float, label: str) -> tuple[float, float]:
    if isinstance(lon, bool) or isinstance(lat, bool):
        raise HonuaStaticMapError(f"{label} coordinates must be numeric.")
    lon_f = float(lon)
    lat_f = float(lat)
    if not (math.isfinite(lon_f) and math.isfinite(lat_f)):
        raise HonuaStaticMapError(f"{label} coordinates must be finite numbers.")
    if not (_MIN_LON <= lon_f <= _MAX_LON and _MIN_LAT <= lat_f <= _MAX_LAT):
        raise HonuaStaticMapError(f"{label} coordinates must lie within [-180, 180] and [-90, 90].")
    return lon_f, lat_f


def _encode_service_id(service_id: str) -> str:
    if not isinstance(service_id, str) or not service_id.strip():
        raise HonuaStaticMapError("service_id must be a non-empty string.")
    try:
        return encode_path_segment(service_id.strip())
    except ValueError as exc:
        raise HonuaStaticMapError(str(exc)) from exc


def _build_extent_segment(request: StaticMapRequest) -> str:
    if request.center is not None and request.bbox is None:
        lon, lat = _validate_lon_lat(request.center.lon, request.center.lat, "center")
        zoom = request.center.zoom
        if isinstance(zoom, bool) or not isinstance(zoom, int) or not (_MIN_ZOOM <= zoom <= _MAX_ZOOM):
            raise HonuaStaticMapError(f"center.zoom must be an integer between {_MIN_ZOOM} and {_MAX_ZOOM}.")
        return f"{format_coordinate(lon)},{format_coordinate(lat)},{zoom}"
    if request.bbox is not None and request.center is None:
        xmin, ymin = _validate_lon_lat(request.bbox.xmin, request.bbox.ymin, "bbox")
        xmax, ymax = _validate_lon_lat(request.bbox.xmax, request.bbox.ymax, "bbox")
        if ymin >= ymax or xmin == xmax:
            raise HonuaStaticMapError("bbox must have ymin < ymax and xmin != xmax.")
        try:
            return f"bbox/{format_bbox((xmin, ymin, xmax, ymax))}"
        except ValueError as exc:
            raise HonuaStaticMapError(str(exc)) from exc
    raise HonuaStaticMapError("Specify exactly one of center or bbox.")


def _build_dimensions_and_format(request: StaticMapRequest) -> str:
    if isinstance(request.width, bool) or not isinstance(request.width, int) or request.width < _MIN_DIMENSION:
        raise HonuaStaticMapError("width must be a positive integer.")
    if isinstance(request.height, bool) or not isinstance(request.height, int) or request.height < _MIN_DIMENSION:
        raise HonuaStaticMapError("height must be a positive integer.")
    if not isinstance(request.format, str) or request.format.strip().lower() not in _SUPPORTED_FORMATS:
        raise HonuaStaticMapError(f"Unsupported format {request.format!r}. Supported: png, jpeg, jpg, webp.")
    fmt = request.format.strip().lower()
    return f"{request.width}x{request.height}.{fmt}"


def _encode_layers(layers: Sequence[int]) -> str:
    if len(layers) == 0:
        raise HonuaStaticMapError("layers must be non-empty when specified.")
    tokens: list[str] = []
    for layer_id in layers:
        if isinstance(layer_id, bool) or not isinstance(layer_id, int):
            raise HonuaStaticMapError("layers entries must be integers.")
        tokens.append(str(layer_id))
    return ",".join(tokens)


def _encode_markers(markers: Sequence[StaticMapMarker]) -> str:
    segments: list[str] = []
    for marker in markers:
        lon, lat = _validate_lon_lat(marker.lon, marker.lat, "marker")
        if marker.color is not None:
            color = marker.color.strip()
            if not color or "|" in color or "," in color:
                raise HonuaStaticMapError("marker.color must be non-empty and cannot contain '|' or ','.")
            segments.append(f"{format_coordinate(lon)},{format_coordinate(lat)},{color}")
        else:
            segments.append(f"{format_coordinate(lon)},{format_coordinate(lat)}")
    return "|".join(segments)


def _encode_path_style(path: StaticMapPath) -> str | None:
    if path.color is None and path.stroke_width is None:
        return None
    color = _DEFAULT_PATH_COLOR
    if path.color is not None:
        color = path.color.strip()
        if not color or "|" in color or ":" in color:
            raise HonuaStaticMapError("path.color must be non-empty and cannot contain '|' or ':'.")
    width = _DEFAULT_PATH_STROKE_WIDTH
    if path.stroke_width is not None:
        if isinstance(path.stroke_width, bool) or not math.isfinite(float(path.stroke_width)):
            raise HonuaStaticMapError("path.stroke_width must be a finite positive number.")
        width = float(path.stroke_width)
        if width <= 0:
            raise HonuaStaticMapError("path.stroke_width must be a positive number.")
    return f"{color}:{format_coordinate(width)}"


def _encode_path(path: StaticMapPath) -> str:
    if len(path.vertices) < _MIN_PATH_VERTICES:
        raise HonuaStaticMapError(f"path requires at least {_MIN_PATH_VERTICES} vertices.")
    segments: list[str] = []
    style = _encode_path_style(path)
    if style is not None:
        segments.append(style)
    for vertex in path.vertices:
        if not isinstance(vertex, tuple) or len(vertex) != _COORD_PAIR_LEN:
            raise HonuaStaticMapError("path vertices must be (lon, lat) tuples.")
        lon, lat = _validate_lon_lat(vertex[0], vertex[1], "path vertex")
        segments.append(f"{format_coordinate(lon)},{format_coordinate(lat)}")
    return "|".join(segments)


def build_static_map_request(request: StaticMapRequest) -> tuple[str, dict[str, str]]:
    """Validate *request* and return its relative path and query parameters."""
    service_segment = _encode_service_id(request.service_id)
    extent_segment = _build_extent_segment(request)
    dims_segment = _build_dimensions_and_format(request)
    path = f"/static/{service_segment}/{extent_segment}/{dims_segment}"
    params: dict[str, str] = {}
    if request.dpi is not None:
        if isinstance(request.dpi, bool) or not isinstance(request.dpi, int) or request.dpi not in _SUPPORTED_DPIS:
            raise HonuaStaticMapError("dpi must be one of 72, 150, or 300.")
        params["dpi"] = str(request.dpi)
    if request.layers is not None:
        params["layers"] = _encode_layers(request.layers)
    if request.markers:
        params["markers"] = _encode_markers(request.markers)
    if request.path is not None:
        params["path"] = _encode_path(request.path)
    if request.filter is not None:
        if not isinstance(request.filter, str) or not request.filter.strip():
            raise HonuaStaticMapError("filter must be a non-empty string when specified.")
        params["filter"] = request.filter.strip()
    return path, params
