"""Tests for VectorTileServerClient and AsyncVectorTileServerClient."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError
from honua_sdk.models import ServiceAddress
from honua_sdk.protocols.vector_tiles import (
    MVT_CONTENT_TYPE,
    AsyncVectorTileServerClient,
    HonuaVectorTileError,
    VectorTileCoord,
    VectorTileMapRequest,
    VectorTileServerClient,
)

_METADATA = {
    "name": "streets",
    "capabilities": "TilesOnly",
    "type": "indexedVector",
    "tiles": ["tile/{z}/{y}/{x}.pbf"],
    "exportTilesAllowed": False,
    "minLOD": 0,
    "maxLOD": 16,
    "defaultStyles": "resources/styles",
    "tileMap": "tilemap",
    "tileInfo": {
        "rows": 512,
        "cols": 512,
        "dpi": 96,
        "format": "pbf",
        "origin": {"x": -20037508.342787, "y": 20037508.342787},
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
        "lods": [{"level": 0, "resolution": 78271.516964, "scale": 295828763.795777}],
    },
    "fullExtent": {
        "xmin": -17600000.0,
        "ymin": 2400000.0,
        "xmax": -17500000.0,
        "ymax": 2500000.0,
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
    },
    "initialExtent": {
        "xmin": -17600000.0,
        "ymin": 2400000.0,
        "xmax": -17500000.0,
        "ymax": 2500000.0,
        "spatialReference": {"wkid": 102100, "latestWkid": 3857},
    },
}

_STYLE_JSON = {
    "version": 8,
    "sources": {"esri": {"type": "vector", "url": "../../"}},
    "layers": [{"id": "roads", "type": "line", "source": "esri", "source-layer": "roads"}],
}


def _make_vt_router() -> tuple[list[httpx.Request], Any]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        base = "/rest/services/streets/VectorTileServer"

        if path == base:
            return httpx.Response(200, json=_METADATA)
        if path in {f"{base}/resources/styles", f"{base}/resources/styles/root.json"}:
            return httpx.Response(200, json=_STYLE_JSON)
        if path == f"{base}/resources/sprites/sprite.json":
            return httpx.Response(200, content=b"{}", headers={"content-type": "application/json"})
        if path == f"{base}/resources/fonts/Noto Sans/0-255.pbf":
            return httpx.Response(200, content=b"GLYPH_PBF", headers={"content-type": "application/x-protobuf"})
        if path == f"{base}/tilemap":
            return httpx.Response(
                200,
                json={"adjusted": False, "location": {"left": 0, "top": 0, "width": 1, "height": 1}, "data": [1]},
            )
        if path == f"{base}/tilemap/10/400/200/2/2":
            return httpx.Response(
                200,
                json={
                    "adjusted": False,
                    "location": {"left": 200, "top": 400, "width": 2, "height": 2},
                    "data": [1, 0, 1, 1],
                },
            )
        if path == f"{base}/tile/10/400/200.pbf":
            return httpx.Response(200, content=b"MVT_PAYLOAD", headers={"content-type": MVT_CONTENT_TYPE})
        if path == f"{base}/tile/10/401/201.pbf":
            return httpx.Response(204, content=b"")
        return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})

    return requests, handler


def test_sync_vector_tile_server_client() -> None:
    requests, handler = _make_vt_router()
    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
        vt = VectorTileServerClient(base_client, "streets")

        meta = vt.metadata()
        assert meta.name == "streets"
        assert meta.max_lod == 16
        assert meta.tile_info is not None
        assert meta.tile_info.lods[0].level == 0
        assert meta.full_extent is not None
        assert meta.full_extent.spatial_reference.latest_wkid == 3857

        style = vt.style()
        assert style["version"] == 8
        assert vt.style_resource("root.json")["version"] == 8

        sprite = vt.sprite("sprite.json")
        assert sprite.content == b"{}"

        glyphs = vt.glyphs("Noto Sans", "0-255.pbf")
        assert glyphs.content == b"GLYPH_PBF"

        root_tm = vt.tilemap()
        assert root_tm.has_tile(0, 0) is True
        assert root_tm.has_tile(-1, 0) is False
        assert root_tm.has_tile(5, 0) is False

        block_tm = vt.tilemap(VectorTileMapRequest(z=10, x=200, y=400, width=2, height=2))
        assert block_tm.location.left == 200
        assert block_tm.has_tile(0, 0) is True
        assert block_tm.has_tile(1, 0) is False
        assert block_tm.has_tile(1, 1) is True

        tile = vt.tile(VectorTileCoord(z=10, x=200, y=400))
        assert tile.content == b"MVT_PAYLOAD"
        assert tile.content_type == MVT_CONTENT_TYPE
        assert requests[-1].url.path.endswith("/tile/10/400/200.pbf")

        empty_tile = vt.tile(VectorTileCoord(z=10, x=201, y=401))
        assert empty_tile.status_code == 204
        assert empty_tile.content == b""


def test_async_vector_tile_server_client() -> None:
    _, handler = _make_vt_router()

    async def scenario() -> None:
        async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
            vt = AsyncVectorTileServerClient(base_client, "streets")
            assert (await vt.metadata()).name == "streets"
            assert (await vt.style())["version"] == 8
            assert (await vt.style_resource())["version"] == 8
            assert (await vt.sprite()).content == b"{}"
            assert (await vt.glyphs("Noto Sans", "0-255")).content == b"GLYPH_PBF"
            assert (await vt.tilemap()).has_tile(0, 0) is True
            assert (await vt.tile(VectorTileCoord(10, 200, 400))).content == b"MVT_PAYLOAD"

    asyncio.run(scenario())


def test_vector_tile_validation_and_errors() -> None:
    with HonuaClient("https://example.test", transport=httpx.MockTransport(lambda _: httpx.Response(404))) as base_client:
        with pytest.raises(HonuaVectorTileError):
            VectorTileServerClient(base_client, " ")

        vt = VectorTileServerClient(
            base_client,
            ServiceAddress("https://example.test/rest/services/streets/VectorTileServer"),
        )
        with pytest.raises(HonuaVectorTileError):
            vt.tile(VectorTileCoord(z=-1, x=0, y=0))
        with pytest.raises(HonuaVectorTileError):
            vt.tile(VectorTileCoord(z=0, x=1, y=0))
        with pytest.raises(HonuaVectorTileError):
            vt.tilemap(VectorTileMapRequest(z=1, x=0, y=0, width=0, height=1))
        with pytest.raises(HonuaVectorTileError):
            vt.tilemap(VectorTileMapRequest(z=1, x=0, y=0, width=1, height=33))
        with pytest.raises(HonuaVectorTileError):
            vt.style_resource(" ")
        with pytest.raises(HonuaVectorTileError):
            vt.style_resource("../secret.json")
        with pytest.raises(HonuaVectorTileError):
            vt.sprite("../sprite.json")
        with pytest.raises(HonuaVectorTileError):
            vt.glyphs(" ", "0-255")
        with pytest.raises(HonuaVectorTileError):
            vt.glyphs("Noto Sans", " ")
        with pytest.raises(HonuaHttpError) as exc_info:
            vt.metadata()
        assert exc_info.value.status_code == 404
