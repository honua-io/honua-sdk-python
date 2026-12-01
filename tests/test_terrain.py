"""Tests for TerrainClient, AsyncTerrainClient, and Terrain-RGB codec."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.protocols.terrain import (
    OCT_VERTEX_NORMALS_EXTENSION,
    QUANTIZED_MESH_MEDIA_TYPE,
    QUANTIZED_MESH_NORMALS_MEDIA_TYPE,
    AsyncTerrainClient,
    ElevationPointQuery,
    ElevationProfileQuery,
    HonuaTerrainError,
    QuantizedMeshTileOptions,
    TerrainClient,
    TerrainTileCoord,
    decode_terrain_rgb,
    encode_terrain_rgb,
)

_TILE_JSON = {
    "tilejson": "3.0.0",
    "name": "Oahu DEM",
    "description": "10m elevation model",
    "attribution": "USGS",
    "scheme": "xyz",
    "tiles": ["https://example.test/terrain/oahu-dem/{z}/{x}/{y}.png"],
    "minzoom": 0,
    "maxzoom": 14,
    "bounds": [-158.3, 21.2, -157.6, 21.7],
    "center": [-157.95, 21.45, 0.0],
    "format": "terrain-rgb",
    "encoding": {
        "type": "mapbox-terrain-rgb",
        "formula": "elevationMeters = -10000 + ((R * 256 * 256 + G * 256 + B) * 0.1)",
        "units": "meters",
        "tileSize": 256,
    },
    "source": {
        "datasetId": "oahu-dem",
        "layerId": 7,
        "rasterIds": [101, 102],
        "rasterCount": 2,
        "sourceCrs": "EPSG:4326",
        "sourceSrid": 4326,
        "sourceExtent": {"xmin": -158.3, "ymin": 21.2, "xmax": -157.6, "ymax": 21.7, "srid": 4326},
        "pixelType": "32BF",
        "bandCount": 1,
        "verticalUnit": "meter",
        "verticalDatum": "EGM96",
    },
    "noData": {
        "sourceNoDataValue": -9999.0,
        "terrainRgbSentinelMeters": -10000.0,
        "terrainRgbSentinel": [0, 0, 0],
        "semantics": "NoData pixels are encoded with alpha=0.",
    },
    "coverage": {
        "wgs84Bounds": [-158.3, 21.2, -157.6, 21.7],
        "minZoom": 0,
        "maxZoom": 14,
        "rasterCount": 2,
        "hasCoverage": True,
    },
    "capabilities": {
        "terrainRgb": {
            "capability": "raster.terrain-rgb",
            "format": "terrain-rgb",
            "available": True,
            "status": "available",
            "href": "https://example.test/terrain/oahu-dem/tile.json",
            "reasons": [],
        },
        "quantizedMesh": {
            "capability": "serve.terrain-quantized-mesh",
            "format": "quantized-mesh-1.0",
            "available": True,
            "status": "available",
            "href": "https://example.test/terrain/oahu-dem/layer.json",
            "reasons": [],
        },
    },
    "links": [
        {
            "rel": "self",
            "href": "https://example.test/terrain/oahu-dem/tile.json",
            "type": "application/json",
            "format": "terrain-rgb",
            "title": "Terrain-RGB TileJSON metadata",
        }
    ],
    "supported": True,
    "unsupportedReasons": [],
}

_LAYER_JSON = {
    "tilejson": "2.1.0",
    "name": "Oahu DEM",
    "version": "1.1.0",
    "format": "quantized-mesh-1.0",
    "scheme": "tms",
    "projection": "EPSG:4326",
    "bounds": [-158.3, 21.2, -157.6, 21.7],
    "minzoom": 0,
    "maxzoom": 14,
    "tiles": ["https://example.test/terrain/oahu-dem/{z}/{x}/{y}.terrain"],
    "extensions": [OCT_VERTEX_NORMALS_EXTENSION],
    "available": [[{"startX": 0, "startY": 0, "endX": 1, "endY": 0}]],
    "coverage": _TILE_JSON["coverage"],
    "capabilities": _TILE_JSON["capabilities"],
    "links": _TILE_JSON["links"],
    "source": _TILE_JSON["source"],
    "supported": True,
    "unsupportedReasons": [],
}

_ELEVATION_VALUE = {
    "datasetId": "oahu-dem",
    "layerId": 7,
    "elevation": 232.4,
    "noData": False,
    "outOfBounds": False,
    "x": -157.805,
    "y": 21.261,
    "querySrid": 4326,
    "mosaicRule": "newest",
    "source": {
        "rasterIds": [101],
        "rasterCount": 1,
        "sourceSrid": 4326,
        "sourceCrs": "EPSG:4326",
        "pixelType": "32BF",
        "band": 1,
    },
}

_ELEVATION_PROFILE = {
    "datasetId": "oahu-dem",
    "layerId": 7,
    "sampleCount": 2,
    "lineLengthMeters": 1200.5,
    "lineSrid": 4326,
    "mosaicRule": "newest",
    "isAllNoData": False,
    "samples": [
        {"distanceMeters": 0.0, "elevation": 100.0, "noData": False},
        {"distanceMeters": 1200.5, "elevation": 232.4, "noData": False},
    ],
    "source": _ELEVATION_VALUE["source"],
}


def _make_terrain_router() -> tuple[list[httpx.Request], Any]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/terrain/oahu-dem/tile.json":
            return httpx.Response(200, json=_TILE_JSON)
        if path == "/terrain/oahu-dem/12/252/1789.png":
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\nterrain", headers={"content-type": "image/png"})
        if path == "/terrain/oahu-dem/layer.json":
            return httpx.Response(200, json=_LAYER_JSON)
        if path == "/terrain/oahu-dem/0/1/0.terrain":
            ctype = (
                QUANTIZED_MESH_NORMALS_MEDIA_TYPE
                if request.url.params.get("extensions") == OCT_VERTEX_NORMALS_EXTENSION
                else QUANTIZED_MESH_MEDIA_TYPE
            )
            return httpx.Response(200, content=b"MESH_BYTES", headers={"content-type": ctype})
        if path == "/elevation/oahu-dem/value":
            return httpx.Response(200, json=_ELEVATION_VALUE)
        if path == "/elevation/oahu-dem/profile":
            return httpx.Response(200, json=_ELEVATION_PROFILE)
        return httpx.Response(404, json={"detail": "not found"})

    return requests, handler


def test_sync_terrain_client_and_elevation_queries() -> None:
    requests, handler = _make_terrain_router()
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
        terrain = TerrainClient(base_client)

        rgb_meta = terrain.terrain_rgb_metadata("oahu-dem")
        assert rgb_meta.tilejson == "3.0.0"
        assert rgb_meta.source.layer_id == 7
        assert rgb_meta.source.source_extent is not None
        assert rgb_meta.capabilities.quantized_mesh.available is True
        assert rgb_meta.supported is True

        rgb_tile = terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(z=12, x=252, y=1789))
        assert rgb_tile.content.startswith(b"\x89PNG")
        assert rgb_tile.content_type == "image/png"

        qm_meta = terrain.quantized_mesh_metadata("oahu-dem")
        assert qm_meta.format == "quantized-mesh-1.0"
        assert qm_meta.crs == "EPSG:4326"
        assert qm_meta.available[0][0].end_x == 1

        qm_tile = terrain.quantized_mesh_tile("oahu-dem", TerrainTileCoord(z=0, x=1, y=0))
        assert qm_tile.content == b"MESH_BYTES"
        assert requests[-1].headers["accept"] == QUANTIZED_MESH_MEDIA_TYPE

        qm_normals = terrain.quantized_mesh_tile(
            "oahu-dem",
            TerrainTileCoord(z=0, x=1, y=0),
            QuantizedMeshTileOptions(extensions=(OCT_VERTEX_NORMALS_EXTENSION,), timeout=3.0),
        )
        assert qm_normals.content_type == QUANTIZED_MESH_NORMALS_MEDIA_TYPE
        assert requests[-1].url.params["extensions"] == OCT_VERTEX_NORMALS_EXTENSION
        assert requests[-1].headers["accept"] == QUANTIZED_MESH_NORMALS_MEDIA_TYPE

        elev = terrain.elevation_value("oahu-dem", ElevationPointQuery(x=-157.805, y=21.261, srid=4326))
        assert elev.elevation == pytest.approx(232.4)
        assert elev.no_data is False

        prof = terrain.elevation_profile(
            "oahu-dem",
            ElevationProfileQuery(line="LINESTRING(-157.81 21.26, -157.80 21.27)", sample_count=2),
        )
        assert prof.sample_count == 2
        assert prof.samples[1].elevation == pytest.approx(232.4)


def test_async_terrain_client() -> None:
    _, handler = _make_terrain_router()

    async def scenario() -> None:
        async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
            terrain = AsyncTerrainClient(base_client)
            assert (await terrain.terrain_rgb_metadata("oahu-dem")).name == "Oahu DEM"
            assert (await terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(12, 252, 1789))).status_code == 200
            assert (await terrain.quantized_mesh_metadata("oahu-dem")).crs == "EPSG:4326"
            tile = await terrain.quantized_mesh_tile(
                "oahu-dem",
                TerrainTileCoord(0, 1, 0),
                QuantizedMeshTileOptions(extensions=(OCT_VERTEX_NORMALS_EXTENSION,)),
            )
            assert tile.content == b"MESH_BYTES"
            assert (await terrain.elevation_value("oahu-dem", ElevationPointQuery(-157.805, 21.261))).elevation == pytest.approx(232.4)
            assert (
                await terrain.elevation_profile("oahu-dem", ElevationProfileQuery("LINESTRING(-157.81 21.26, -157.80 21.27)"))
            ).sample_count == 2

    asyncio.run(scenario())


def test_terrain_rgb_math_and_validation_errors() -> None:
    # Alpha 0 is NoData; alpha 255 at [0,0,0] is valid -10000.0 m
    assert decode_terrain_rgb((0, 0, 0, 0)) is None
    assert decode_terrain_rgb((0, 0, 0, 255)) == -10000.0

    r, g, b = encode_terrain_rgb(232.4)
    assert decode_terrain_rgb((r, g, b)) == pytest.approx(232.4, abs=0.1)

    r0, g0, b0 = encode_terrain_rgb(0.0)
    assert decode_terrain_rgb((r0, g0, b0)) == pytest.approx(0.0, abs=0.1)

    with pytest.raises(HonuaTerrainError):
        decode_terrain_rgb((256, 0, 0))
    with pytest.raises(HonuaTerrainError):
        encode_terrain_rgb(float("nan"))
    with pytest.raises(HonuaTerrainError):
        encode_terrain_rgb(-20000.0)

    with HonuaClient("https://example.test", transport=httpx.MockTransport(lambda _: httpx.Response(422))) as base_client:
        terrain = TerrainClient(base_client)
        with pytest.raises(HonuaTerrainError):
            terrain.terrain_rgb_metadata("   ")
        with pytest.raises(HonuaTerrainError):
            terrain.terrain_rgb_metadata(-1)
        with pytest.raises(HonuaTerrainError):
            terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(z=0, x=1, y=0))
        with pytest.raises(HonuaTerrainError):
            terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(z=-1, x=0, y=0))
        with pytest.raises(HonuaTerrainError):
            terrain.quantized_mesh_tile("oahu-dem", TerrainTileCoord(z=0, x=2, y=0))
        with pytest.raises(HonuaTerrainError):
            terrain.quantized_mesh_tile("oahu-dem", TerrainTileCoord(z=-1, x=0, y=0))
        with pytest.raises(HonuaHttpError) as exc_info:
            terrain.terrain_rgb_metadata(7)
        assert exc_info.value.status_code == 422
