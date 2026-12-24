"""Sync and async opaque scoped scene access-session lifecycle, transport, and redirect tests."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk.protocols._scene_scope import sanitize_scene_headers
from honua_sdk import AsyncHonuaClient, HonuaAuthError, HonuaClient, HonuaHttpError, HonuaTransportError
from honua_sdk.protocols import (
    SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION,
    AsyncSceneAccessSession,
    HonuaSceneEndpoint,
    HonuaSceneError,
    SceneAccessFetchOptions,
    SceneAccessSession,
    SceneAccessSessionOptions,
    SceneEndpointFetchOptions,
)

CONTRACTS_DIR = Path(__file__).resolve().parent / "fixtures" / "scenes" / "contracts"
_FIXTURE_CLOCK = datetime(2026, 8, 22, 0, 5, 0, tzinfo=UTC)
_SECRET_TOKEN = "eyJzY2VuZUlkIjoicHJvdGVjdGVkLWNhbXB1cyJ9.supersecret9876543210abcdef"
_HOST_API_KEY = "host-client-api-key-never-for-assets"


def _load_contract(name: str) -> dict[str, Any]:
    data = json.loads((CONTRACTS_DIR / name).read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


def _envelope(*, token: str = _SECRET_TOKEN, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    payload = _load_contract("scene-access-envelope.v1.json")
    payload["token"] = token
    if overrides:
        payload.update(overrides)
    return payload


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _protected_campus_handler(recorded: list[httpx.Request]) -> Any:
    protected_res = _load_contract("scene-resolve-protected.v1.json")
    envelope = _envelope()

    def handler(request: httpx.Request) -> httpx.Response:
        recorded.append(request)
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            assert request.method == "POST"
            assert request.headers.get("X-API-Key") == _HOST_API_KEY
            return httpx.Response(200, json=envelope)
        if request.url.path == "/scenes/protected-campus/tileset.json":
            return httpx.Response(
                200,
                json={"asset": {"version": "1.1"}},
                headers={
                    "Cache-Control": "private, no-store",
                    "Vary": "X-Honua-Token",
                    "X-Honua-Token": _SECRET_TOKEN,
                    "Set-Cookie": "sid=secret",
                },
            )
        if request.url.path == "/scenes/protected-campus/tiles/0.b3dm":
            return httpx.Response(200, content=b"protected-tile-bytes")
        return httpx.Response(404)

    return handler


@pytest.mark.parametrize("transport_kind", [None, "header", "query"])
def test_sync_scoped_session_header_and_query_transports(transport_kind: str | None) -> None:
    recorded: list[httpx.Request] = []
    transport = httpx.MockTransport(_protected_campus_handler(recorded))
    with HonuaClient("https://maps.example.test", api_key=_HOST_API_KEY, transport=transport) as client:
        resolution = client.scenes().resolve_scene("protected-campus")
        endpoint = resolution.select_endpoint(endpoint_format="3d-tiles")
        assert endpoint is not None
        opts = SceneAccessSessionOptions(transport_kind=transport_kind, clock=lambda: _FIXTURE_CLOCK)
        with client.scenes().acquire_access_session(resolution, opts) as session:
            assert isinstance(session, SceneAccessSession)
            assert session.contract_version == SCENE_ACCESS_ENVELOPE_CONTRACT_VERSION
            assert session.allowed_methods == ("GET", "HEAD")
            assert session.should_refresh(datetime(2026, 8, 22, 0, 8, tzinfo=UTC)) is True
            assert session.is_expired(datetime(2026, 8, 22, 0, 15, tzinfo=UTC)) is True
            root_resp = client.scenes().fetch_endpoint_asset(endpoint, SceneEndpointFetchOptions(session=session))
            nested_resp = session.fetch_nested(endpoint.url, "tiles/0.b3dm")
            head_resp = session.fetch(endpoint.url, SceneAccessFetchOptions(method="HEAD"))
            with pytest.raises(HonuaSceneError, match="not permitted"):
                session.fetch(endpoint.url, SceneAccessFetchOptions(method="POST"))

    assert nested_resp.content == b"protected-tile-bytes" and head_resp.status_code == 200
    assert root_resp.cache_control == "private, no-store"
    assert root_resp.headers is not None and root_resp.headers.get("vary") == "X-Honua-Token"
    assert {"x-honua-token", "set-cookie"}.isdisjoint({k.lower() for k in root_resp.headers})
    for req in recorded[2:]:
        assert "x-api-key" not in {k.lower() for k in req.headers}
        if transport_kind == "query":
            assert req.url.params.get("token") == _SECRET_TOKEN
            assert "x-honua-token" not in {k.lower() for k in req.headers}
        else:
            assert req.headers.get("X-Honua-Token") == _SECRET_TOKEN
            assert "token" not in req.url.params


@pytest.mark.anyio
async def test_async_scoped_session_fetch_refresh_and_request_hook() -> None:
    copc_res = _load_contract("scene-resolve-copc.v1.json")
    token_seq = iter(["token-v1-secret", "token-v2-secret"])
    clock_now = [_FIXTURE_CLOCK]
    seen_tokens: list[str | None] = []
    copc_scopes = [{"scheme": "https", "host": "maps.example.test", "port": 443, "pathPrefix": "/scenes/lidar-harbor/"}]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/lidar-harbor/resolve":
            return httpx.Response(200, json=copc_res)
        if request.url.path == "/scenes/lidar-harbor/access-envelope":
            return httpx.Response(
                200, json=_envelope(token=next(token_seq), overrides={"sceneId": "lidar-harbor", "assetScopes": copc_scopes})
            )
        seen_tokens.append(request.headers.get("X-Honua-Token"))
        return httpx.Response(200, content=b"copc-bytes")

    async with AsyncHonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        resolution = await client.scenes().resolve_scene("lidar-harbor")
        copc_ep = resolution.select_endpoint(endpoint_format="copc")
        assert copc_ep is not None
        async with await client.scenes().acquire_access_session(
            copc_ep, SceneAccessSessionOptions(clock=lambda: clock_now[0])
        ) as session:
            assert isinstance(session, AsyncSceneAccessSession)
            assert (await client.scenes().fetch_endpoint_asset(copc_ep, SceneEndpointFetchOptions(session=session))).content == b"copc-bytes"
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler), event_hooks={"request": [session.request_hook]}
            ) as standalone:
                await standalone.get("https://maps.example.test/scenes/lidar-harbor/copc")
                await standalone.get("https://evil.example.test/scenes/lidar-harbor/copc")
            await session.refresh()
            assert (await session.fetch_nested(copc_ep.url, "copc")).content == b"copc-bytes"
            clock_now[0] = datetime(2026, 8, 22, 0, 20, tzinfo=UTC)
            with pytest.raises(HonuaSceneError, match="expired"):
                await session.fetch(copc_ep.url)

    assert seen_tokens == ["token-v1-secret", "token-v1-secret", None, "token-v2-secret"]


def _sync_edge_handler(tokens: Any, seen_tokens: list[str | None]) -> Any:
    protected_res = _load_contract("scene-resolve-protected.v1.json")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        if request.url.path == "/scenes/protected-campus/access-envelope":
            return httpx.Response(200, json=_envelope(token=next(tokens)))
        seen_tokens.append(request.headers.get("X-Honua-Token"))
        routes: dict[str, httpx.Response] = {
            "/scenes/protected-campus/loop": httpx.Response(302, headers={"Location": "/scenes/protected-campus/loop"}),
            "/scenes/protected-campus/bad-redirect": httpx.Response(302),
            "/scenes/protected-campus/tileset.json": httpx.Response(200, json={"asset": {"version": "1.1"}}),
            "/scenes/protected-campus/not-json": httpx.Response(200, content=b"[1, 2, 3]"),
            "/scenes/protected-campus/bad-json": httpx.Response(200, content=b"{invalid"),
        }
        return routes.get(request.url.path, httpx.Response(200, content=b"ok"))

    return handler


def test_sync_session_refresh_hook_and_redirect_edge_cases() -> None:
    tokens = iter(["sync-token-0", "sync-token-1", "sync-token-2"])
    seen_tokens: list[str | None] = []
    handler = _sync_edge_handler(tokens, seen_tokens)
    pre_built = httpx.Client(base_url="https://maps.example.test", transport=httpx.MockTransport(handler))
    with HonuaClient("https://maps.example.test", client=pre_built) as client:
        ep = client.scenes().resolve_scene("protected-campus").select_endpoint()
        assert ep is not None
        with pytest.raises(HonuaSceneError, match="does not advertise"):
            client.scenes().acquire_access_session(ep, SceneAccessSessionOptions(transport_kind="cookie"))
        with client.scenes().acquire_access_session(ep, SceneAccessSessionOptions(clock=lambda: _FIXTURE_CLOCK)) as sess:
            assert sess.expires_at == datetime(2026, 8, 22, 0, 15, tzinfo=UTC)
            assert sess.refresh_after == datetime(2026, 8, 22, 0, 7, 30, tzinfo=UTC)
            assert len(sess.transports) == 2 and sess.selected_transport.kind == "header"
            with httpx.Client(transport=httpx.MockTransport(handler), event_hooks={"request": [sess.request_hook]}) as raw:
                raw.get("https://maps.example.test/scenes/protected-campus/tiles/a.b3dm")
                raw.get("https://foreign.example.test/scenes/protected-campus/tiles/a.b3dm")
            sess.refresh()
            assert sess.fetch_json(ep.url)["asset"]["version"] == "1.1"
            with pytest.raises(HonuaSceneError, match="maximum redirects"):
                sess.fetch("https://maps.example.test/scenes/protected-campus/loop", SceneAccessFetchOptions(max_redirects=1))
            with pytest.raises(HonuaSceneError, match="missing a Location"):
                sess.fetch("https://maps.example.test/scenes/protected-campus/bad-redirect")
            with pytest.raises(HonuaSceneError, match="object"):
                sess.fetch_json("https://maps.example.test/scenes/protected-campus/not-json")
            with pytest.raises(HonuaSceneError, match="malformed"):
                sess.fetch_json("https://maps.example.test/scenes/protected-campus/bad-json")
    pre_built.close()
    assert seen_tokens[:3] == ["sync-token-1", None, "sync-token-2"]


def _public_and_async_error_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path in {"/scenes/public/boom", "/scenes/protected-campus/boom"}:
        raise httpx.ConnectError(f"boom {_SECRET_TOKEN}", request=request)
    if request.url.host == "evil.example.test":
        assert "x-honua-token" not in {k.lower() for k in request.headers}
        return httpx.Response(200, json={"external": True})
    routes: dict[str, httpx.Response] = {
        "/api/scenes/protected-campus/resolve": httpx.Response(200, json=_load_contract("scene-resolve-protected.v1.json")),
        "/scenes/protected-campus/access-envelope": httpx.Response(200, json=_envelope()),
        "/scenes/public/redirect": httpx.Response(303, headers={"Location": "/scenes/public/final.json"}),
        "/scenes/public/final.json": httpx.Response(200, json={"asset": {"version": "1.1"}}),
        "/scenes/public/loop": httpx.Response(302, headers={"Location": "/scenes/public/loop"}),
        "/scenes/protected-campus/loop": httpx.Response(302, headers={"Location": "/scenes/protected-campus/loop"}),
        "/scenes/public/fail": httpx.Response(503, text="down"),
        "/scenes/protected-campus/hop1": httpx.Response(302, headers={"Location": "https://evil.example.test/hop2"}),
        "/scenes/protected-campus/fail": httpx.Response(403, json={"message": f"denied {_SECRET_TOKEN}"}),
    }
    return routes.get(request.url.path, httpx.Response(404))


@pytest.mark.anyio
async def test_async_public_and_protected_redirects_and_errors() -> None:
    pre_built = httpx.AsyncClient(
        base_url="https://maps.example.test",
        transport=httpx.MockTransport(_public_and_async_error_handler),
    )
    async with AsyncHonuaClient("https://maps.example.test", client=pre_built) as client:
        scenes = client.scenes()
        pub_ep = HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/redirect")
        assert (await scenes.fetch_endpoint_json(pub_ep))["asset"]["version"] == "1.1"
        with pytest.raises(HonuaSceneError, match="user-info"):
            await scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url="https://u:p@maps.example.test/a"))
        with pytest.raises(HonuaSceneError, match="maximum redirects"):
            await scenes.fetch_endpoint_asset(
                HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/loop"),
                SceneEndpointFetchOptions(fetch_options=SceneAccessFetchOptions(max_redirects=1)),
            )
        with pytest.raises(HonuaHttpError):
            await scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/fail"))
        with pytest.raises(HonuaTransportError):
            await scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/boom"))

        res = await scenes.resolve_scene("protected-campus")
        async with await scenes.acquire_access_session(res, SceneAccessSessionOptions(clock=lambda: _FIXTURE_CLOCK)) as sess:
            assert await sess.fetch_json("https://maps.example.test/scenes/protected-campus/hop1") == {"external": True}
            with pytest.raises(HonuaAuthError) as auth_err:
                await sess.fetch("https://maps.example.test/scenes/protected-campus/fail")
            assert _SECRET_TOKEN not in str(auth_err.value)
            with pytest.raises(HonuaTransportError) as tr_err:
                await sess.fetch("https://maps.example.test/scenes/protected-campus/boom")
            assert _SECRET_TOKEN not in str(tr_err.value)
            with pytest.raises(HonuaSceneError, match="maximum redirects"):
                await sess.fetch("https://maps.example.test/scenes/protected-campus/loop", SceneAccessFetchOptions(max_redirects=1))
    await pre_built.aclose()


def test_sync_public_endpoint_redirects_and_errors() -> None:
    transport = httpx.MockTransport(_public_and_async_error_handler)
    with HonuaClient("https://maps.example.test", transport=transport) as client:
        scenes = client.scenes()
        ep = HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/redirect")
        assert scenes.fetch_endpoint_json(ep)["asset"]["version"] == "1.1"
        with pytest.raises(HonuaSceneError, match="user-info"):
            scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url="https://u:p@maps.example.test/a"))
        with pytest.raises(HonuaSceneError, match="maximum redirects"):
            scenes.fetch_endpoint_asset(
                HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/loop"),
                SceneEndpointFetchOptions(fetch_options=SceneAccessFetchOptions(max_redirects=1)),
            )
        with pytest.raises(HonuaHttpError):
            scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/fail"))
        with pytest.raises(HonuaTransportError):
            scenes.fetch_endpoint_asset(HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/boom"))


@pytest.mark.parametrize(
    "overrides",
    [
        {"contractVersion": "2025-01-v0"},
        {"allowedMethods": []},
        {"transports": []},
        {"transports": [{"kind": "header", "name": "X-Honua-Token", "valueTemplate": "static"}]},
        {"assetScopes": [{"scheme": "ftp", "host": "a", "port": 21, "pathPrefix": "/"}]},
        {"expiresAt": "not-a-date"},
    ],
)
def test_access_envelope_validation_rejects_bad_version_and_malformed_shapes(overrides: dict[str, Any]) -> None:
    protected_res = _load_contract("scene-resolve-protected.v1.json")
    bad = _envelope(overrides=overrides)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/scenes/protected-campus/resolve":
            return httpx.Response(200, json=protected_res)
        return httpx.Response(200, json=bad)

    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        res = client.scenes().resolve_scene("protected-campus")
        with pytest.raises(HonuaSceneError):
            client.scenes().acquire_access_session(res)


def test_scene_fetch_options_enforces_max_response_bytes() -> None:
    from honua_sdk import HonuaError

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=b"S" * 128)

    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(handler)) as client:
        ep = HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/big.b3dm")
        opts = SceneEndpointFetchOptions(fetch_options=SceneAccessFetchOptions(max_response_bytes=32))
        with pytest.raises(HonuaError, match="exceeded 32-byte limit"):
            client.scenes().fetch_endpoint_asset(ep, opts)
        with pytest.raises(ValueError, match="positive integer"):
            SceneAccessFetchOptions(max_response_bytes=0)

    def head_handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"Content-Length": "500000000"})

    with HonuaClient("https://maps.example.test", transport=httpx.MockTransport(head_handler)) as client:
        ep = HonuaSceneEndpoint(kind="3d-tiles", url="https://maps.example.test/scenes/public/big.b3dm")
        head_opts = SceneEndpointFetchOptions(fetch_options=SceneAccessFetchOptions(method="HEAD", max_response_bytes=32))
        resp = client.scenes().fetch_endpoint_asset(ep, head_opts)
        assert resp.status_code == 200 and resp.content == b""


@pytest.mark.anyio
@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("opted_in", [True, False])
async def test_a_scene_token_goes_over_plain_http_only_when_the_caller_opts_in(
    client_type: Any, *, opted_in: bool
) -> None:
    scope = {"scheme": "http", "host": "maps.example.test", "port": 80, "pathPrefix": "/scenes/protected-campus/"}
    answers = {
        "/api/scenes/protected-campus/resolve": _load_contract("scene-resolve-protected.v1.json"),
        "/scenes/protected-campus/access-envelope": _envelope(overrides={"assetScopes": [scope]}),
    }
    tiles: list[httpx.Request] = []

    def server(request: httpx.Request) -> httpx.Response:
        if request.url.path in answers:
            return httpx.Response(200, json=answers[request.url.path])
        tiles.append(request)
        return httpx.Response(200, content=b"tile")

    scenes = client_type(
        "https://maps.example.test", transport=httpx.MockTransport(server), allow_insecure_http=opted_in
    ).scenes()

    async def finish(outcome: Any) -> Any:
        return await outcome if inspect.isawaitable(outcome) else outcome

    resolution = await finish(scenes.resolve_scene("protected-campus"))
    options = SceneAccessSessionOptions(clock=lambda: _FIXTURE_CLOCK)
    session = await finish(scenes.acquire_access_session(resolution, options))
    address = "http://maps.example.test/scenes/protected-campus/tiles/0.b3dm"

    if opted_in:
        await finish(session.fetch(address))
    else:
        with pytest.raises(ValueError, match="plain HTTP"):
            await finish(session.fetch(address))

    assert [request.headers.get("X-Honua-Token") for request in tiles] == [_SECRET_TOKEN] * opted_in


def test_a_scene_asset_gets_no_gateway_key_of_the_caller() -> None:
    headers = {"Ocp-Apim-Subscription-Key": "key", "X-Session-Id": "1", "Accept": "*/*"}

    assert sanitize_scene_headers(headers) == {"Accept": "*/*"}
