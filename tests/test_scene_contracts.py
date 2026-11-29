"""Golden scene discovery contract, unclassified semantics, and endpoint-authority tests."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols import (
    SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION,
    HonuaSceneAccessSessionAffordance,
    HonuaSceneCapabilities,
    HonuaSceneContentKinds,
    HonuaSceneEndpoint,
    HonuaSceneError,
    HonuaSceneServingFormats,
    SceneEndpointFetchOptions,
)
from honua_sdk.protocols.scenes import (
    parse_scene_metadata,
    parse_scene_resolution,
    parse_scene_summary,
)

CONTRACTS_DIR = Path(__file__).resolve().parent / "fixtures" / "scenes" / "contracts"
_HOST_API_KEY = "host-client-api-key-never-for-assets"


def _load_contract(name: str) -> dict[str, Any]:
    data = json.loads((CONTRACTS_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _golden_routes() -> dict[str, dict[str, Any]]:
    return {
        "/api/scenes": _load_contract("scene-list.v1.json"),
        "/api/scenes/downtown-buildings": _load_contract("scene-metadata.v1.json"),
        "/api/scenes/downtown-buildings/resolve": _load_contract("scene-resolve-public.v1.json"),
        "/api/scenes/protected-campus/resolve": _load_contract("scene-resolve-protected.v1.json"),
        "/api/scenes/lidar-harbor/resolve": _load_contract("scene-resolve-copc.v1.json"),
    }


def _golden_handler(request: httpx.Request) -> httpx.Response:
    payload = _golden_routes().get(request.url.path)
    return httpx.Response(200, json=payload) if payload is not None else httpx.Response(404)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def test_golden_contract_fixtures_match_manifest_and_contain_no_real_credentials() -> None:
    manifest = _load_contract("MANIFEST.json")
    assert manifest["serverRepository"] == "honua-io/honua-server"
    assert manifest["contractVersion"] == SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION
    assert len(manifest["files"]) == 6
    for filename, meta in manifest["files"].items():
        raw = (CONTRACTS_DIR / filename).read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(raw).hexdigest() == meta["sha256"]
        assert len(raw) == meta["bytes"]
        text = raw.decode("utf-8")
        assert "token=" not in text
        if filename == "scene-access-envelope.v1.json":
            assert json.loads(text)["token"] == "<opaque-token>"


def test_sync_list_and_metadata_consume_exact_golden_fixtures() -> None:
    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(_golden_handler)) as client:
        catalog = client.scenes().list_scenes()
        meta = client.scenes().get_scene("downtown-buildings")

    buildings, harbor = catalog
    assert buildings.id == "downtown-buildings"
    assert buildings.serving_format == HonuaSceneServingFormats.THREE_D_TILES
    assert buildings.content_kind == HonuaSceneContentKinds.BUILDINGS
    assert buildings.bounds is not None and buildings.bounds.min_longitude == pytest.approx(-157.87)
    assert buildings.auth.requires_authentication is False

    assert harbor.id == "lidar-harbor"
    assert harbor.serving_format == HonuaSceneServingFormats.COPC
    assert harbor.content_kind == HonuaSceneContentKinds.POINT_CLOUD
    assert harbor.capabilities == (HonuaSceneCapabilities.COPC,)
    assert harbor.auth.requires_authentication is True
    assert harbor.auth.schemes == ("Bearer", "ApiKey")

    assert meta.serving_format == HonuaSceneServingFormats.THREE_D_TILES
    assert meta.content_kind == HonuaSceneContentKinds.BUILDINGS
    assert meta.tileset is not None
    assert meta.tileset.endpoint_format == "3d-tiles"
    assert meta.tileset.media_type == "application/json"
    assert {link.rel for link in meta.links} == {"self", "resolve"}
    assert meta.updated_at == datetime(2026, 8, 22, tzinfo=UTC)


def test_sync_resolve_consumes_public_protected_and_copc_golden_fixtures() -> None:
    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(_golden_handler)) as client:
        public_res = client.scenes().resolve_scene("downtown-buildings")
        protected_res = client.scenes().resolve_scene("protected-campus")
        copc_res = client.scenes().resolve_scene("lidar-harbor")

    assert public_res.serving_format == HonuaSceneServingFormats.THREE_D_TILES
    assert public_res.endpoints[0].access_session is None
    assert public_res.select_endpoint(endpoint_format="3d-tiles") == public_res.endpoints[0]
    assert public_res.select_endpoint(endpoint_format="i3s") is None

    assert protected_res.serving_format == HonuaSceneServingFormats.THREE_D_TILES
    assert protected_res.content_kind == HonuaSceneContentKinds.MESH
    assert protected_res.endpoints[0].access_session == HonuaSceneAccessSessionAffordance(
        href="https://maps.example.test/scenes/protected-campus/access-envelope",
        method="POST",
    )

    assert copc_res.serving_format == HonuaSceneServingFormats.COPC
    assert copc_res.content_kind == HonuaSceneContentKinds.POINT_CLOUD
    assert copc_res.tileset_url is None
    copc_ep = copc_res.select_endpoint(kind="copc")
    assert copc_ep is not None and copc_ep.media_type == "application/vnd.laszip+copc"
    assert copc_ep.access_session == HonuaSceneAccessSessionAffordance(
        href="https://maps.example.test/scenes/lidar-harbor/access-envelope",
        method="POST",
    )


@pytest.mark.anyio
async def test_async_parsers_consume_exact_golden_discovery_fixtures() -> None:
    async with AsyncHonuaClient("https://maps.example.test", transport=httpx.MockTransport(_golden_handler)) as client:
        scenes = client.scenes()
        catalog = await scenes.list_scenes()
        meta = await scenes.get_scene("downtown-buildings")
        protected_res = await scenes.resolve_scene("protected-campus")
        copc_res = await scenes.resolve_scene("lidar-harbor")

    assert [s.serving_format for s in catalog] == ["3d-tiles", "copc"]
    assert [s.content_kind for s in catalog] == ["buildings", "point-cloud"]
    assert meta.content_kind == "buildings"
    assert protected_res.endpoints[0].access_session is not None
    assert protected_res.endpoints[0].access_session.method == "POST"
    assert copc_res.select_endpoint(endpoint_format="copc") is not None


@pytest.mark.parametrize("serving_format", ["3d-tiles", "copc", "i3s", "quantized-mesh", "terrain-rgb"])
def test_content_kind_unclassified_remains_explicit_and_independent(serving_format: str) -> None:
    assert HonuaSceneServingFormats.is_supported(serving_format) is True
    assert HonuaSceneContentKinds.is_supported("unclassified") is True
    base = {"id": "legacy-1", "name": "Legacy", "servingFormat": serving_format, "contentKind": "unclassified"}
    res_doc = {
        "sceneId": "legacy-1",
        "servingFormat": serving_format,
        "contentKind": "unclassified",
        "endpoints": [{"kind": serving_format, "endpointFormat": serving_format, "url": "https://maps.example.test/a"}],
    }
    for parsed in (parse_scene_summary(base), parse_scene_metadata(base), parse_scene_resolution(res_doc, "legacy-1")):
        assert parsed.serving_format == serving_format
        assert parsed.content_kind == HonuaSceneContentKinds.UNCLASSIFIED
        assert parsed.content_kind not in {"3d-object", HonuaSceneContentKinds.MESH}

    omitted = parse_scene_summary({"id": "legacy-2", "name": "Legacy 2", "servingFormat": serving_format})
    assert omitted.serving_format == serving_format and omitted.content_kind is None


def test_public_endpoint_and_nested_fetch_start_from_resolved_url_without_synthesis() -> None:
    seen_urls: list[str] = []
    seen_headers: list[dict[str, str]] = []
    resolve_doc = {
        "sceneId": "custom-mount",
        "servingFormat": "3d-tiles",
        "contentKind": "unclassified",
        "endpoints": [
            {
                "kind": "3d-tiles",
                "endpointFormat": "3d-tiles",
                "url": "https://cdn.example.test/custom-v2/root/tileset.json",
                "mediaType": "application/json",
                "requiresAuthentication": False,
            }
        ],
        "capabilities": ["3d-tiles"],
        "auth": {"requiresAuthentication": False, "schemes": []},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        seen_headers.append(dict(request.headers))
        if request.url.path == "/api/scenes/custom-mount/resolve":
            return httpx.Response(200, json=resolve_doc)
        if str(request.url) == "https://cdn.example.test/custom-v2/root/tileset.json":
            return httpx.Response(200, json={"asset": {"version": "1.1"}})
        if str(request.url) == "https://cdn.example.test/custom-v2/root/tiles/0.b3dm":
            return httpx.Response(200, content=b"custom-tile-bytes")
        return httpx.Response(404)

    with HonuaClient("https://maps.example.test", api_key=_HOST_API_KEY, transport=httpx.MockTransport(handler)) as cli:
        resolution = cli.scenes().resolve_scene("custom-mount")
        endpoint = resolution.select_endpoint()
        assert endpoint is not None and resolution.select_endpoint(endpoint_format="i3s") is None
        tileset = cli.scenes().fetch_endpoint_json(endpoint)
        nested = cli.scenes().fetch_endpoint_asset(endpoint, SceneEndpointFetchOptions(target_uri="tiles/0.b3dm"))

    assert tileset["asset"]["version"] == "1.1" and nested.content == b"custom-tile-bytes"
    assert seen_urls[1:] == [
        "https://cdn.example.test/custom-v2/root/tileset.json",
        "https://cdn.example.test/custom-v2/root/tiles/0.b3dm",
    ]
    assert "x-api-key" in {k.lower() for k in seen_headers[0]}
    assert all("x-api-key" not in {k.lower() for k in h} for h in seen_headers[1:])


@pytest.mark.parametrize(
    ("endpoint_doc", "match"),
    [
        (
            {
                "kind": "3d-tiles",
                "url": "https://maps.example.test/scenes/bad/tileset.json",
                "accessSession": {"href": "https://maps.example.test/scenes/bad/access-envelope"},
            },
            "explicit href and method",
        ),
        (
            {
                "kind": "3d-tiles",
                "url": "https://maps.example.test/scenes/bad/tileset.json",
                "accessSession": {
                    "href": "https://maps.example.test/scenes/bad/access-envelope",
                    "method": "POST",
                    "token": "leaked",
                },
            },
            "must not carry credentials",
        ),
        (
            {
                "kind": "3d-tiles",
                "url": "https://maps.example.test/scenes/bad/tileset.json?token=leaked",
                "accessSession": {
                    "href": "https://maps.example.test/scenes/bad/access-envelope",
                    "method": "POST",
                },
            },
            "credentials or user-info",
        ),
    ],
)
def test_resolution_rejects_malformed_or_credential_bearing_access_session(
    endpoint_doc: dict[str, Any],
    match: str,
) -> None:
    with pytest.raises(HonuaSceneError, match=match):
        parse_scene_resolution({"sceneId": "bad", "endpoints": [endpoint_doc]}, "bad")


def test_acquire_and_fetch_reject_missing_affordance_or_non_post_method() -> None:
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={}))
    with HonuaClient("https://maps.example.test", transport=transport) as client:
        scenes = client.scenes()
        pub_ep = HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/pub/tileset.json")
        with pytest.raises(HonuaSceneError, match="accessSession"):
            scenes.acquire_access_session(pub_ep)

        get_aff = HonuaSceneAccessSessionAffordance(href="https://maps.example.test/x", method="GET")
        with pytest.raises(HonuaSceneError, match="requires POST"):
            scenes.acquire_access_session(get_aff)

        prot_ep = HonuaSceneEndpoint(
            kind="3d-tiles",
            url="https://maps.example.test/scenes/prot/tileset.json",
            requires_authentication=True,
        )
        with pytest.raises(HonuaSceneError, match="scoped access session"):
            scenes.fetch_endpoint_asset(prot_ep)
