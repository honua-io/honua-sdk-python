---
type: guide
title: "Fetch terrain tiles, elevation queries, and vector tiles"
description: "Read Terrain-RGB and Quantized-Mesh 1.0 tiles, encode or decode elevation pixels, run point and profile elevation queries, and consume GeoServices VectorTileServer assets."
resource: "https://pypi.org/project/honua-sdk/"
tags: [terrain, quantized-mesh, elevation, vector-tiles, protocols]
---
# Terrain and `VectorTileServer` Clients

> **Native application path:** [gRPC for live data and edits; PMTiles, GeoParquet and COG through the CDN](native-data-paths.md). Use `TerrainClient` for elevation tiles and height queries, and `VectorTileServerClient` for indexed vector tiles, styles, sprites, glyphs, and sparse tilemaps.

Two dedicated protocol modules cover terrain and vector tile serving:

- `honua_sdk.protocols.terrain`: `TerrainClient`, `AsyncTerrainClient`, `encode_terrain_rgb`, and `decode_terrain_rgb`
- `honua_sdk.protocols.vector_tiles`: `VectorTileServerClient` and `AsyncVectorTileServerClient`

## Terrain-RGB, Quantized-Mesh, and elevation queries

`TerrainClient` supports both XYZ Terrain-RGB PNG tiles (`/terrain/{datasetId}/{z}/{x}/{y}.png`)
and EPSG:4326 TMS Quantized-Mesh 1.0 `.terrain` tiles (`/terrain/{datasetId}/{z}/{x}/{y}.terrain`),
plus point and profile elevation queries (`/elevation/{datasetId}/value` and `/profile`):

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.terrain import (
    OCT_VERTEX_NORMALS_EXTENSION,
    ElevationPointQuery,
    ElevationProfileQuery,
    QuantizedMeshTileOptions,
    TerrainClient,
    TerrainTileCoord,
    decode_terrain_rgb,
    encode_terrain_rgb,
)

with HonuaClient("https://your-honua-server.com") as client:
    terrain = TerrainClient(client)

    # 1. Terrain-RGB TileJSON 3.0 metadata and XYZ PNG tile
    rgb_meta = terrain.terrain_rgb_metadata("oahu-dem")
    rgb_tile = terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(z=10, x=62, y=448))
    print(rgb_meta.name, rgb_meta.min_zoom, rgb_meta.max_zoom, len(rgb_tile.content))

    # Pure-Python Terrain-RGB pixel codec (0.1 m vertical precision)
    pixel = encode_terrain_rgb(232.4)
    print("Decoded meters:", decode_terrain_rgb(pixel))

    # 2. Quantized-Mesh 1.0 manifest and .terrain mesh tile with octvertexnormals
    qm_meta = terrain.quantized_mesh_metadata("oahu-dem")
    qm_tile = terrain.quantized_mesh_tile(
        "oahu-dem",
        TerrainTileCoord(z=0, x=0, y=0),
        QuantizedMeshTileOptions(extensions=(OCT_VERTEX_NORMALS_EXTENSION,)),
    )
    print(qm_meta.version, qm_meta.extensions, len(qm_tile.content))

    # 3. Single-point elevation and LineString elevation profile
    point = terrain.elevation_value("oahu-dem", ElevationPointQuery(x=-157.805, y=21.261, srid=4326))
    profile = terrain.elevation_profile(
        "oahu-dem",
        ElevationProfileQuery(
            line="LINESTRING(-157.82 21.26, -157.80 21.27)",
            sample_count=16,
            srid=4326,
        ),
    )
    print(point.elevation, len(profile.samples))
```

## GeoServices `VectorTileServer`

`VectorTileServerClient` reads service metadata (`tileInfo`, extents, LODs), style JSON,
sprites, font glyph PBFs, sparse `/tilemap` availability grids, and protobuf vector tiles
(`/tile/{z}/{y}/{x}.pbf`):

```python
from honua_sdk import HonuaClient
from honua_sdk.protocols.vector_tiles import (
    VectorTileCoord,
    VectorTileMapRequest,
    VectorTileServerClient,
)

with HonuaClient("https://your-honua-server.com") as client:
    vt = VectorTileServerClient(client, "streets")

    meta = vt.metadata()
    style = vt.style()
    sprite_index = vt.sprite("sprite.json")
    glyph_range = vt.glyphs("Noto Sans", "0-255.pbf")
    print(meta.name, meta.max_lod, style.get("version"), len(sprite_index.content), len(glyph_range.content))

    # Check sparse tile availability before fetching a block of tiles
    tilemap = vt.tilemap(VectorTileMapRequest(z=10, x=200, y=400, width=2, height=2))
    if tilemap.has_tile(0, 0):
        tile = vt.tile(VectorTileCoord(z=10, x=200, y=400))
        print("Tile status:", tile.status_code, "bytes:", len(tile.content))
```

Empty tiles return `BinaryResponse` with `status_code == 204` and `content == b""`.

## Asynchronous usage

Use `AsyncTerrainClient(async_client)` and `AsyncVectorTileServerClient(async_client)` with
`AsyncHonuaClient`:

```python
import asyncio

from honua_sdk import AsyncHonuaClient
from honua_sdk.protocols.terrain import AsyncTerrainClient, TerrainTileCoord
from honua_sdk.protocols.vector_tiles import AsyncVectorTileServerClient, VectorTileCoord


async def fetch_tiles() -> None:
    async with AsyncHonuaClient("https://your-honua-server.com") as client:
        terrain = AsyncTerrainClient(client)
        vt = AsyncVectorTileServerClient(client, "streets")

        rgb = await terrain.terrain_rgb_tile("oahu-dem", TerrainTileCoord(z=10, x=62, y=448))
        mvt = await vt.tile(VectorTileCoord(z=10, x=200, y=400))
        print(len(rgb.content), len(mvt.content))


asyncio.run(fetch_tiles())
```

## Runnable example

Run the self-contained terrain and vector-tile walkthrough without a live server:

```bash
python examples/terrain_and_vector_tiles.py
```

See [`examples/terrain_and_vector_tiles.py`](https://github.com/honua-io/honua-sdk-python/blob/trunk/examples/terrain_and_vector_tiles.py).
