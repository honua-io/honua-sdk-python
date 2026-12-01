"""Wire-format codec and validation helpers for GeoServices VectorTileServer."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import _encode_path_segment
from honua_sdk.models import ServiceAddress

from ._base import _service_path
from ._vector_tiles_models import (
    MAX_TILEMAP_DIMENSION,
    HonuaVectorTileError,
    VectorTileCoord,
    VectorTileExtent,
    VectorTileInfo,
    VectorTileLod,
    VectorTileMap,
    VectorTileMapLocation,
    VectorTileMapRequest,
    VectorTileOrigin,
    VectorTileServerMetadata,
    VectorTileSpatialReference,
)

_MAX_TILE_ZOOM = 30
_DEFAULT_TILE_SIZE = 512
_DEFAULT_TILE_DPI = 96


def resolve_vector_tile_service_path(service_id: str | ServiceAddress, base_url: str | None = None) -> str:
    """Resolve the VectorTileServer base path for a service identifier."""
    if isinstance(service_id, str) and not service_id.strip():
        raise HonuaVectorTileError("service_id must be a non-empty string.")
    return _service_path(service_id, "VectorTileServer", base_url=base_url)


def validate_vector_tile_coord(coord: VectorTileCoord) -> VectorTileCoord:
    """Validate WebMercatorQuad tile coordinates ``(z, x, y)``."""
    if coord.z < 0 or coord.z > _MAX_TILE_ZOOM:
        raise HonuaVectorTileError(f"Invalid tile zoom z={coord.z}.")
    limit = 1 << coord.z
    if coord.x < 0 or coord.x >= limit or coord.y < 0 or coord.y >= limit:
        raise HonuaVectorTileError(
            f"Vector tile coordinates z={coord.z}, x={coord.x}, y={coord.y} are outside 0..{limit - 1}."
        )
    return coord


def build_tile_path(base_path: str, coord: VectorTileCoord) -> str:
    """Build the GeoServices ``tile/{z}/{y}/{x}.pbf`` path."""
    valid = validate_vector_tile_coord(coord)
    return f"{base_path}/tile/{valid.z}/{valid.y}/{valid.x}.pbf"


def build_tilemap_path(base_path: str, request: VectorTileMapRequest | None) -> str:
    """Build either ``/tilemap`` (root) or ``/tilemap/{z}/{y}/{x}/{width}/{height}``."""
    if request is None:
        return f"{base_path}/tilemap"
    validate_vector_tile_coord(VectorTileCoord(z=request.z, x=request.x, y=request.y))
    if request.width < 1 or request.width > MAX_TILEMAP_DIMENSION:
        raise HonuaVectorTileError(f"tilemap width must be between 1 and {MAX_TILEMAP_DIMENSION}.")
    if request.height < 1 or request.height > MAX_TILEMAP_DIMENSION:
        raise HonuaVectorTileError(f"tilemap height must be between 1 and {MAX_TILEMAP_DIMENSION}.")
    return f"{base_path}/tilemap/{request.z}/{request.y}/{request.x}/{request.width}/{request.height}"


def build_style_resource_path(base_path: str, resource_path: str) -> str:
    """Build ``/resources/styles/{resourcePath}`` with segment validation."""
    cleaned = resource_path.strip().strip("/")
    if not cleaned:
        raise HonuaVectorTileError("resource_path must be a non-empty relative path.")
    parts = [part for part in cleaned.split("/") if part]
    if any(part in {".", ".."} for part in parts):
        raise HonuaVectorTileError("resource_path must not contain dot traversal segments.")
    segments = [_encode_path_segment(part) for part in parts]
    return f"{base_path}/resources/styles/{'/'.join(segments)}"


def build_sprite_path(base_path: str, sprite_resource: str) -> str:
    """Build ``/resources/sprites/{spriteResource}``."""
    cleaned = sprite_resource.strip()
    if not cleaned or "/" in cleaned or cleaned in {".", ".."}:
        raise HonuaVectorTileError("sprite_resource must be a single filename such as 'sprite.json'.")
    return f"{base_path}/resources/sprites/{_encode_path_segment(cleaned)}"


def build_glyph_path(base_path: str, fontstack: str, glyph_range: str) -> str:
    """Build ``/resources/fonts/{fontstack}/{range}.pbf``."""
    stack = fontstack.strip()
    rng = glyph_range.strip()
    if not stack:
        raise HonuaVectorTileError("fontstack must be a non-empty string.")
    if not rng:
        raise HonuaVectorTileError("glyph_range must be a non-empty range such as '0-255'.")
    if rng.endswith(".pbf"):
        rng = rng[:-4]
    return f"{base_path}/resources/fonts/{_encode_path_segment(stack)}/{_encode_path_segment(rng)}.pbf"


def _opt_str(payload: Mapping[str, Any], key: str) -> str | None:
    value = payload.get(key)
    return value if isinstance(value, str) else None


def _opt_int(payload: Mapping[str, Any], key: str) -> int | None:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise HonuaVectorTileError(f"Expected integer field {key!r} in VectorTileServer response.")
    return value


def _parse_spatial_reference(raw: Any) -> VectorTileSpatialReference | None:
    if not isinstance(raw, Mapping):
        return None
    wkid = _opt_int(raw, "wkid")
    if wkid is None:
        return None
    return VectorTileSpatialReference(wkid=wkid, latest_wkid=_opt_int(raw, "latestWkid"))


def _parse_extent(raw: Any) -> VectorTileExtent | None:
    if not isinstance(raw, Mapping):
        return None
    sr = _parse_spatial_reference(raw.get("spatialReference"))
    if sr is None:
        return None
    return VectorTileExtent(
        xmin=float(raw.get("xmin", 0.0)),
        ymin=float(raw.get("ymin", 0.0)),
        xmax=float(raw.get("xmax", 0.0)),
        ymax=float(raw.get("ymax", 0.0)),
        spatial_reference=sr,
    )


def _parse_tile_info(raw: Any) -> VectorTileInfo | None:
    if not isinstance(raw, Mapping):
        return None
    origin_raw = raw.get("origin")
    origin = (
        VectorTileOrigin(x=float(origin_raw.get("x", 0.0)), y=float(origin_raw.get("y", 0.0)))
        if isinstance(origin_raw, Mapping)
        else None
    )
    lods_raw = raw.get("lods", ())
    lods = tuple(
        VectorTileLod(
            level=int(item.get("level", 0)),
            resolution=float(item.get("resolution", 0.0)),
            scale=float(item.get("scale", 0.0)),
        )
        for item in (lods_raw if isinstance(lods_raw, Sequence) else ())
        if isinstance(item, Mapping)
    )
    return VectorTileInfo(
        rows=_opt_int(raw, "rows") or _DEFAULT_TILE_SIZE,
        cols=_opt_int(raw, "cols") or _DEFAULT_TILE_SIZE,
        dpi=_opt_int(raw, "dpi") or _DEFAULT_TILE_DPI,
        format=_opt_str(raw, "format") or "pbf",
        origin=origin,
        spatial_reference=_parse_spatial_reference(raw.get("spatialReference")),
        lods=lods,
    )


def parse_vector_tile_metadata(payload: Mapping[str, Any]) -> VectorTileServerMetadata:
    """Parse ``GET /rest/services/{serviceId}/VectorTileServer`` metadata."""
    tiles_raw = payload.get("tiles", ())
    tiles = tuple(
        str(item)
        for item in (tiles_raw if isinstance(tiles_raw, Sequence) and not isinstance(tiles_raw, (str, bytes)) else ())
        if isinstance(item, str)
    )
    return VectorTileServerMetadata(
        name=_opt_str(payload, "name"),
        capabilities=_opt_str(payload, "capabilities") or "TilesOnly",
        service_type=_opt_str(payload, "type") or "indexedVector",
        tiles=tiles,
        export_tiles_allowed=bool(payload.get("exportTilesAllowed", False)),
        min_lod=_opt_int(payload, "minLOD") or 0,
        max_lod=_opt_int(payload, "maxLOD") or 0,
        default_styles=_opt_str(payload, "defaultStyles") or "resources/styles",
        tile_map=_opt_str(payload, "tileMap") or "tilemap",
        tile_info=_parse_tile_info(payload.get("tileInfo")),
        full_extent=_parse_extent(payload.get("fullExtent")),
        initial_extent=_parse_extent(payload.get("initialExtent")),
    )


def parse_vector_tile_map(payload: Mapping[str, Any]) -> VectorTileMap:
    """Parse ``GET /rest/services/{serviceId}/VectorTileServer/tilemap`` response."""
    loc_raw = payload.get("location")
    if not isinstance(loc_raw, Mapping):
        raise HonuaVectorTileError("Missing 'location' object in VectorTileServer tilemap response.")
    location = VectorTileMapLocation(
        left=_opt_int(loc_raw, "left") or 0,
        top=_opt_int(loc_raw, "top") or 0,
        width=_opt_int(loc_raw, "width") or 0,
        height=_opt_int(loc_raw, "height") or 0,
    )
    data_raw = payload.get("data", ())
    if not isinstance(data_raw, Sequence) or isinstance(data_raw, (str, bytes)):
        raise HonuaVectorTileError("Expected integer array 'data' in VectorTileServer tilemap response.")
    data = tuple(int(item) for item in data_raw if isinstance(item, int) and not isinstance(item, bool))
    return VectorTileMap(
        adjusted=bool(payload.get("adjusted", False)),
        location=location,
        data=data,
    )
