"""A signature in the address of a scene asset stays with its origin and goes over plain HTTP only with an opt-in."""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaError
from honua_sdk.protocols._scene_contracts import SceneAccessSessionOptions
from honua_sdk.protocols._scene_models import HonuaSceneEndpoint

pytestmark = pytest.mark.anyio

_CLIENTS = [HonuaClient, AsyncHonuaClient]
_CONTRACTS = Path(__file__).parent / "fixtures" / "scenes" / "contracts"
_SIGNATURE = "long-signature"
_SERVER = "https://maps.example.test"


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


def _tileset(address: str) -> HonuaSceneEndpoint:
    return HonuaSceneEndpoint(kind="tileset", url=address, format="3d-tiles")


class _Server:
    """Redirects every request for ``/first`` to *location*."""

    def __init__(self, location: str, status: int = 302) -> None:
        self.location = location
        self.status = status
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.asked.append(request.url.host)
        if request.url.path == "/first":
            return httpx.Response(self.status, headers={"Location": self.location})
        return httpx.Response(200, json={})


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("name", ["sig", "Signature", "X-Amz-Signature", "X-Goog-Signature"])
async def test_a_signed_scene_address_needs_https(client_type: Any, name: str) -> None:
    endpoint = _tileset(f"http://maps.example.test/tileset.json?{name}={_SIGNATURE}")
    for opted_in in (False, True):
        server = _Server("")
        client = client_type(_SERVER, transport=httpx.MockTransport(server), allow_insecure_http=opted_in)
        if opted_in:
            await _finish(client.scenes().fetch_endpoint_json(endpoint))
        else:
            with pytest.raises(ValueError, match="allow_insecure_http"):
                await _finish(client.scenes().fetch_endpoint_asset(endpoint))
        assert len(server.asked) == int(opted_in)


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
async def test_a_signature_of_a_scene_address_goes_to_no_other_origin(client_type: Any, status: int) -> None:
    server = _Server(f"https://other.example.test/a?copy={_SIGNATURE}", status)
    scenes = client_type(_SERVER, transport=httpx.MockTransport(server)).scenes()

    with pytest.raises(HonuaError, match="repeats a credential"):
        await _finish(scenes.fetch_endpoint_asset(_tileset(f"{_SERVER}/first?sig={_SIGNATURE}")))

    assert server.asked == ["maps.example.test"]


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("location", ["https://storage.example.test/a?sig=its-own-signature", f"/a?sig={_SIGNATURE}"])
async def test_a_scene_asset_can_move_to_signed_storage_or_within_its_origin(client_type: Any, location: str) -> None:
    server = _Server(location)
    scenes = client_type(_SERVER, transport=httpx.MockTransport(server)).scenes()

    await _finish(scenes.fetch_endpoint_asset(_tileset(f"{_SERVER}/first?sig={_SIGNATURE}")))

    assert len(server.asked) == 2


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_the_token_of_a_protected_scene_goes_to_no_other_origin(client_type: Any) -> None:
    envelope = json.loads((_CONTRACTS / "scene-access-envelope.v1.json").read_text(encoding="utf-8"))
    envelope["token"] = "long-scene-token"
    resolved = json.loads((_CONTRACTS / "scene-resolve-protected.v1.json").read_text(encoding="utf-8"))
    hosts: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.path.endswith("/resolve"):
            return httpx.Response(200, json=resolved)
        if request.url.path.endswith("/access-envelope"):
            return httpx.Response(200, json=envelope)
        return httpx.Response(302, headers={"Location": "https://other.example.test/a?copy=long-scene-token"})

    scenes = client_type(_SERVER, transport=httpx.MockTransport(answer)).scenes()
    endpoint = (await _finish(scenes.resolve_scene("protected-campus"))).select_endpoint()
    options = SceneAccessSessionOptions(clock=lambda: datetime(2026, 8, 22, 0, 5, tzinfo=UTC))
    session = await _finish(scenes.acquire_access_session(endpoint, options))

    with pytest.raises(HonuaError, match="repeats a credential"):
        await _finish(session.fetch(endpoint.url))

    assert "other.example.test" not in hosts


@pytest.mark.parametrize("client_type", _CLIENTS)
async def test_a_supplied_client_follows_no_redirect_with_a_password_in_the_address(client_type: Any) -> None:
    server = _Server("https://other.example.test/a")
    kind = httpx.Client if client_type is HonuaClient else httpx.AsyncClient
    supplied = kind(transport=httpx.MockTransport(server), follow_redirects=True)

    with pytest.raises(HonuaError):
        await _finish(client_type("https://user:password@maps.example.test", client=supplied)._request("GET", "/first"))

    assert server.asked == ["maps.example.test"]
