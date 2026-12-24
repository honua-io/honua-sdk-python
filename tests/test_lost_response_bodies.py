"""A read is sent again when the connection is lost while its body arrives."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaTransportError
from honua_sdk.async_geocoding import AsyncHonuaGeocodingClient
from honua_sdk.geocoding import HonuaGeocodingClient

pytestmark = pytest.mark.anyio

_BODY = b'{"services": [], "candidates": [], "data": {"version": "1", "metadataApiVersion": "1", "serverTime": null}}'


class _Body(httpx.SyncByteStream, httpx.AsyncByteStream):
    def __init__(self, chunks: list[bytes], *, breaks: bool) -> None:
        self.chunks, self.breaks, self.closed = chunks, breaks, False

    def __iter__(self) -> Iterator[bytes]:
        yield from self.chunks
        if self.breaks:
            raise httpx.ReadError("connection lost")

    async def __aiter__(self) -> AsyncIterator[bytes]:
        for chunk in self:
            yield chunk

    def close(self) -> None:
        self.closed = True

    async def aclose(self) -> None:
        self.closed = True


class _Server:
    def __init__(self, losses: int, status: int = 200, content_type: str = "application/json") -> None:
        self.losses, self.status, self.content_type = losses, status, content_type
        self.bodies: list[_Body] = []

    def __call__(self, _: httpx.Request) -> httpx.Response:
        lost = len(self.bodies) < self.losses
        self.bodies.append(_Body([_BODY[:10]] if lost else [_BODY], breaks=lost))
        status = self.status if lost else 200
        return httpx.Response(status, headers={"content-type": self.content_type}, stream=self.bodies[-1])


async def _finish(outcome: Any) -> Any:
    return await outcome if inspect.isawaitable(outcome) else outcome


@pytest.fixture(autouse=True)
def _no_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in ("_retry", "_async_retry"):
        monkeypatch.setattr(f"honua_sdk.{module}.compute_backoff", lambda *_, **__: 0.0)


@pytest.mark.parametrize(
    ("client_type", "call"),
    [
        (HonuaClient, lambda client: client.list_services()),
        (AsyncHonuaClient, lambda client: client.list_services()),
        (HonuaAdminClient, lambda client: client.get_version()),
        (AsyncHonuaAdminClient, lambda client: client.get_version()),
        (HonuaGeocodingClient, lambda client: client.forward_geocode("1 Main St")),
        (AsyncHonuaGeocodingClient, lambda client: client.forward_geocode("1 Main St")),
    ],
)
@pytest.mark.parametrize("status", [200, 503])
async def test_a_read_is_repeated_after_a_lost_body(client_type: Any, call: Any, status: int) -> None:
    server = _Server(losses=1, status=status)
    client = client_type("https://gis.example.test", transport=httpx.MockTransport(server))

    await _finish(call(client))

    assert len(server.bodies) == 2
    assert server.bodies[0].closed


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
@pytest.mark.parametrize("content_type", ["application/json", "application/octet-stream"])
async def test_a_lost_body_is_an_error_once_the_attempts_are_used(client_type: Any, content_type: str) -> None:
    server = _Server(losses=9, content_type=content_type)
    client = client_type("https://gis.example.test", max_retries=2, transport=httpx.MockTransport(server))

    with pytest.raises(HonuaTransportError, match="connection lost"):
        await _finish(client._request("GET", "/tile"))

    assert len(server.bodies) == 3


@pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])
async def test_a_write_is_not_repeated_after_a_lost_body(client_type: Any) -> None:
    server = _Server(losses=1)
    client = client_type("https://gis.example.test", transport=httpx.MockTransport(server))

    with pytest.raises(HonuaTransportError):
        await _finish(client._request("POST", "/edits", json_body={}))

    assert len(server.bodies) == 1
