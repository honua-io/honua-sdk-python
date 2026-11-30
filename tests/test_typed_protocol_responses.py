"""Tests for typed protocol responses (TilesetDocument, FeatureServerMetadata) and open_scene()."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols import (
    AsyncOpenedScene,
    FeatureServerLayerRef,
    FeatureServerMetadata,
    FeatureServerTableRef,
    HonuaSceneError,
    OpenedScene,
    OpenSceneOptions,
    SceneAccessSessionOptions,
    TilesetDocument,
)

CONTRACTS_DIR = Path(__file__).resolve().parent / "fixtures" / "scenes" / "contracts"
_CLOCK = datetime(2026, 8, 22, 0, 5, 0, tzinfo=UTC)
_SECRET = "eyJzY2VuZUlkIjoicHJvdGVjdGVkLWNhbXB1cyJ9.supersecret9876543210abcdef"
_API_KEY = "host-api-key"

_TILESET_DOC: dict[str, Any] = {
    "asset": {"version": "1.1", "tilesetVersion": "2026.1"},
    "geometricError": 500.0,
    "root": {
        "boundingVolume": {"region": [-2.76, 0.36, -2.74, 0.38, 0.0, 250.0]},
        "geometricError": 200.0,
        "refine": "ADD",
        "content": {"uri": "tiles/root.b3dm"},
        "children": [
            {"boundingVolume": {"sphere": [0, 0, 0, 10]}, "geometricError": 50.0, "content": {"uri": "tiles/0.b3dm"}},
            {"boundingVolume": {"sphere": [1, 1, 1, 10]}, "geometricError": 50.0, "content": {"uri": "tiles/1.b3dm"}},
        ],
    },
}

_FS_META: dict[str, Any] = {
    "currentVersion": 11.1,
    "serviceDescription": "Maui <zoning> & parcels",
    "capabilities": "Query, Create, Update",
    "maxRecordCount": 2000,
    "syncEnabled": True,
    "spatialReference": {"wkid": 102100, "latestWkid": 3857},
    "layers": [
        {
            "id": 0,
            "name": "Parcels",
            "geometryType": "esriGeometryPolygon",
            "defaultVisibility": True,
            "minScale": 50000,
            "maxScale": 0,
            "parentLayerId": -1,
        }
    ],
    "tables": [{"id": 1, "name": "Owners"}],
}


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _load_contract(name: str) -> dict[str, Any]:
    return dict(json.loads((CONTRACTS_DIR / name).read_text(encoding="utf-8")))


def _public_scene_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/scenes/honolulu/resolve":
        return httpx.Response(
            200,
            json={
                "sceneId": "honolulu",
                "tilesetUrl": "https://cdn.example.test/scenes/honolulu/tileset.json",
                "servingFormat": "3d-tiles",
                "endpoints": [
                    {
                        "kind": "tileset",
                        "url": "https://cdn.example.test/scenes/honolulu/tileset.json",
                        "format": "3d-tiles",
                        "requiresAuthentication": False,
                    }
                ],
            },
        )
    if request.url.path == "/api/scenes/legacy-url/resolve":
        return httpx.Response(
            200,
            json={"sceneId": "legacy-url", "tilesetUrl": "https://cdn.example.test/scenes/legacy-url/tileset.json"},
        )
    if request.url.path == "/api/scenes/empty-scene/resolve":
        return httpx.Response(200, json={"sceneId": "empty-scene"})
    if request.url.path.endswith("/tileset.json"):
        return httpx.Response(200, json=_TILESET_DOC)
    if request.url.path.endswith("/tiles/0.b3dm"):
        return httpx.Response(200, content=b"public-tile-bytes")
    return httpx.Response(404)


def _protected_scene_handler(token_iter: Any) -> Any:
    resolve_doc = _load_contract("scene-resolve-protected.v1.json")
    envelope_template = _load_contract("scene-access-envelope.v1.json")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=resolve_doc)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            env = dict(envelope_template)
            env["token"] = next(token_iter)
            return httpx.Response(200, json=env)
        if request.url.path == "/scenes/protected-campus/tileset.json":
            return httpx.Response(200, json=_TILESET_DOC)
        if request.url.path == "/scenes/protected-campus/tiles/0.b3dm":
            return httpx.Response(200, content=b"protected-tile-bytes")
        return httpx.Response(404)

    return handler


def test_get_tileset_document_sync_and_repr_html() -> None:
    with HonuaClient("https://cdn.example.test", transport=httpx.MockTransport(_public_scene_handler)) as client:
        doc = client.scenes().get_tileset_document("honolulu")

    assert isinstance(doc, TilesetDocument)
    assert doc.asset_version == "1.1"
    assert doc.tileset_version == "2026.1"
    assert doc.geometric_error == 500.0
    assert doc.root_geometric_error == 200.0
    assert doc.root_refine == "ADD"
    assert doc.root_bounding_volume == _TILESET_DOC["root"]["boundingVolume"]
    assert doc.child_count == 2
    assert len(doc.contents) == 3
    assert doc.raw["asset"]["version"] == "1.1"
    html_out = doc._repr_html_()
    assert "TilesetDocument" in html_out and "region" in html_out and "2" in html_out


@pytest.mark.anyio
async def test_get_tileset_document_async() -> None:
    async with AsyncHonuaClient("https://cdn.example.test", transport=httpx.MockTransport(_public_scene_handler)) as client:
        doc = await client.scenes().get_tileset_document("honolulu")

    assert doc.child_count == 2 and doc.asset_version == "1.1"


def test_open_scene_public_sync_and_fallbacks() -> None:
    with HonuaClient("https://cdn.example.test", transport=httpx.MockTransport(_public_scene_handler)) as client:
        scenes = client.scenes()
        with scenes.open_scene("honolulu") as opened:
            assert isinstance(opened, OpenedScene)
            assert opened.scene_id == "honolulu"
            assert opened.is_protected is False
            assert opened.session is None
            assert opened.endpoint is not None
            tileset = opened.fetch_tileset()
            asset = opened.fetch_asset("tiles/0.b3dm")
            raw_json = opened.fetch_endpoint_json()
            assert "OpenedScene" in opened._repr_html_() and "public" in opened._repr_html_()
            with pytest.raises(HonuaSceneError, match="no scoped access session"):
                opened.refresh_session()

        with scenes.open_scene("legacy-url") as legacy:
            assert legacy.endpoint is not None and legacy.fetch_tileset().child_count == 2

        with scenes.open_scene("empty-scene") as empty:
            assert empty.endpoint is None
            assert empty.fetch_tileset().child_count == 2
            with pytest.raises(HonuaSceneError, match="without a fetchable endpoint"):
                empty.fetch_asset()

        with pytest.raises(HonuaSceneError, match="no endpoint matching"):
            scenes.open_scene("honolulu", OpenSceneOptions(endpoint_format="i3s"))

    assert tileset.child_count == 2
    assert asset.content == b"public-tile-bytes"
    assert raw_json["geometricError"] == 500.0


def test_open_scene_protected_sync_session_lifecycle() -> None:
    tokens = iter([_SECRET, f"{_SECRET}-v2"])
    transport = httpx.MockTransport(_protected_scene_handler(tokens))
    with HonuaClient("https://maps.example.test", api_key=_API_KEY, transport=transport) as client:
        opts = OpenSceneOptions(
            endpoint_format="3d-tiles",
            session_options=SceneAccessSessionOptions(clock=lambda: _CLOCK),
        )
        with client.scenes().open_scene("protected-campus", opts) as opened:
            assert opened.is_protected is True
            assert opened.session is not None
            assert "protected" in opened._repr_html_()
            tileset = opened.fetch_tileset()
            tile = opened.fetch_asset("tiles/0.b3dm")
            opened.refresh_session()
            assert opened.session._http_client.is_closed is False
        assert opened.session._http_client.is_closed is True

    assert tileset.child_count == 2
    assert tile.content == b"protected-tile-bytes"


@pytest.mark.anyio
async def test_open_scene_protected_and_public_async() -> None:
    tokens = iter([_SECRET, f"{_SECRET}-v2"])
    transport = httpx.MockTransport(_protected_scene_handler(tokens))
    async with AsyncHonuaClient("https://maps.example.test", api_key=_API_KEY, transport=transport) as client:
        opts = OpenSceneOptions(
            endpoint_format="3d-tiles",
            session_options=SceneAccessSessionOptions(clock=lambda: _CLOCK),
        )
        async with await client.scenes().open_scene("protected-campus", opts) as opened:
            assert isinstance(opened, AsyncOpenedScene)
            assert opened.is_protected is True and opened.session is not None
            tileset = await opened.fetch_tileset()
            tile = await opened.fetch_asset("tiles/0.b3dm")
            await opened.refresh_session()
            assert opened.session._http_client.is_closed is False
        assert opened.session._http_client.is_closed is True

    assert tileset.child_count == 2 and tile.content == b"protected-tile-bytes"

    async with AsyncHonuaClient("https://cdn.example.test", transport=httpx.MockTransport(_public_scene_handler)) as client:
        async with await client.scenes().open_scene("empty-scene") as empty:
            assert (await empty.fetch_tileset()).child_count == 2
            with pytest.raises(HonuaSceneError, match="no scoped access session"):
                await empty.refresh_session()


def test_feature_server_get_metadata_sync_and_async_helpers() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rest/services/maui/FeatureServer"
        return httpx.Response(200, json=_FS_META)

    with HonuaClient("https://demo.example.test", transport=httpx.MockTransport(handler)) as client:
        meta = client.feature_server("maui").get_metadata()

    assert isinstance(meta, FeatureServerMetadata)
    assert meta.current_version == 11.1
    assert meta.service_description == "Maui <zoning> & parcels"
    assert meta.capabilities == ("Query", "Create", "Update")
    assert meta.max_record_count == 2000
    assert meta.srid == 3857
    assert meta.sync_enabled is True
    assert len(meta.layers) == 1 and isinstance(meta.layers[0], FeatureServerLayerRef)
    assert meta.layer(0) == meta.layers[0] and meta.layer("parcels") == meta.layers[0]
    assert meta.layer(99) is None
    assert len(meta.tables) == 1 and isinstance(meta.tables[0], FeatureServerTableRef)
    assert meta.table(1) == meta.tables[0] and meta.table("OWNERS") == meta.tables[0]
    assert meta.table("missing") is None
    assert meta.raw["maxRecordCount"] == 2000
    assert "FeatureServerMetadata" in meta._repr_html_()

    list_caps = FeatureServerMetadata.from_dict({"capabilities": ["Query", "Editing"], "spatialReference": {"wkid": 4326}})
    assert list_caps.capabilities == ("Query", "Editing") and list_caps.srid == 4326


@pytest.mark.anyio
async def test_feature_server_get_metadata_async() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_FS_META)

    async with AsyncHonuaClient("https://demo.example.test", transport=httpx.MockTransport(handler)) as client:
        meta = await client.feature_server("maui").get_metadata()

    assert meta.srid == 3857 and meta.layer("Parcels") is not None
