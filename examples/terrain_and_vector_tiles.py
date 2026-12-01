"""Runnable offline walkthrough of ``TerrainClient`` and ``VectorTileServerClient``.

Uses ``httpx.MockTransport`` to demonstrate Terrain-RGB metadata/tiles/codec,
Quantized-Mesh 1.0 tiles with ``octvertexnormals``, point and profile elevation
queries, and VectorTileServer metadata, styles, sprites, glyphs, tilemaps, and MVT tiles.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from honua_sdk import HonuaClient
from honua_sdk.protocols.terrain import (
    OCT_VERTEX_NORMALS_EXTENSION,
    QUANTIZED_MESH_MEDIA_TYPE,
    ElevationPointQuery,
    ElevationProfileQuery,
    QuantizedMeshTileOptions,
    TerrainClient,
    TerrainTileCoord,
    decode_terrain_rgb,
    encode_terrain_rgb,
)
from honua_sdk.protocols.vector_tiles import (
    MVT_CONTENT_TYPE,
    VectorTileCoord,
    VectorTileMapRequest,
    VectorTileServerClient,
)

_TERRAIN_SOURCE: dict[str, Any] = {
    "datasetId": "oahu-dem",
    "layerId": 7,
    "rasterIds": [101],
    "rasterCount": 1,
    "sourceCrs": "EPSG:4326",
    "sourceSrid": 4326,
    "pixelType": "32BF",
    "bandCount": 1,
}

_TERRAIN_COVERAGE: dict[str, Any] = {
    "wgs84Bounds": [-158.3, 21.2, -157.6, 21.7],
    "minZoom": 0,
    "maxZoom": 14,
    "rasterCount": 1,
    "hasCoverage": True,
}

_TERRAIN_CAPS: dict[str, Any] = {
    "terrainRgb": {
        "capability": "raster.terrain-rgb",
        "format": "terrain-rgb",
        "available": True,
        "status": "available",
        "href": "https://demo.honua.example/terrain/oahu-dem/tile.json",
        "reasons": [],
    },
    "quantizedMesh": {
        "capability": "serve.terrain-quantized-mesh",
        "format": "quantized-mesh-1.0",
        "available": True,
        "status": "available",
        "href": "https://demo.honua.example/terrain/oahu-dem/layer.json",
        "reasons": [],
    },
}

_TILE_JSON: dict[str, Any] = {
    "tilejson": "3.0.0",
    "name": "Oahu DEM",
    "scheme": "xyz",
    "tiles": ["https://demo.honua.example/terrain/oahu-dem/{z}/{x}/{y}.png"],
    "minzoom": 0,
    "maxzoom": 14,
    "format": "terrain-rgb",
    "encoding": {"type": "terrain-rgb", "units": "meters", "tileSize": 256},
    "source": _TERRAIN_SOURCE,
    "noData": {"terrainRgbSentinelMeters": -10000.0, "terrainRgbSentinel": [0, 0, 0]},
    "coverage": _TERRAIN_COVERAGE,
    "capabilities": _TERRAIN_CAPS,
    "links": [],
    "supported": True,
}

_LAYER_JSON: dict[str, Any] = {
    "tilejson": "2.1.0",
    "name": "Oahu DEM",
    "version": "1.1.0",
    "format": "quantized-mesh-1.0",
    "scheme": "tms",
    "projection": "EPSG:4326",
    "minzoom": 0,
    "maxzoom": 14,
    "tiles": ["https://demo.honua.example/terrain/oahu-dem/{z}/{x}/{y}.terrain"],
    "extensions": [OCT_VERTEX_NORMALS_EXTENSION],
    "available": [[{"startX": 0, "startY": 0, "endX": 1, "endY": 0}]],
    "coverage": _TERRAIN_COVERAGE,
    "capabilities": _TERRAIN_CAPS,
    "links": [],
    "source": _TERRAIN_SOURCE,
    "supported": True,
}

_VT_METADATA: dict[str, Any] = {
    "name": "streets",
    "capabilities": "TilesOnly",
    "type": "indexedVector",
    "tiles": ["tile/{z}/{y}/{x}.pbf"],
    "exportTilesAllowed": False,
    "minLOD": 0,
    "maxLOD": 16,
    "defaultStyles": "resources/styles",
    "tileMap": "tilemap",
}

_VT_BASE = "/rest/services/streets/VectorTileServer"

_JSON_ROUTES: dict[str, dict[str, Any]] = {
    "/terrain/oahu-dem/tile.json": _TILE_JSON,
    "/terrain/oahu-dem/layer.json": _LAYER_JSON,
    "/elevation/oahu-dem/value": {
        "datasetId": "oahu-dem",
        "layerId": 7,
        "elevation": 232.4,
        "noData": False,
        "outOfBounds": False,
        "x": -157.805,
        "y": 21.261,
        "querySrid": 4326,
        "source": {"rasterIds": [101], "rasterCount": 1, "sourceSrid": 4326},
    },
    "/elevation/oahu-dem/profile": {
        "datasetId": "oahu-dem",
        "layerId": 7,
        "sampleCount": 2,
        "lineLengthMeters": 1200.5,
        "lineSrid": 4326,
        "isAllNoData": False,
        "samples": [
            {"distanceMeters": 0.0, "elevation": 100.0, "noData": False},
            {"distanceMeters": 1200.5, "elevation": 232.4, "noData": False},
        ],
        "source": {"rasterIds": [101], "rasterCount": 1, "sourceSrid": 4326},
    },
    _VT_BASE: _VT_METADATA,
    f"{_VT_BASE}/resources/styles": {"version": 8, "sources": {}, "layers": []},
    f"{_VT_BASE}/tilemap/10/400/200/2/2": {
        "adjusted": False,
        "location": {"left": 200, "top": 400, "width": 2, "height": 2},
        "data": [1, 0, 1, 1],
    },
}

_BINARY_ROUTES: dict[str, tuple[int, bytes, str]] = {
    "/terrain/oahu-dem/10/62/448.png": (200, b"\x89PNG\r\n\x1a\nterrain", "image/png"),
    "/terrain/oahu-dem/0/0/0.terrain": (200, b"QUANTIZED_MESH_BYTES", QUANTIZED_MESH_MEDIA_TYPE),
    f"{_VT_BASE}/resources/sprites/sprite.json": (200, b"{}", "application/json"),
    f"{_VT_BASE}/resources/fonts/Noto Sans/0-255.pbf": (200, b"GLYPH_PBF", "application/x-protobuf"),
    f"{_VT_BASE}/tile/10/400/200.pbf": (200, b"MVT_TILE_BYTES", MVT_CONTENT_TYPE),
    f"{_VT_BASE}/tile/10/400/201.pbf": (204, b"", MVT_CONTENT_TYPE),
}


@dataclass(frozen=True)
class TerrainAndVectorTilesSummary:
    """Structured receipt produced by :func:`run_example`."""

    terrain_name: str
    terrain_rgb_bytes: int
    codec_decoded_meters: float
    quantized_mesh_bytes: int
    point_elevation_meters: float
    profile_sample_count: int
    vector_service_name: str
    tilemap_has_origin: bool
    mvt_tile_bytes: int
    empty_tile_status: int


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving Terrain and VectorTileServer routes."""

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path in _JSON_ROUTES:
            return httpx.Response(200, json=_JSON_ROUTES[path])
        if path in _BINARY_ROUTES:
            status, body, content_type = _BINARY_ROUTES[path]
            return httpx.Response(status, content=body, headers={"content-type": content_type})
        return httpx.Response(404, json={"error": {"code": 404, "message": f"No mock route for {path}"}})

    return httpx.MockTransport(handler)


