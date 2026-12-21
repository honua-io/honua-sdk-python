"""Verify sync and async write behavior against the serialized GeoServices requests."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from _cursor_transport import edit_transport
from honua_sdk import AsyncHonuaClient, HonuaClient, QueryFeature
from honua_sdk.cursors import AsyncInsertCursor, AsyncUpdateCursor, InsertCursor, Row, UpdateCursor
from honua_sdk.errors import HonuaError

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def _projected_transport(edits: list[dict[str, Any]]) -> httpx.MockTransport:
    page = {
        "spatialReference": {"wkid": 3857},
        "features": [
            {"attributes": {"objectid": 1, "name": "old"}, "geometry": {"x": 1113194.9, "y": 2273030.9}}
        ],
        "exceededTransferLimit": False,
    }
    transport = edit_transport(edits, page)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/query"):
            assert request.url.params["outSR"] == "3857"
        return transport.handle_request(request)

    return httpx.MockTransport(handler)


def _update_row(cursor: UpdateCursor | AsyncUpdateCursor, row: Row) -> None:
    assert row.feature.geometry
    for attrs in ({"objectid": 2}, {"ObjectId": 2}, {"OBJECTID": 1, "objectId": 2}, {"objectid": True}):
        with pytest.raises(ValueError, match="OBJECTID"):
            cursor.update_row(row, attributes=attrs)
    cursor.update_row(row, attributes={"OBJECTID": "1", "name": "new"})
    cursor.update_row(row, geometry={"x": 10, "y": 20, "spatialReference": {"wkid": 4326}})


async def test_update_cursors_keep_row_identity_and_only_write_explicit_geometry() -> None:
    edits: list[dict[str, Any]] = []
    with HonuaClient("http://example.test", transport=_projected_transport(edits)) as client:
        with client.layer("roads", 0).update_cursor(crs=3857) as sync_cursor:
            _update_row(sync_cursor, next(iter(sync_cursor)))
    async with AsyncHonuaClient("http://example.test", transport=_projected_transport(edits)) as client:
        async with client.layer("roads", 0).update_cursor(crs=3857) as cursor:
            _update_row(cursor, await anext(aiter(cursor)))
    expected = [
        {"attributes": {"objectid": 1, "name": "new"}},
        {"attributes": {"objectid": 1, "name": "old"}, "geometry": {"x": 10, "y": 20, "spatialReference": {"wkid": 4326}}},
    ]
    assert [body["updates"] for body in edits] == [expected, expected]


def test_update_cursor_validates_source_identity_and_preserves_zero() -> None:
    edits: list[dict[str, Any]] = []
    with HonuaClient("http://example.test", transport=edit_transport(edits, {})) as client:
        with client.layer("roads", 0).update_cursor() as cursor:
            for fields in ({"objectId": 2}, {"objectId": 1, "objectid": 1}):
                with pytest.raises(ValueError, match="OBJECTID"):
                    cursor.update_row(Row(QueryFeature(id=1, properties=fields)))
            cursor.update_row(Row(QueryFeature(id=0, properties={})), attributes={"name": "new"})
    assert edits[0]["updates"] == [{"attributes": {"OBJECTID": 0, "name": "new"}}]


@pytest.mark.parametrize(
    "reply",
    [
        {"addResults": None},
        {"addResults": [{"success": True}, {"success": True}], "success": False},
        {"addResults": [{"success": True}]},
        {"addResults": [{"success": True}, None]},
        {"addResults": [{"success": "false"}, {"success": "false"}]},
        {"deleteResults": [{"success": True}]},
        {"updateResults": [{"success": True}, {"success": True}]},
        {"addResults": [{"success": True}, {"success": True}, {"success": True}]},
        {"addResults": [{"success": True}, {"success": True}], "deleteResults": [{"success": True}]},
        {"addResults": [{"success": 1}, {"success": True}]},
        {"addResults": [{"success": True, "error": {"code": 400}}, {"success": True}]},
        {"addResults": [{"success": True}, {"success": True}], "error": "rollback"},
    ],
)
async def test_bad_receipts_never_imply_success_or_replay(reply: dict[str, Any]) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json=reply)

    with HonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        sync_cursor = client.layer("roads", 0).insert_cursor()
        with pytest.raises(HonuaError, match="Reconcile"):
            with sync_cursor:
                sync_cursor.insert_row({"name": "one"})
                sync_cursor.insert_row({"name": "two"})
        assert sync_cursor.flush() is None
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        cursor = client.layer("roads", 0).insert_cursor()
        with pytest.raises(HonuaError, match="Reconcile"):
            async with cursor:
                cursor.insert_row({"name": "one"})
                cursor.insert_row({"name": "two"})
        assert await cursor.flush() is None
    assert len(requests) == 2
    for result in (sync_cursor.results[0], cursor.results[0]):
        assert result.raw == reply
        assert not result.all_succeeded


@pytest.mark.parametrize(
    "receipt",
    [
        {"objectId": 2},
        {"objectid": 0},
        {"objectId": True},
        {"objectId": "bad"},
        {"objectId": 1, "OBJECTID": 2},
    ],
)
async def test_update_cursor_rejects_mismatched_receipt(receipt: dict[str, Any]) -> None:
    reply = {"updateResults": [{"success": True, **receipt}]}
    row = Row(QueryFeature(id=1, properties={}))
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=reply))
    with HonuaClient("http://example.test", transport=transport) as client:
        sync_cursor = client.layer("roads", 0).update_cursor()
        with pytest.raises(HonuaError, match="Reconcile"):
            with sync_cursor:
                sync_cursor.update_row(row)
        assert sync_cursor.flush() is None
    async with AsyncHonuaClient("http://example.test", transport=transport) as client:
        cursor = client.layer("roads", 0).update_cursor()
        with pytest.raises(HonuaError, match="Reconcile"):
            async with cursor:
                cursor.update_row(row)
        assert await cursor.flush() is None
    for result in (sync_cursor.results[0], cursor.results[0]):
        assert result.raw == reply
        assert not result.all_succeeded


def test_update_cursor_allows_absent_id_and_null_unrequested_results() -> None:
    reply = {
        "success": True,
        "addResults": None,
        "updateResults": [{"success": True, "objectId": "0"}, {"success": True}],
        "deleteResults": None,
    }
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json=reply))
    with HonuaClient("http://example.test", transport=transport) as client:
        with client.layer("roads", 0).update_cursor() as cursor:
            cursor.update_row(Row(QueryFeature(id=0, properties={})))
            cursor.update_row(Row(QueryFeature(id=1, properties={})))
    assert cursor.results[0].all_succeeded
    assert [item.object_id for item in cursor.results[0].update_results] == [0, None]


def _queue(cursor: InsertCursor | UpdateCursor | AsyncInsertCursor | AsyncUpdateCursor, name: str) -> None:
    if isinstance(cursor, (InsertCursor, AsyncInsertCursor)):
        cursor.insert_row({"name": name})
    else:
        cursor.update_row(Row(QueryFeature(id=1, properties={})), attributes={"name": name})


@pytest.mark.parametrize("operation", ["adds", "updates"])
async def test_context_exception_discards_unflushed_edits_on_reuse(operation: str) -> None:
    edits: list[dict[str, Any]] = []
    with HonuaClient("http://example.test", transport=edit_transport(edits, {})) as client:
        source = client.layer("roads", 0)
        sync_cursor = source.insert_cursor() if operation == "adds" else source.update_cursor()
        with pytest.raises(ValueError, match="aborted"):
            with sync_cursor:
                _queue(sync_cursor, "aborted")
                raise ValueError("aborted")
        assert sync_cursor.flush() is None
        with sync_cursor:
            _queue(sync_cursor, "new")
    async with AsyncHonuaClient("http://example.test", transport=edit_transport(edits, {})) as client:
        source = client.layer("roads", 0)
        cursor = source.insert_cursor() if operation == "adds" else source.update_cursor()
        with pytest.raises(ValueError, match="aborted"):
            async with cursor:
                _queue(cursor, "aborted")
                raise ValueError("aborted")
        assert await cursor.flush() is None
        async with cursor:
            _queue(cursor, "new")
    assert [[item["attributes"]["name"] for item in body[operation]] for body in edits] == [["new"], ["new"]]


@pytest.mark.parametrize("operation", ["adds", "updates"])
@pytest.mark.parametrize("batch_size", [1, 2])
@pytest.mark.parametrize("explicit", [True, False])
async def test_async_flush_chunks_and_records_every_result(operation: str, batch_size: int, *, explicit: bool) -> None:
    edits: list[dict[str, Any]] = []
    async with AsyncHonuaClient("http://example.test", transport=edit_transport(edits, {})) as client:
        source = client.layer("roads", 0)
        create = source.insert_cursor if operation == "adds" else source.update_cursor
        async with create(batch_size=batch_size) as cursor:
            for name in ("one", "two", "three"):
                _queue(cursor, name)
            if explicit:
                assert await cursor.flush() is cursor.results[-1]
        assert await cursor.flush() is None
    assert [len(body[operation]) for body in edits] == ([1, 1, 1] if batch_size == 1 else [2, 1])
    assert len(cursor.results) == len(edits)
    assert all(result.all_succeeded for result in cursor.results)


@pytest.mark.parametrize("operation", ["adds", "updates"])
@pytest.mark.parametrize("explicit", [True, False])
async def test_async_failure_keeps_unsent_rows_only_for_explicit_flush(operation: str, *, explicit: bool) -> None:
    submitted: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        name = json.loads(request.content)[operation][0]["attributes"]["name"]
        submitted.append(name)
        success = name != "two"
        return httpx.Response(200, json={"success": success, f"{operation[:-1]}Results": [{"success": success}]})

    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(handler)) as client:
        source = client.layer("roads", 0)
        create = source.insert_cursor if operation == "adds" else source.update_cursor
        cursor = create(batch_size=1)
        with pytest.raises(HonuaError, match="1 failed row operation"):
            for name in ("one", "two", "three"):
                _queue(cursor, name)
            if explicit:
                await cursor.flush()
            else:
                async with cursor:
                    pass
        assert submitted == ["one", "two"]
        if explicit:
            await cursor.flush()
        else:
            assert await cursor.flush() is None
            async with cursor:
                _queue(cursor, "new")
    assert submitted == ["one", "two", "three" if explicit else "new"]
    assert [result.all_succeeded for result in cursor.results] == [True, False, True]
