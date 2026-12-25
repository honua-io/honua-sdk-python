"""A client that used gRPC is collected with its channels when the caller drops it without closing it."""

from __future__ import annotations

import asyncio
import gc
import weakref
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient

pytest.importorskip("grpc")

_URL = "https://data.example.test"
_CLIENTS = [HonuaClient, AsyncHonuaClient]


def _supplied(client_type: Any) -> Any:
    return (httpx.Client if client_type is HonuaClient else httpx.AsyncClient)(base_url=_URL)


def _open_channel(client: Any, transport: str) -> Any:
    async def opened() -> Any:
        return client.grpc(transport=transport)._channel

    return asyncio.run(opened())


@pytest.mark.parametrize("client_type", _CLIENTS)
@pytest.mark.parametrize("transport", ["grpc", "grpc-web"])
def test_a_dropped_client_is_collected(client_type: Any, transport: str) -> None:
    client = client_type(_URL, api_key="key")
    _open_channel(client, transport)
    left = [weakref.ref(client), weakref.ref(client._client)]

    del client
    gc.collect()

    assert [reference() for reference in left] == [None, None]


@pytest.mark.parametrize("client_type", _CLIENTS)
def test_a_dropped_client_leaves_its_channel_to_the_next_client_of_the_supplied_one(client_type: Any) -> None:
    supplied = _supplied(client_type)
    first = client_type(_URL, client=supplied)
    channel = _open_channel(first, "grpc-web")
    dropped = weakref.ref(first)

    del first
    gc.collect()
    second = client_type(_URL, client=supplied)

    assert dropped() is None
    assert _open_channel(second, "grpc-web") is channel
    if client_type is HonuaClient:
        second.close()
        third = client_type(_URL, client=supplied)
        assert _open_channel(third, "grpc-web") is not channel