def _run_terrain(client: HonuaClient) -> tuple[str, int, float, int, float, int]:
    terrain = TerrainClient(client)
    rgb_meta = terrain.terrain_rgb_metadata("oahu-dem")
    rgb_tile = terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(z=10, x=62, y=448))
    decoded_m = decode_terrain_rgb(encode_terrain_rgb(232.4)) or 0.0

    terrain.quantized_mesh_metadata("oahu-dem")
    qm_tile = terrain.quantized_mesh_tile(
        "oahu-dem",
        TerrainTileCoord(z=0, x=0, y=0),
        QuantizedMeshTileOptions(extensions=(OCT_VERTEX_NORMALS_EXTENSION,)),
    )
    point = terrain.elevation_value("oahu-dem", ElevationPointQuery(x=-157.805, y=21.261, srid=4326))
    profile = terrain.elevation_profile(
        "oahu-dem",
        ElevationProfileQuery(line="LINESTRING(-157.82 21.26, -157.80 21.27)", sample_count=2, srid=4326),
    )
    return (
        rgb_meta.name or "oahu-dem",
        len(rgb_tile.content),
        decoded_m,
        len(qm_tile.content),
        point.elevation or 0.0,
        len(profile.samples),
    )


def _run_vector_tiles(client: HonuaClient) -> tuple[str, bool, int, int]:
    vt = VectorTileServerClient(client, "streets")
    vt_meta = vt.metadata()
    vt.style()
    vt.sprite("sprite.json")
    vt.glyphs("Noto Sans", "0-255.pbf")
    tilemap = vt.tilemap(VectorTileMapRequest(z=10, x=200, y=400, width=2, height=2))
    mvt = vt.tile(VectorTileCoord(z=10, x=200, y=400))
    empty = vt.tile(VectorTileCoord(z=10, x=201, y=400))
    return vt_meta.name or "streets", tilemap.has_tile(0, 0), len(mvt.content), empty.status_code


def run_example(transport: httpx.BaseTransport | None = None) -> TerrainAndVectorTilesSummary:
    """Run Terrain-RGB, Quantized-Mesh, Elevation, and VectorTileServer workflows."""
    active_transport = transport or build_mock_transport()
    with HonuaClient("https://demo.honua.example", transport=active_transport) as client:
        terrain_name, rgb_bytes, decoded_m, qm_bytes, point_m, samples = _run_terrain(client)
        vt_name, has_origin, mvt_bytes, empty_status = _run_vector_tiles(client)

    return TerrainAndVectorTilesSummary(
        terrain_name=terrain_name,
        terrain_rgb_bytes=rgb_bytes,
        codec_decoded_meters=decoded_m,
        quantized_mesh_bytes=qm_bytes,
        point_elevation_meters=point_m,
        profile_sample_count=samples,
        vector_service_name=vt_name,
        tilemap_has_origin=has_origin,
        mvt_tile_bytes=mvt_bytes,
        empty_tile_status=empty_status,
    )


def format_summary(summary: TerrainAndVectorTilesSummary) -> str:
    """Format a :class:`TerrainAndVectorTilesSummary` for terminal output."""
    return "\n".join(
        [
            f"Terrain dataset: {summary.terrain_name} (RGB tile: {summary.terrain_rgb_bytes} B, QM tile: {summary.quantized_mesh_bytes} B)",
            f"Terrain-RGB codec round-trip: {summary.codec_decoded_meters:.1f} m",
            f"Elevation value: {summary.point_elevation_meters:.1f} m ({summary.profile_sample_count} profile samples)",
            f"VectorTileServer: {summary.vector_service_name} (tilemap[0,0]={summary.tilemap_has_origin}, MVT={summary.mvt_tile_bytes} B, empty={summary.empty_tile_status})",
        ]
    )


def main() -> int:
    """Run the offline terrain and vector tiles example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
