"""Wire-format codec, coordinate validation, and Terrain-RGB math for Terrain endpoints."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

from honua_sdk._http import encode_path_segment

from ._json_parsers import int_tuple, opt_float, opt_int, opt_str, str_tuple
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
    segment = encode_path_segment(require_dataset_id(dataset_id))
    return f"{root.rstrip('/')}/{segment}/{suffix.lstrip('/')}"


def _require_coord_ints(coord: TerrainTileCoord) -> None:
    if any(isinstance(v, bool) or not isinstance(v, int) for v in (coord.z, coord.x, coord.y)):
        raise HonuaTerrainError("Terrain tile coordinates (z, x, y) must be integers.")


def validate_xyz_tile_coord(coord: TerrainTileCoord) -> TerrainTileCoord:
    """Validate WebMercator XYZ tile coordinates for Terrain-RGB tiles."""
    _require_coord_ints(coord)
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
    _require_coord_ints(coord)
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
    if (
        isinstance(elevation_meters, bool)
        or not isinstance(elevation_meters, (int, float))
        or not math.isfinite(elevation_meters)
    ):
        raise HonuaTerrainError("elevation_meters must be a finite number.")
    scaled = round((elevation_meters - TERRAIN_RGB_OFFSET_METERS) / TERRAIN_RGB_SCALE_METERS)
    if scaled < 0 or scaled > _MAX_RGB_VALUE:
        raise HonuaTerrainError(f"elevation_meters={elevation_meters} is outside Terrain-RGB representable range.")
    red = (scaled >> 16) & _RGB_MAX_CHANNEL
    green = (scaled >> 8) & _RGB_MAX_CHANNEL
    blue = scaled & _RGB_MAX_CHANNEL
    return red, green, blue


def _finite_tuple(raw: Any, length: int) -> tuple[float, ...] | None:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)) or len(raw) != length:
        return None
    out: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item):
            return None
        out.append(float(item))
    return tuple(out)


def _bounds_tuple(raw: Any) -> tuple[float, float, float, float] | None:
    values = _finite_tuple(raw, _BOUNDS_LENGTH)
    return None if values is None else (values[0], values[1], values[2], values[3])


def _center_tuple(raw: Any) -> tuple[float, float, float] | None:
    values = _finite_tuple(raw, _CENTER_LENGTH)
    return None if values is None else (values[0], values[1], values[2])


def _parse_extent(raw: Any) -> TerrainExtentMetadata | None:
    if not isinstance(raw, Mapping):
        return None
    return TerrainExtentMetadata(
        xmin=float(raw.get("xmin", 0.0)),
        ymin=float(raw.get("ymin", 0.0)),
        xmax=float(raw.get("xmax", 0.0)),
        ymax=float(raw.get("ymax", 0.0)),
        srid=opt_int(raw, "srid", HonuaTerrainError),
    )


def _parse_source(raw: Any) -> TerrainSourceMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    err = HonuaTerrainError
    return TerrainSourceMetadata(
        dataset_id=opt_str(data, "datasetId") or "",
        layer_id=opt_int(data, "layerId", err) or 0,
        raster_ids=int_tuple(data.get("rasterIds")),
        raster_count=opt_int(data, "rasterCount", err) or 0,
        source_crs=opt_str(data, "sourceCrs"),
        source_srid=opt_int(data, "sourceSrid", err),
        source_extent=_parse_extent(data.get("sourceExtent")),
        pixel_type=opt_str(data, "pixelType"),
        band_count=opt_int(data, "bandCount", err),
        vertical_unit=opt_str(data, "verticalUnit"),
        vertical_datum=opt_str(data, "verticalDatum"),
        vertical_unit_assumption=opt_str(data, "verticalUnitAssumption")
        or "Source values are encoded as meters when no vertical unit is declared.",
    )


def _parse_coverage(raw: Any) -> TerrainCoverageMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    err = HonuaTerrainError
    return TerrainCoverageMetadata(
        wgs84_bounds=_bounds_tuple(data.get("wgs84Bounds")),
        min_zoom=opt_int(data, "minZoom", err) or 0,
        max_zoom=opt_int(data, "maxZoom", err) or 0,
        raster_count=opt_int(data, "rasterCount", err) or 0,
        has_coverage=bool(data.get("hasCoverage", False)),
    )


def _parse_capability_status(raw: Any, default_format: str) -> TerrainCapabilityStatus:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return TerrainCapabilityStatus(
        capability=opt_str(data, "capability") or "",
        format=opt_str(data, "format") or default_format,
        available=bool(data.get("available", False)),
        status=opt_str(data, "status") or "unavailable",
        href=opt_str(data, "href"),
        reasons=str_tuple(data.get("reasons")),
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
            rel=opt_str(item, "rel") or "",
            href=opt_str(item, "href") or "",
            media_type=opt_str(item, "type") or "application/json",
            format=opt_str(item, "format") or "",
            title=opt_str(item, "title") or "",
        )
        for item in raw
        if isinstance(item, Mapping)
    )


def _parse_encoding(raw: Any) -> TerrainEncodingMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    return TerrainEncodingMetadata(
        encoding_type=opt_str(data, "type") or "mapbox-terrain-rgb",
        formula=opt_str(data, "formula") or "elevationMeters = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)",
        units=opt_str(data, "units") or "meters",
        tile_size=opt_int(data, "tileSize", HonuaTerrainError) or 256,
    )


def _parse_no_data(raw: Any) -> TerrainNoDataMetadata:
    data: Mapping[str, Any] = raw if isinstance(raw, Mapping) else {}
    err = HonuaTerrainError
    sentinel_raw = data.get("terrainRgbSentinel")
    if (
        isinstance(sentinel_raw, Sequence)
        and not isinstance(sentinel_raw, (str, bytes))
        and len(sentinel_raw) == _SENTINEL_RGB_LENGTH
        and all(isinstance(ch, int) and not isinstance(ch, bool) for ch in sentinel_raw)
    ):
        sentinel = (sentinel_raw[0], sentinel_raw[1], sentinel_raw[2])
    else:
        sentinel = (0, 0, 0)
    sentinel_meters = opt_float(data, "terrainRgbSentinelMeters", err)
    return TerrainNoDataMetadata(
        source_no_data_value=opt_float(data, "sourceNoDataValue", err),
        terrain_rgb_sentinel_meters=TERRAIN_RGB_NODATA_SENTINEL if sentinel_meters is None else sentinel_meters,
        terrain_rgb_sentinel=sentinel,
        semantics=opt_str(data, "semantics") or "",
    )


def parse_terrain_metadata(payload: Mapping[str, Any]) -> TerrainMetadata:
    """Parse ``GET /terrain/{datasetId}/tile.json`` response."""
    err = HonuaTerrainError
    return TerrainMetadata(
        tilejson=opt_str(payload, "tilejson") or "3.0.0",
        name=opt_str(payload, "name"),
        description=opt_str(payload, "description"),
        attribution=opt_str(payload, "attribution"),
        scheme=opt_str(payload, "scheme") or "xyz",
        tiles=str_tuple(payload.get("tiles")),
        min_zoom=opt_int(payload, "minzoom", err) or 0,
        max_zoom=opt_int(payload, "maxzoom", err) or 0,
        bounds=_bounds_tuple(payload.get("bounds")),
        center=_center_tuple(payload.get("center")),
        format=opt_str(payload, "format") or "terrain-rgb",
        encoding=_parse_encoding(payload.get("encoding")),
        source=_parse_source(payload.get("source")),
        no_data=_parse_no_data(payload.get("noData")),
        coverage=_parse_coverage(payload.get("coverage")),
        capabilities=_parse_capabilities(payload.get("capabilities")),
        links=_parse_links(payload.get("links")),
        supported=bool(payload.get("supported", False)),
        unsupported_reasons=str_tuple(payload.get("unsupportedReasons")),
    )


def _parse_available_ranges(raw: Any) -> tuple[tuple[QuantizedMeshTileRange, ...], ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    levels: list[tuple[QuantizedMeshTileRange, ...]] = []
    for level in raw:
        if not isinstance(level, Sequence) or isinstance(level, (str, bytes)):
            levels.append(())
            continue
        err = HonuaTerrainError
        ranges = tuple(
            QuantizedMeshTileRange(
                start_x=opt_int(item, "startX", err) or 0,
                start_y=opt_int(item, "startY", err) or 0,
                end_x=opt_int(item, "endX", err) or 0,
                end_y=opt_int(item, "endY", err) or 0,
            )
            for item in level
            if isinstance(item, Mapping)
        )
        levels.append(ranges)
    return tuple(levels)


def parse_quantized_mesh_metadata(payload: Mapping[str, Any]) -> QuantizedMeshLayerMetadata:
    """Parse ``GET /terrain/{datasetId}/layer.json`` response."""
    err = HonuaTerrainError
    return QuantizedMeshLayerMetadata(
        tilejson=opt_str(payload, "tilejson") or "2.1.0",
        name=opt_str(payload, "name"),
        description=opt_str(payload, "description"),
        attribution=opt_str(payload, "attribution"),
        version=opt_str(payload, "version") or "1.1.0",
        format=opt_str(payload, "format") or "quantized-mesh-1.0",
        scheme=opt_str(payload, "scheme") or "tms",
        crs=opt_str(payload, "projection") or "EPSG:4326",
        bounds=_bounds_tuple(payload.get("bounds")),
        min_zoom=opt_int(payload, "minzoom", err) or 0,
        max_zoom=opt_int(payload, "maxzoom", err) or 0,
        tiles=str_tuple(payload.get("tiles")),
        extensions=str_tuple(payload.get("extensions")),
        available=_parse_available_ranges(payload.get("available")),
        coverage=_parse_coverage(payload.get("coverage")),
        capabilities=_parse_capabilities(payload.get("capabilities")),
        links=_parse_links(payload.get("links")),
        source=_parse_source(payload.get("source")),
        supported=bool(payload.get("supported", False)),
        unsupported_reasons=str_tuple(payload.get("unsupportedReasons")),
    )
