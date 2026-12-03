"""GeoServices VectorTileServer protocol clients for Honua Server."""

from __future__ import annotations

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest, client_base_url
from honua_sdk.models import ServiceAddress

from ._base import BinaryResponse, JsonObject, _AsyncProtocol, _SyncProtocol
from ._vector_tiles_codec import (
    build_glyph_path,
    build_sprite_path,
    build_style_resource_path,
    build_tile_path,
    build_tilemap_path,
    parse_vector_tile_map,
    parse_vector_tile_metadata,
    resolve_vector_tile_service_path,
)
from ._vector_tiles_models import (
    MAX_TILEMAP_DIMENSION,
    MVT_CONTENT_TYPE,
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

__all__ = [
    "MAX_TILEMAP_DIMENSION",
    "MVT_CONTENT_TYPE",
    "AsyncVectorTileServerClient",
    "HonuaVectorTileError",
    "VectorTileCoord",
    "VectorTileExtent",
    "VectorTileInfo",
    "VectorTileLod",
    "VectorTileMap",
    "VectorTileMapLocation",
    "VectorTileMapRequest",
    "VectorTileOrigin",
    "VectorTileServerClient",
    "VectorTileServerMetadata",
    "VectorTileSpatialReference",
]


# gen_sync: begin VectorTileServerClient from AsyncVectorTileServerClient
# AUTO-GENERATED from AsyncVectorTileServerClient by scripts/gen_sync.py — do not edit by hand.
class VectorTileServerClient(_SyncProtocol):
    """Synchronous client for Honua GeoServices ``VectorTileServer`` endpoints."""

    def __init__(self, client: SupportsSyncRequest, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_vector_tile_service_path(service_id, base_url=str(client_base_url(client)))

    def metadata(self) -> VectorTileServerMetadata:
        """Fetch VectorTileServer service metadata (``tileInfo``, extents, style/tilemap paths)."""
        return parse_vector_tile_metadata(self._json("GET", self.path, params={"f": "json"}))

    def style(self) -> JsonObject:
        """Fetch the default Mapbox GL style JSON (``/resources/styles``)."""
        return self._json("GET", f"{self.path}/resources/styles")

    def style_resource(self, resource_path: str = "root.json") -> JsonObject:
        """Fetch a style JSON sub-resource (e.g. ``root.json``)."""
        return self._json("GET", build_style_resource_path(self.path, resource_path))

    def sprite(self, sprite_resource: str = "sprite.json") -> BinaryResponse:
        """Fetch a sprite index or image resource (e.g. ``sprite.json``, ``sprite.png``)."""
        return self._binary_response(build_sprite_path(self.path, sprite_resource))

    def glyphs(self, fontstack: str, glyph_range: str) -> BinaryResponse:
        """Fetch a PBF glyph range for a fontstack (e.g. ``0-255``)."""
        return self._binary_response(build_glyph_path(self.path, fontstack, glyph_range))

    def tilemap(self, request: VectorTileMapRequest | None = None) -> VectorTileMap:
        """Fetch the root or block tile-availability index (``/tilemap``)."""
        return parse_vector_tile_map(self._json("GET", build_tilemap_path(self.path, request)))

    def tile(self, coord: VectorTileCoord) -> BinaryResponse:
        """Fetch a protobuf Mapbox Vector Tile (``/tile/{z}/{y}/{x}.pbf``)."""
        return self._binary_response(
            build_tile_path(self.path, coord),
            extra_headers={"Accept": MVT_CONTENT_TYPE},
        )
# gen_sync: end VectorTileServerClient


class AsyncVectorTileServerClient(_AsyncProtocol):
    """Asynchronous client for Honua GeoServices ``VectorTileServer`` endpoints."""

    def __init__(self, client: SupportsAsyncRequest, service_id: str | ServiceAddress) -> None:
        super().__init__(client)
        self.service_id = service_id
        self.path = resolve_vector_tile_service_path(service_id, base_url=str(client_base_url(client)))

    async def metadata(self) -> VectorTileServerMetadata:
        """Fetch VectorTileServer service metadata (``tileInfo``, extents, style/tilemap paths)."""
        return parse_vector_tile_metadata(await self._json("GET", self.path, params={"f": "json"}))

    async def style(self) -> JsonObject:
        """Fetch the default Mapbox GL style JSON (``/resources/styles``)."""
        return await self._json("GET", f"{self.path}/resources/styles")

    async def style_resource(self, resource_path: str = "root.json") -> JsonObject:
        """Fetch a style JSON sub-resource (e.g. ``root.json``)."""
        return await self._json("GET", build_style_resource_path(self.path, resource_path))

    async def sprite(self, sprite_resource: str = "sprite.json") -> BinaryResponse:
        """Fetch a sprite index or image resource (e.g. ``sprite.json``, ``sprite.png``)."""
        return await self._binary_response(build_sprite_path(self.path, sprite_resource))

    async def glyphs(self, fontstack: str, glyph_range: str) -> BinaryResponse:
        """Fetch a PBF glyph range for a fontstack (e.g. ``0-255``)."""
        return await self._binary_response(build_glyph_path(self.path, fontstack, glyph_range))

    async def tilemap(self, request: VectorTileMapRequest | None = None) -> VectorTileMap:
        """Fetch the root or block tile-availability index (``/tilemap``)."""
        return parse_vector_tile_map(await self._json("GET", build_tilemap_path(self.path, request)))

    async def tile(self, coord: VectorTileCoord) -> BinaryResponse:
        """Fetch a protobuf Mapbox Vector Tile (``/tile/{z}/{y}/{x}.pbf``)."""
        return await self._binary_response(
            build_tile_path(self.path, coord),
            extra_headers={"Accept": MVT_CONTENT_TYPE},
        )
