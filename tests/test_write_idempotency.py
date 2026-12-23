"""A retried write creates its rows once, whichever transport does the retrying."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

import httpx
import pytest

from honua_admin import AsyncHonuaAdminClient, HonuaAdminClient
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk._async_retry import AsyncRetryTransport
from honua_sdk.errors import HonuaTransportError
from honua_sdk._retry import RetryTransport
from _lost_reply_server import LostReplyServer

pytestmark = pytest.mark.anyio

POST_RETRIED = frozenset({"GET", "HEAD", "PUT", "DELETE", "OPTIONS", "POST"})


class _Table:
    def __init__(self) -> None:
        self.rows: list[Any] = []

    def add_features(self, request: httpx.Request) -> Mapping[str, Any]:
        adds = json.loads(request.content)["adds"]
        first_id = len(self.rows) + 1
        self.rows.extend(adds)
        return {"addResults": [{"objectId": first_id + index, "success": True} for index in range(len(adds))]}

    def add_document(self, request: httpx.Request) -> Mapping[str, Any]:
        self.rows.append(json.loads(request.content))
        return {"success": True, "data": {"metadata": {"id": "f-1", "name": "field"}}}


def _retrying(server: LostReplyServer) -> RetryTransport:
    return RetryTransport(
        httpx.MockTransport(server), retry_methods=POST_RETRIED, max_retries=2, backoff_initial=0, jitter=False
    )


def _async_retrying(server: LostReplyServer) -> AsyncRetryTransport:
    return AsyncRetryTransport(
        httpx.MockTransport(server), retry_methods=POST_RETRIED, max_retries=2, backoff_initial=0, jitter=False
    )


async def test_a_blank_key_is_replaced_by_a_fresh_one_when_writes_are_retried() -> None:
    table = _Table()
    server = LostReplyServer(table.add_features)
    with HonuaClient("http://example.test", transport=_retrying(server)) as client:
        client.apply_edits("parcels", 0, adds=[{"attributes": {"name": "lot 42"}}], idempotency_key="  ")
    assert len(table.rows) == 1
    assert len(server.keys) == 2
    assert all(key and key.strip() for key in server.keys)


@pytest.mark.parametrize("wiring", ["transport", "client"])
async def test_apply_edits_creates_one_row_when_the_first_reply_is_lost(wiring: str) -> None:
    table, async_table = _Table(), _Table()
    server, async_server = LostReplyServer(table.add_features), LostReplyServer(async_table.add_features)
    adds = [{"attributes": {"name": "lot 42"}}]
    if wiring == "transport":
        with HonuaClient("http://example.test", transport=_retrying(server)) as client:
            result = client.apply_edits_result("parcels", 0, adds=adds)
        async with AsyncHonuaClient("http://example.test", transport=_async_retrying(async_server)) as async_client:
            async_result = await async_client.apply_edits_result("parcels", 0, adds=adds)
    else:
        with (
            httpx.Client(base_url="http://example.test", transport=_retrying(server)) as http,
            HonuaClient("http://example.test", client=http) as client,
        ):
            result = client.apply_edits_result("parcels", 0, adds=adds)
        async with (
            httpx.AsyncClient(base_url="http://example.test", transport=_async_retrying(async_server)) as async_http,
            AsyncHonuaClient("http://example.test", client=async_http) as async_client,
        ):
            async_result = await async_client.apply_edits_result("parcels", 0, adds=adds)

    assert table.rows == adds
    assert async_table.rows == adds
    assert [item.object_id for item in result.add_results] == [1]
    assert [item.object_id for item in async_result.add_results] == [1]
    for keys in (server.keys, async_server.keys):
        assert len(keys) == 2
        assert keys[0] is not None
        assert keys[0] == keys[1]


async def test_admin_write_is_made_once_when_the_first_reply_is_lost() -> None:
    table, async_table = _Table(), _Table()
    server, async_server = LostReplyServer(table.add_document), LostReplyServer(async_table.add_document)
    with HonuaAdminClient("http://example.test", transport=_retrying(server)) as admin:
        folder, _ = admin.create_folder("field", if_match='"1"')
    async with AsyncHonuaAdminClient("http://example.test", transport=_async_retrying(async_server)) as async_admin:
        async_folder, _ = await async_admin.create_folder("field", if_match='"1"')
    assert (folder.metadata.name, async_folder.metadata.name) == ("field", "field")
    assert len(table.rows) == 1
    assert len(async_table.rows) == 1


async def test_each_write_gets_its_own_key() -> None:
    table = _Table()
    server = LostReplyServer(table.add_features, lost_replies=0)
    with HonuaClient("http://example.test", transport=_retrying(server)) as client:
        for name in ("first", "second"):
            client.apply_edits("parcels", 0, adds=[{"attributes": {"name": name}}])
    assert len(table.rows) == 2
    assert len(set(server.keys)) == 2


def test_no_key_is_added_when_the_transport_will_not_repeat_the_write() -> None:
    table = _Table()
    server = LostReplyServer(table.add_features, lost_replies=0)
    never_retries = RetryTransport(httpx.MockTransport(server), retry_methods=POST_RETRIED, max_retries=0)
    for transport in (httpx.MockTransport(server), never_retries):
        with HonuaClient("http://example.test", transport=transport) as client:
            client.apply_edits("parcels", 0, adds=[{"attributes": {"name": "lot"}}])
    assert server.keys == [None, None]


def test_reads_carry_no_key() -> None:
    keys: list[str | None] = []

    def answer(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers.get("Idempotency-Key"))
        return httpx.Response(200, json={"features": []})

    transport = RetryTransport(httpx.MockTransport(answer), retry_methods=POST_RETRIED)
    with HonuaClient("http://example.test", transport=transport) as client:
        client.query_features("parcels", 0, where="name IN (" + ",".join(f"'{n:04d}'" for n in range(800)) + ")")
        client.query_features("parcels", 0)
    assert keys == [None, None]


async def test_a_write_with_the_callers_key_is_retried_until_its_reply_arrives() -> None:
    table, async_table = _Table(), _Table()
    server, async_server = LostReplyServer(table.add_features), LostReplyServer(async_table.add_features)
    adds = [{"attributes": {"name": "lot 42"}}]
    with HonuaClient("http://example.test", transport=RetryTransport(httpx.MockTransport(server), backoff_initial=0)) as client:
        assert client.layer("parcels", 0).apply_edits(adds=adds, idempotency_key="lot-42").all_succeeded
    async_transport = AsyncRetryTransport(httpx.MockTransport(async_server), backoff_initial=0)
    async with AsyncHonuaClient("http://example.test", transport=async_transport) as async_client:
        assert (await async_client.layer("parcels", 0).apply_edits(adds=adds, idempotency_key="lot-42")).all_succeeded
    assert (table.rows, async_table.rows) == (adds, adds)
    assert server.keys == async_server.keys == ["lot-42", "lot-42"]


@pytest.mark.parametrize("key", [None, "", "  "])
async def test_a_write_without_a_key_is_sent_once_and_its_outcome_stays_unknown(key: str | None) -> None:
    table, async_table = _Table(), _Table()
    server, async_server = LostReplyServer(table.add_features), LostReplyServer(async_table.add_features)
    adds = [{"attributes": {"name": "lot 42"}}]
    with HonuaClient("http://example.test", transport=RetryTransport(httpx.MockTransport(server), backoff_initial=0)) as client:
        with pytest.raises(HonuaTransportError):
            client.layer("parcels", 0).apply_edits(adds=adds, idempotency_key=key)
    async_transport = AsyncRetryTransport(httpx.MockTransport(async_server), backoff_initial=0)
    async with AsyncHonuaClient("http://example.test", transport=async_transport) as async_client:
        with pytest.raises(HonuaTransportError):
            await async_client.layer("parcels", 0).apply_edits(adds=adds, idempotency_key=key)
    assert server.keys == async_server.keys == [None]
    assert table.rows == async_table.rows == adds
