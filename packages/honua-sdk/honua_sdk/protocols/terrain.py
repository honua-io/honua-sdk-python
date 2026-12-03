"""Terrain (Terrain-RGB, Quantized-Mesh, and elevation queries) protocol clients."""

from __future__ import annotations

from honua_sdk._client_protocol import SupportsAsyncRequest, SupportsSyncRequest

from ._base import BinaryResponse, _AsyncProtocol, _SyncProtocol
from ._scene_models import ElevationProfile, ElevationProfileSample, ElevationSourceMetadata, ElevationValue
from ._terrain_codec import (
    build_quantized_mesh_tile_request,
    decode_terrain_rgb,
    encode_terrain_rgb,
    parse_quantized_mesh_metadata,
    parse_terrain_metadata,
    require_dataset_id,
    terrain_dataset_path,
    validate_tms_tile_coord,
    validate_xyz_tile_coord,
)
from ._terrain_models import (
    OCT_VERTEX_NORMALS_EXTENSION,
    QUANTIZED_MESH_MEDIA_TYPE,
    QUANTIZED_MESH_NORMALS_MEDIA_TYPE,
    TERRAIN_RGB_NODATA_SENTINEL,
    TERRAIN_RGB_OFFSET_METERS,
    TERRAIN_RGB_SCALE_METERS,
    ElevationPointQuery,
    ElevationProfileQuery,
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
from .scenes import AsyncElevationClient, ElevationClient

__all__ = [
    "OCT_VERTEX_NORMALS_EXTENSION",
    "QUANTIZED_MESH_MEDIA_TYPE",
    "QUANTIZED_MESH_NORMALS_MEDIA_TYPE",
    "TERRAIN_RGB_NODATA_SENTINEL",
    "TERRAIN_RGB_OFFSET_METERS",
    "TERRAIN_RGB_SCALE_METERS",
    "AsyncTerrainClient",
    "ElevationPointQuery",
    "ElevationProfile",
    "ElevationProfileQuery",
    "ElevationProfileSample",
    "ElevationSourceMetadata",
    "ElevationValue",
    "HonuaTerrainError",
    "QuantizedMeshLayerMetadata",
    "QuantizedMeshTileOptions",
    "QuantizedMeshTileRange",
    "TerrainCapabilitiesMetadata",
    "TerrainCapabilityStatus",
    "TerrainClient",
    "TerrainCoverageMetadata",
    "TerrainEncodingMetadata",
    "TerrainExtentMetadata",
    "TerrainLinkMetadata",
    "TerrainMetadata",
    "TerrainNoDataMetadata",
    "TerrainSourceMetadata",
    "TerrainTileCoord",
    "decode_terrain_rgb",
    "encode_terrain_rgb",
]

_DEFAULT_TERRAIN_ROOT = "/terrain"


# gen_sync: begin TerrainClient from AsyncTerrainClient
# AUTO-GENERATED from AsyncTerrainClient by scripts/gen_sync.py — do not edit by hand.
class TerrainClient(_SyncProtocol):
    """Synchronous client for Honua Terrain-RGB, Quantized-Mesh, and elevation endpoints."""

    root = _DEFAULT_TERRAIN_ROOT

    def __init__(self, client: SupportsSyncRequest) -> None:
        super().__init__(client)
        self._elevation = ElevationClient(client)

    def terrain_rgb_metadata(self, dataset_id: str | int) -> TerrainMetadata:
        """Fetch TileJSON 3.0 Terrain-RGB metadata (``/terrain/{datasetId}/tile.json``)."""
        path = terrain_dataset_path(self.root, dataset_id, "tile.json")
        return parse_terrain_metadata(self._json("GET", path))

    def terrain_rgb_tile(self, dataset_id: str | int, coord: TerrainTileCoord) -> BinaryResponse:
        """Fetch a 256x256 Terrain-RGB PNG tile (``/terrain/{datasetId}/{z}/{x}/{y}.png``)."""
        valid = validate_xyz_tile_coord(coord)
        path = terrain_dataset_path(self.root, dataset_id, f"{valid.z}/{valid.x}/{valid.y}.png")
        return self._binary_response(path)

    def quantized_mesh_metadata(self, dataset_id: str | int) -> QuantizedMeshLayerMetadata:
        """Fetch Cesium quantized-mesh-1.0 manifest (``/terrain/{datasetId}/layer.json``)."""
        path = terrain_dataset_path(self.root, dataset_id, "layer.json")
        return parse_quantized_mesh_metadata(self._json("GET", path))

    def quantized_mesh_tile(
        self,
        dataset_id: str | int,
        coord: TerrainTileCoord,
        options: QuantizedMeshTileOptions | None = None,
    ) -> BinaryResponse:
        """Fetch a quantized-mesh-1.0 ``.terrain`` tile over the EPSG:4326 TMS grid."""
        valid = validate_tms_tile_coord(coord)
        path = terrain_dataset_path(self.root, dataset_id, f"{valid.z}/{valid.x}/{valid.y}.terrain")
        params, headers = build_quantized_mesh_tile_request(options)
        return self._binary_response(
            path,
            params=params,
            timeout=options.timeout if options is not None else None,
            extra_headers=headers,
        )

    def elevation_value(self, dataset_id: str | int, query: ElevationPointQuery) -> ElevationValue:
        """Query numeric elevation at a single coordinate via ``/elevation/{datasetId}/value``."""
        return self._elevation.value(
            require_dataset_id(dataset_id),
            x=query.x,
            y=query.y,
            srid=query.srid,
            mosaic_rule=query.mosaic_rule,
        )

    def elevation_profile(self, dataset_id: str | int, query: ElevationProfileQuery) -> ElevationProfile:
        """Sample elevations along a WKT LineString via ``/elevation/{datasetId}/profile``."""
        return self._elevation.profile(
            require_dataset_id(dataset_id),
            line=query.line,
            sample_count=query.sample_count,
            interval=query.interval,
            srid=query.srid,
            mosaic_rule=query.mosaic_rule,
        )
# gen_sync: end TerrainClient


class AsyncTerrainClient(_AsyncProtocol):
    """Asynchronous client for Honua Terrain-RGB, Quantized-Mesh, and elevation endpoints."""

    root = _DEFAULT_TERRAIN_ROOT

    def __init__(self, client: SupportsAsyncRequest) -> None:
        super().__init__(client)
        self._elevation = AsyncElevationClient(client)

    async def terrain_rgb_metadata(self, dataset_id: str | int) -> TerrainMetadata:
        """Fetch TileJSON 3.0 Terrain-RGB metadata (``/terrain/{datasetId}/tile.json``)."""
        path = terrain_dataset_path(self.root, dataset_id, "tile.json")
        return parse_terrain_metadata(await self._json("GET", path))

    async def terrain_rgb_tile(self, dataset_id: str | int, coord: TerrainTileCoord) -> BinaryResponse:
        """Fetch a 256x256 Terrain-RGB PNG tile (``/terrain/{datasetId}/{z}/{x}/{y}.png``)."""
        valid = validate_xyz_tile_coord(coord)
        path = terrain_dataset_path(self.root, dataset_id, f"{valid.z}/{valid.x}/{valid.y}.png")
        return await self._binary_response(path)

    async def quantized_mesh_metadata(self, dataset_id: str | int) -> QuantizedMeshLayerMetadata:
        """Fetch Cesium quantized-mesh-1.0 manifest (``/terrain/{datasetId}/layer.json``)."""
        path = terrain_dataset_path(self.root, dataset_id, "layer.json")
        return parse_quantized_mesh_metadata(await self._json("GET", path))

    async def quantized_mesh_tile(
        self,
        dataset_id: str | int,
        coord: TerrainTileCoord,
        options: QuantizedMeshTileOptions | None = None,
    ) -> BinaryResponse:
        """Fetch a quantized-mesh-1.0 ``.terrain`` tile over the EPSG:4326 TMS grid."""
        valid = validate_tms_tile_coord(coord)
        path = terrain_dataset_path(self.root, dataset_id, f"{valid.z}/{valid.x}/{valid.y}.terrain")
        params, headers = build_quantized_mesh_tile_request(options)
        return await self._binary_response(
            path,
            params=params,
            timeout=options.timeout if options is not None else None,
            extra_headers=headers,
        )

    async def elevation_value(self, dataset_id: str | int, query: ElevationPointQuery) -> ElevationValue:
        """Query numeric elevation at a single coordinate via ``/elevation/{datasetId}/value``."""
        return await self._elevation.value(
            require_dataset_id(dataset_id),
            x=query.x,
            y=query.y,
            srid=query.srid,
            mosaic_rule=query.mosaic_rule,
        )

    async def elevation_profile(self, dataset_id: str | int, query: ElevationProfileQuery) -> ElevationProfile:
        """Sample elevations along a WKT LineString via ``/elevation/{datasetId}/profile``."""
        return await self._elevation.profile(
            require_dataset_id(dataset_id),
            line=query.line,
            sample_count=query.sample_count,
            interval=query.interval,
            srid=query.srid,
            mosaic_rule=query.mosaic_rule,
        )
