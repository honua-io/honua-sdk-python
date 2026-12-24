"""Data models and errors for Honua GeoServices VectorTileServer."""

from __future__ import annotations

from dataclasses import dataclass

from honua_sdk._masked_printing import print_without_credentials
from honua_sdk.errors import HonuaError

MAX_TILEMAP_DIMENSION = 32
MVT_CONTENT_TYPE = "application/vnd.mapbox-vector-tile"


class HonuaVectorTileError(HonuaError):
    """Typed client-boundary validation or response failure for VectorTileServer."""


@dataclass(frozen=True, slots=True)
class VectorTileSpatialReference:
    """Spatial reference advertised by VectorTileServer."""

    wkid: int
    latest_wkid: int | None = None


@dataclass(frozen=True, slots=True)
class VectorTileOrigin:
    """Tiling scheme origin coordinate."""

    x: float
    y: float


@dataclass(frozen=True, slots=True)
class VectorTileLod:
    """Level of detail entry inside ``tileInfo.lods``."""

    level: int
    resolution: float
    scale: float


@dataclass(frozen=True, slots=True)
class VectorTileInfo:
    """Tile grid specification returned under ``tileInfo``."""

    rows: int = 512
    cols: int = 512
    dpi: int = 96
    format: str = "pbf"
    origin: VectorTileOrigin | None = None
    spatial_reference: VectorTileSpatialReference | None = None
    lods: tuple[VectorTileLod, ...] = ()


@dataclass(frozen=True, slots=True)
class VectorTileExtent:
    """Bounding box with spatial reference."""

    xmin: float
    ymin: float
    xmax: float
    ymax: float
    spatial_reference: VectorTileSpatialReference


@print_without_credentials
@dataclass(frozen=True, slots=True)
class VectorTileServerMetadata:
    """Service descriptor returned by ``GET /rest/services/{serviceId}/VectorTileServer``."""

    name: str | None
    capabilities: str
    service_type: str
    tiles: tuple[str, ...]
    export_tiles_allowed: bool
    min_lod: int
    max_lod: int
    default_styles: str
    tile_map: str
    tile_info: VectorTileInfo | None = None
    full_extent: VectorTileExtent | None = None
    initial_extent: VectorTileExtent | None = None


@dataclass(frozen=True, slots=True)
class VectorTileMapLocation:
    """Tile coordinate window described by a ``VectorTileMap`` block."""

    left: int
    top: int
    width: int
    height: int


@dataclass(frozen=True, slots=True)
class VectorTileMap:
    """Sparse tile-availability index returned by ``/tilemap``."""

    adjusted: bool
    location: VectorTileMapLocation
    data: tuple[int, ...]

    def has_tile(self, col_offset: int, row_offset: int) -> bool:
        """Check whether the tile at ``(col_offset, row_offset)`` within the block exists."""
        if col_offset < 0 or row_offset < 0:
            return False
        if col_offset >= self.location.width or row_offset >= self.location.height:
            return False
        index = row_offset * self.location.width + col_offset
        return index < len(self.data) and self.data[index] != 0


@dataclass(frozen=True, slots=True)
class VectorTileCoord:
    """WebMercatorQuad tile coordinate ``(z, x, y)``."""

    z: int
    x: int
    y: int


@dataclass(frozen=True, slots=True)
class VectorTileMapRequest:
    """Tile block parameters for ``GET /VectorTileServer/tilemap/{z}/{y}/{x}/{width}/{height}``."""

    z: int
    x: int
    y: int
    width: int = 1
    height: int = 1
