"""Wire-format codec, coordinate validation, and Terrain-RGB math for Terrain endpoints."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import _encode_path_segment

from ._terrain_models import (
    QUANTIZED_MESH_MEDIA_TYPE,
    TERRAIN_RGB_NODATA_SENTINEL,
    TERRAIN_RGB_OFFSET_METERS,
    TERRAIN_RGB_SCALE_METERS,
    HonuaTerrainError,
    QuantizedMeshLayerMetadata,
    QuantizedMeshTileOptions,
    QuantizedMeshTileRange,
    TerrainCapabilitiesMetadata,
    TerrainCapabilityStatus,
    TerrainCoverageMetadata,
    TerrainEncodingMetadata,
    TerrainExtentMetadata,
    TerrainLinkMetadata,
    TerrainMetadata,
    TerrainNoDataMetadata,
    TerrainSourceMetadata,
    TerrainTileCoord,
)

_RGB_MAX_CHANNEL = 255
_RGB_RED_FACTOR = 65536
_RGB_GREEN_FACTOR = 256
_MAX_RGB_VALUE = 0xFFFFFF
_BOUNDS_LENGTH = 4
_CENTER_LENGTH = 3
_SENTINEL_RGB_LENGTH = 3
_MAX_TILE_ZOOM = 30


def require_dataset_id(dataset_id: str | int) -> str:
    """Validate a terrain dataset identifier (numeric layer ID or dataset name)."""
    if isinstance(dataset_id, int) and not isinstance(dataset_id, bool):
        if dataset_id < 0:
            raise HonuaTerrainError("dataset_id must be non-negative.")
        return str(dataset_id)
    if not isinstance(dataset_id, str) or not dataset_id.strip():
        raise HonuaTerrainError("dataset_id must be a non-empty string or non-negative integer.")
    return dataset_id.strip()


def terrain_dataset_path(root: str, dataset_id: str | int, suffix: str) -> str:
    """Build an escaped ``/terrain/{datasetId}/{suffix}`` request path."""
    segment = _encode_path_segment(require_dataset_id(dataset_id))
    return f"{root.rstrip('/')}/{segment}/{suffix.lstrip('/')}"


def validate_xyz_tile_coord(coord: TerrainTileCoord) -> TerrainTileCoord:
    """Validate WebMercator XYZ tile coordinates for Terrain-RGB tiles."""
    if coord.z < 0 or coord.z > _MAX_TILE_ZOOM:
        raise HonuaTerrainError(f"Invalid tile zoom z={coord.z}.")
    limit = 1 << coord.z
    if coord.x < 0 or coord.x >= limit or coord.y < 0 or coord.y >= limit:
        raise HonuaTerrainError(
            f"Terrain-RGB XYZ coordinates z={coord.z}, x={coord.x}, y={coord.y} are outside 0..{limit - 1}."
        )
    return coord


def validate_tms_tile_coord(coord: TerrainTileCoord) -> TerrainTileCoord:
    """Validate geographic EPSG:4326 TMS tile coordinates for Quantized-Mesh tiles."""
    if coord.z < 0 or coord.z > _MAX_TILE_ZOOM:
        raise HonuaTerrainError(f"Invalid tile zoom z={coord.z}.")
    rows = 1 << coord.z
    cols = rows * 2
    if coord.x < 0 or coord.x >= cols or coord.y < 0 or coord.y >= rows:
        raise HonuaTerrainError(
            f"Quantized-Mesh TMS coordinates z={coord.z}, x={coord.x}, y={coord.y} "
            f"are outside x=0..{cols - 1}, y=0..{rows - 1}."
        )
    return coord


def build_quantized_mesh_tile_request(
    options: QuantizedMeshTileOptions | None,
) -> tuple[dict[str, str] | None, dict[str, str]]:
    """Build query parameters and Accept header for a ``.terrain`` tile request."""
    extensions = tuple(ext.strip() for ext in (options.extensions if options else ()) if ext.strip())
    if not extensions:
        return None, {"Accept": QUANTIZED_MESH_MEDIA_TYPE}
    joined = "-".join(extensions)
    return (
        {"extensions": joined},
        {"Accept": f"{QUANTIZED_MESH_MEDIA_TYPE}; extensions={joined}"},
    )


def _validate_channel(value: int, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > _RGB_MAX_CHANNEL:
        raise HonuaTerrainError(f"Channel {name!r} must be an integer in 0..255.")


def decode_terrain_rgb(pixel: Sequence[int]) -> float | None:
    """Decode a Mapbox Terrain-RGB ``(R, G, B)`` or ``(R, G, B, A)`` pixel to meters, or ``None`` for NoData."""
    if len(pixel) not in {_CENTER_LENGTH, _BOUNDS_LENGTH}:
        raise HonuaTerrainError("pixel must contain 3 (RGB) or 4 (RGBA) integer channels.")
    red, green, blue = pixel[0], pixel[1], pixel[2]
    alpha = pixel[3] if len(pixel) == _BOUNDS_LENGTH else _RGB_MAX_CHANNEL
    _validate_channel(red, "red")
    _validate_channel(green, "green")
    _validate_channel(blue, "blue")
    _validate_channel(alpha, "alpha")
    if alpha == 0:
        return None
    raw = red * _RGB_RED_FACTOR + green * _RGB_GREEN_FACTOR + blue
    return round(TERRAIN_RGB_OFFSET_METERS + (raw * TERRAIN_RGB_SCALE_METERS), 4)


def encode_terrain_rgb(elevation_meters: float) -> tuple[int, int, int]:
    """Encode an elevation in meters to a Mapbox Terrain-RGB ``(R, G, B)`` triple."""
    if not math.isfinite(elevation_meters):
        raise HonuaTerrainError("elevation_meters must be a finite number.")
    scaled = round((elevation_meters - TERRAIN_RGB_OFFSET_METERS) / TERRAIN_RGB_SCALE_METERS)
    if scaled < 0 or scaled > _MAX_RGB_VALUE:
        raise HonuaTerrainError(f"elevation_meters={elevation_meters} is outside Terrain-RGB representable range.")
    red = (scaled >> 16) & _RGB_MAX_CHANNEL
    green = (scaled >> 8) & _RGB_MAX_CHANNEL
    blue = scaled & _RGB_MAX_CHANNEL
    return red, green, blue


def _opt_str(payload: Mapping[str, Any], key: str) -> str | None:
    val = payload.get(key)
    return val if isinstance(val, str) else None


def _opt_float(payload: Mapping[str, Any], key: str) -> float | None:
    val = payload.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise HonuaTerrainError(f"Expected numeric field {key!r} in terrain response.")
    return float(val)


def _opt_int(payload: Mapping[str, Any], key: str) -> int | None:
    val = payload.get(key)
    if val is None:
        return None
    if isinstance(val, bool) or not isinstance(val, int):
        raise HonuaTerrainError(f"Expected integer field {key!r} in terrain response.")
    return val


def _str_tuple(raw: Any) -> tuple[str, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(str(item) for item in raw if isinstance(item, str))


def _bounds_tuple(raw: Any) -> tuple[float, float, float, float] | None:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or len(raw) != _BOUNDS_LENGTH:
        return None
    return (float(raw[0]), float(raw[1]), float(raw[2]), float(raw[3]))


def _center_tuple(raw: Any) -> tuple[float, float, float] | None:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or len(raw) != _CENTER_LENGTH:
        return None
    return (float(raw[0]), float(raw[1]), float(raw[2]))


def _parse_extent(raw: Any) -> TerrainExtentMetadata | None:
    if not isinstance(raw, Mapping):
        return None
    return TerrainExtentMetadata(
        xmin=float(raw.get("xmin", 0.0)),
        ymin=float(raw.get("ymin", 0.0)),
        xmax=float(raw.get("xmax", 0.0)),
        ymax=float(raw.get("ymax", 0.0)),
        srid=_opt_int(raw, "srid"),
    )


def _parse_source(raw: Any) -> TerrainSourceMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    raster_ids_raw = data.get("rasterIds", ())
    raster_ids = tuple(
        int(item)
        for item in (raster_ids_raw if isinstance(raster_ids_raw, Sequence) else ())
        if isinstance(item, int) and not isinstance(item, bool)
    )
    return TerrainSourceMetadata(
        dataset_id=_opt_str(data, "datasetId") or "",
        layer_id=_opt_int(data, "layerId") or 0,
        raster_ids=raster_ids,
        raster_count=_opt_int(data, "rasterCount") or 0,
        source_crs=_opt_str(data, "sourceCrs"),
        source_srid=_opt_int(data, "sourceSrid"),
        source_extent=_parse_extent(data.get("sourceExtent")),
        pixel_type=_opt_str(data, "pixelType"),
        band_count=_opt_int(data, "bandCount"),
        vertical_unit=_opt_str(data, "verticalUnit"),
        vertical_datum=_opt_str(data, "verticalDatum"),
        vertical_unit_assumption=_opt_str(data, "verticalUnitAssumption")
        or "Source values are encoded as meters when no vertical unit is declared.",
    )


def _parse_coverage(raw: Any) -> TerrainCoverageMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return TerrainCoverageMetadata(
        wgs84_bounds=_bounds_tuple(data.get("wgs84Bounds")),
        min_zoom=_opt_int(data, "minZoom") or 0,
        max_zoom=_opt_int(data, "maxZoom") or 0,
        raster_count=_opt_int(data, "rasterCount") or 0,
        has_coverage=bool(data.get("hasCoverage", False)),
    )


def _parse_capability_status(raw: Any, default_format: str) -> TerrainCapabilityStatus:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return TerrainCapabilityStatus(
        capability=_opt_str(data, "capability") or "",
        format=_opt_str(data, "format") or default_format,
        available=bool(data.get("available", False)),
        status=_opt_str(data, "status") or "unavailable",
        href=_opt_str(data, "href"),
        reasons=_str_tuple(data.get("reasons")),
    )


def _parse_capabilities(raw: Any) -> TerrainCapabilitiesMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return TerrainCapabilitiesMetadata(
        terrain_rgb=_parse_capability_status(data.get("terrainRgb"), "terrain-rgb"),
        quantized_mesh=_parse_capability_status(data.get("quantizedMesh"), "quantized-mesh-1.0"),
    )


def _parse_links(raw: Any) -> tuple[TerrainLinkMetadata, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    return tuple(
        TerrainLinkMetadata(
            rel=_opt_str(item, "rel") or "",
            href=_opt_str(item, "href") or "",
            media_type=_opt_str(item, "type") or "application/json",
            format=_opt_str(item, "format") or "",
            title=_opt_str(item, "title") or "",
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _parse_encoding(raw: Any) -> TerrainEncodingMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return TerrainEncodingMetadata(
        encoding_type=_opt_str(data, "type") or "mapbox-terrain-rgb",
        formula=_opt_str(data, "formula") or "elevationMeters = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)",
        units=_opt_str(data, "units") or "meters",
        tile_size=_opt_int(data, "tileSize") or 256,
    )


def _parse_no_data(raw: Any) -> TerrainNoDataMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    sentinel_raw = data.get("terrainRgbSentinel")
    sentinel = (
        (int(sentinel_raw[0]), int(sentinel_raw[1]), int(sentinel_raw[2]))
        if isinstance(sentinel_raw, Sequence) and len(sentinel_raw) == _SENTINEL_RGB_LENGTH
        else (0, 0, 0)
    )
    sentinel_meters = _opt_float(data, "terrainRgbSentinelMeters")
    return TerrainNoDataMetadata(
        source_no_data_value=_opt_float(data, "sourceNoDataValue"),
        terrain_rgb_sentinel_meters=TERRAIN_RGB_NODATA_SENTINEL if sentinel_meters is None else sentinel_meters,
        terrain_rgb_sentinel=sentinel,
        semantics=_opt_str(data, "semantics") or "",
    )


def parse_terrain_metadata(payload: Mapping[str, Any]) -> TerrainMetadata:
    """Parse ``GET /terrain/{datasetId}/tile.json`` response."""
    return TerrainMetadata(
        tilejson=_opt_str(payload, "tilejson") or "3.0.0",
        name=_opt_str(payload, "name"),
        description=_opt_str(payload, "description"),
        attribution=_opt_str(payload, "attribution"),
        scheme=_opt_str(payload, "scheme") or "xyz",
        tiles=_str_tuple(payload.get("tiles")),
        min_zoom=_opt_int(payload, "minzoom") or 0,
        max_zoom=_opt_int(payload, "maxzoom") or 0,
        bounds=_bounds_tuple(payload.get("bounds")),
        center=_center_tuple(payload.get("center")),
        format=_opt_str(payload, "format") or "terrain-rgb",
        encoding=_parse_encoding(payload.get("encoding")),
        source=_parse_source(payload.get("source")),
        no_data=_parse_no_data(payload.get("noData")),
        coverage=_parse_coverage(payload.get("coverage")),
        capabilities=_parse_capabilities(payload.get("capabilities")),
        links=_parse_links(payload.get("links")),
        supported=bool(payload.get("supported", False)),
        unsupported_reasons=_str_tuple(payload.get("unsupportedReasons")),
    )


def _parse_available_ranges(raw: Any) -> tuple[tuple[QuantizedMeshTileRange, ...], ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    levels: list[tuple[QuantizedMeshTileRange, ...]] = []
    for level in raw:
        if not isinstance(level, Sequence) or isinstance(level, (str, bytes)):
            levels.append(())
            continue
        ranges = tuple(
            QuantizedMeshTileRange(
                start_x=int(item.get("startX", 0)),
                start_y=int(item.get("startY", 0)),
                end_x=int(item.get("endX", 0)),
                end_y=int(item.get("endY", 0)),
            )
            for item in level
            if isinstance(item, Mapping)
        )
        levels.append(ranges)
    return tuple(levels)


def parse_quantized_mesh_metadata(payload: Mapping[str, Any]) -> QuantizedMeshLayerMetadata:
    """Parse ``GET /terrain/{datasetId}/layer.json`` response."""
    return QuantizedMeshLayerMetadata(
        tilejson=_opt_str(payload, "tilejson") or "2.1.0",
        name=_opt_str(payload, "name"),
        description=_opt_str(payload, "description"),
        attribution=_opt_str(payload, "attribution"),
        version=_opt_str(payload, "version") or "1.1.0",
        format=_opt_str(payload, "format") or "quantized-mesh-1.0",
        scheme=_opt_str(payload, "scheme") or "tms",
        crs=_opt_str(payload, "projection") or "EPSG:4326",
        bounds=_bounds_tuple(payload.get("bounds")),
        min_zoom=_opt_int(payload, "minzoom") or 0,
        max_zoom=_opt_int(payload, "maxzoom") or 0,
        tiles=_str_tuple(payload.get("tiles")),
        extensions=_str_tuple(payload.get("extensions")),
        available=_parse_available_ranges(payload.get("available")),
        coverage=_parse_coverage(payload.get("coverage")),
        capabilities=_parse_capabilities(payload.get("capabilities")),
        links=_parse_links(payload.get("links")),
        source=_parse_source(payload.get("source")),
        supported=bool(payload.get("supported", False)),
        unsupported_reasons=_str_tuple(payload.get("unsupportedReasons")),
    )
