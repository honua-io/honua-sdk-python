"""A push is a success only when the server applied every queued edit, and it says why the others wait."""

from __future__ import annotations

import inspect
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from _replica_server import REPLICA, ReplicaServer
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaLayerEdits,
)

pytestmark = pytest.mark.anyio

with_each_client = pytest.mark.parametrize("client_type", [HonuaClient, AsyncHonuaClient])


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def _finished(call: Any) -> Any:
    return await call if inspect.isawaitable(call) else call


@asynccontextmanager
async def _offline(client_type: type[Any], server: ReplicaServer, path: Path) -> AsyncIterator[tuple[Any, LocalReplicaStore]]:
    client = client_type("http://example.test", transport=httpx.MockTransport(server))
    with LocalReplicaStore(path / "replica.db") as store:
        sync = client.replica_sync("field_ops")
        await _finished(sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store))
        yield sync, store
    await _finished(client.close())


def _add(name: str) -> LocalEditDraft:
    return LocalEditDraft(0, "add", None, {"attributes": {"name": name}})


def _rename(object_id: int, name: str) -> LocalEditDraft:
    return LocalEditDraft(0, "update", object_id, {"attributes": {"name": name}})


def _refuse_a_name(server: ReplicaServer) -> None:
    server.refused_names = {"taken"}


def _keep_row_one(server: ReplicaServer) -> None:
    server.kept_by_server = {1}


def _reply(**reply: Any) -> Callable[[ReplicaServer], None]:
    def answer(server: ReplicaServer) -> None:
        server.upload_reply = reply

    return answer


@with_each_client
@pytest.mark.parametrize(
    "case",
    [
        pytest.param(
            (_refuse_a_name, [_add("free"), _add("taken")], ["The server rejected the edit: name is taken"]),
            id="failed add",
        ),
        pytest.param(
            (
                _reply(editResults=[{"id": 0, "updateResults": [{"objectId": 1, "success": False}]}]),
                [_rename(1, "A"), _rename(2, "B")],
                ["The server rejected the edit."],
            ),
            id="failed update without a reason",
        ),
        pytest.param(
            (
                _reply(appliedUpdates=0),
                [_rename(1, "A")],
                ["The server applied 0 of 1 update edits and did not say which."],
            ),
            id="fewer edits applied than sent",
        ),
        pytest.param(
            (
                _keep_row_one,
                [_rename(1, "A"), _rename(1, "AA"), _rename(2, "B")],
                [
                    "The server kept its own version of the feature (conflict type 1).",
                    "An earlier edit to this feature was not applied.",
                ],
            ),
            id="edit withheld for a conflict and a later one of the same feature",
        ),
    ],
)
async def test_a_push_reports_each_edit_that_the_server_did_not_apply(
    client_type: type[Any],
    case: tuple[Callable[[ReplicaServer], None], Sequence[LocalEditDraft], list[str]],
    tmp_path: Path,
) -> None:
    refuse, drafts, reasons = case
    server = ReplicaServer({1: "a", 2: "b"})
    refuse(server)
    async with _offline(client_type, server, tmp_path) as (sync, store):
        for draft in drafts:
            store.queue_edit(REPLICA, draft)
        first = await _finished(sync.push_edits(REPLICA, store=store))
        uploads = len(server.uploads)
        second = await _finished(sync.push_edits(REPLICA, store=store))
        waiting = store.list_pending_edits(REPLICA)
    assert len(server.uploads) == uploads, "a rejected edit is not sent again by itself"
    for result in (first, second):
        assert not result.success
        assert result.rejected_edits == waiting
        assert [edit.rejection for edit in result.rejected_edits] == reasons


@with_each_client
async def test_a_push_reports_an_edit_that_it_could_not_send(client_type: type[Any], tmp_path: Path) -> None:
    server = ReplicaServer({1: "a"})
    async with _offline(client_type, server, tmp_path) as (sync, store):
        store._conn.execute(
            "INSERT INTO pending_edits (replica_id, layer_id, operation, object_id, created_at) VALUES (?, 0, 'delete', NULL, 1)",
            (REPLICA,),
        )
        store._conn.commit()
        result = await _finished(sync.push_edits(REPLICA, store=store))
    assert server.uploads == []
    assert (result.success, [edit.rejection for edit in result.rejected_edits]) == (
        False,
        ["The edit does not name a feature."],
    )


@with_each_client
async def test_a_push_succeeds_once_the_rejected_edits_are_dealt_with(client_type: type[Any], tmp_path: Path) -> None:
    server = ReplicaServer({1: "a", 2: "b"})
    _keep_row_one(server)
    async with _offline(client_type, server, tmp_path) as (sync, store):
        store.queue_edit(REPLICA, _rename(1, "A"))
        await _finished(sync.push_edits(REPLICA, store=store))
        store.clear_pending_edits(REPLICA, [edit.edit_id for edit in store.list_pending_edits(REPLICA)])
        store.queue_edit(REPLICA, _rename(2, "B"))
        result = await _finished(sync.push_edits(REPLICA, store=store))
    assert (result.success, result.rejected_edits, server.rows) == (True, (), {1: "a", 2: "B"})


@with_each_client
@pytest.mark.parametrize(
    "case",
    [
        (_reply(), True),
        (_reply(appliedAdds=None, appliedUpdates=None, appliedDeletes=None), True),
        (_refuse_a_name, False),
        (_keep_row_one, False),
        (_reply(appliedDeletes=0), False),
        (_reply(editResults=[{"id": 0, "deleteResults": [{"objectId": 2, "success": False}]}]), False),
    ],
)
async def test_explicit_edits_succeed_only_when_all_are_applied(
    client_type: type[Any], case: tuple[Callable[[ReplicaServer], None], bool], tmp_path: Path
) -> None:
    refuse, succeeds = case
    server = ReplicaServer({1: "a", 2: "b"})
    refuse(server)
    edits = [
        ReplicaLayerEdits(
            layer_id=0,
            adds=[{"attributes": {"name": "taken"}}],
            updates=[{"attributes": {"station_id": 1, "name": "A"}}],
            delete_ids=[2],
        )
    ]
    async with _offline(client_type, server, tmp_path) as (sync, _):
        result = await _finished(sync.push_edits(REPLICA, edits))
    assert result.success is succeeds


@with_each_client
@pytest.mark.parametrize("queued", [[_rename(1, "A")], []], ids=["queued edit", "empty queue"])
async def test_an_unknown_conflict_handling_is_refused_before_anything_is_sent(
    client_type: type[Any], queued: list[LocalEditDraft], tmp_path: Path
) -> None:
    server = ReplicaServer({1: "a"})
    async with _offline(client_type, server, tmp_path) as (sync, store):
        for draft in queued:
            store.queue_edit(REPLICA, draft)
        for edits in (None, [ReplicaLayerEdits(layer_id=0, delete_ids=[1])]):
            with pytest.raises(HonuaReplicaSyncError, match="Unsupported conflict_handling: 'newest'"):
                await _finished(sync.push_edits(REPLICA, edits, store, conflict_handling="newest"))
        for edits in (None, [ReplicaLayerEdits(layer_id=0, delete_ids=[1])]):
            with pytest.raises(HonuaReplicaSyncError, match="Unsupported conflict_handling: None"):
                await _finished(sync.push_edits(REPLICA, edits, store, conflict_handling=None))
    assert server.uploads == []


@with_each_client
async def test_an_unknown_conflict_handling_is_refused_while_an_upload_is_repeated(
    client_type: type[Any], tmp_path: Path
) -> None:
    server = ReplicaServer({1: "a"})
    async with _offline(client_type, server, tmp_path) as (sync, store):
        store.queue_edit(REPLICA, _rename(1, "A"))
        store.next_upload(REPLICA)
        with pytest.raises(HonuaReplicaSyncError, match="Unsupported conflict_handling"):
            await _finished(sync.push_edits(REPLICA, store=store, conflict_handling="newest"))
        with pytest.raises(HonuaReplicaSyncError, match="Unsupported conflict_handling"):
            store.next_upload(REPLICA, conflict_handling="newest")  # type: ignore[arg-type]
    assert server.uploads == []
