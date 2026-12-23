"""An upload is not sent again once the server may have forgotten its idempotency key."""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from _lost_reply_server import LostReplyServer
from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaTransportError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)

pytestmark = pytest.mark.anyio

HOUR = 3600.0


class _Clock:
    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    clock = _Clock()
    monkeypatch.setattr(time, "time", clock)
    return clock


class _FirstReplyLost:
    """Applies every upload once and drops the reply to the first request."""

    def __init__(self, rows: dict[int, str] | None = None) -> None:
        self.layer = ReplicaServer(rows)
        self.uploads = LostReplyServer(lambda request: self.layer(request).json())

    def __call__(self, request: httpx.Request) -> httpx.Response:
        return (self.uploads if request.url.path.endswith("synchronizeReplica") else self.layer)(request)


@contextmanager
def _after_a_lost_reply(path: Path | str = ":memory:") -> Iterator[tuple[_FirstReplyLost, ReplicaSyncClient, LocalReplicaStore]]:
    server = _FirstReplyLost({5: "old"})
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore(path) as store:
            sync = ReplicaSyncClient(client, "field_ops")
            sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            store.queue_edit(REPLICA, _add("hydrant", -1))
            with pytest.raises(HonuaTransportError):
                sync.push_edits(REPLICA, store=store)
            yield server, sync, store


def _add(name: str, local_id: int | None = None) -> LocalEditDraft:
    return LocalEditDraft(0, "add", local_id, {"attributes": {"name": name}})


def _rename(object_id: int, name: str) -> LocalEditDraft:
    return LocalEditDraft(0, "update", object_id, {"attributes": {"name": name}})


def _uploaded_rename(object_id: int, name: str) -> dict[str, Any]:
    return {"attributes": {"name": name, OBJECT_ID_FIELD: object_id}}


def test_an_upload_within_the_window_is_sent_again(clock: _Clock) -> None:
    with _after_a_lost_reply() as (server, sync, store):
        clock.now += 22 * HOUR
        assert sync.push_edits(REPLICA, store=store).success
        assert store.list_pending_edits(REPLICA) == ()
    assert server.uploads.keys[0] == server.uploads.keys[1]
    assert list(server.layer.rows.values()) == ["old", "hydrant"]


@pytest.mark.parametrize("hours", [23.5, 24 * 30, -2])
def test_an_upload_past_the_window_waits_for_a_decision(clock: _Clock, hours: float) -> None:
    with _after_a_lost_reply() as (server, sync, store):
        store.queue_edit(REPLICA, _rename(-1, "renamed"))
        store.queue_edit(REPLICA, _rename(5, "new"))
        clock.now += hours * HOUR

        result = sync.push_edits(REPLICA, store=store)

        assert (result.success, result.applied_adds, result.applied_updates) == (False, 0, 1)
        undecided = store.list_pending_edits(REPLICA)
        assert [(edit.object_id, edit.outcome_unknown, bool(edit.rejection)) for edit in undecided] == [
            (-1, True, True),
            (-1, True, True),
        ]
        assert store.requeue_edits(REPLICA) == 0
        assert not sync.push_edits(REPLICA, store=store).success
        assert list(server.layer.rows.values()) == ["new", "hydrant"]

        assert store.clear_pending_edits(REPLICA, [edit.edit_id for edit in undecided]) == 2
        assert sync.push_edits(REPLICA, store=store).success
    assert len(server.uploads.keys) == 2


def _planned_and_sent(
    server: _FirstReplyLost, sync: ReplicaSyncClient, store: LocalReplicaStore
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    planned = [
        {"adds": list(entry.adds), "updates": list(entry.updates), "deleteIds": list(entry.delete_ids)}
        for entry in store.build_pending_layer_edits(REPLICA)
    ]
    already_sent = len(server.uploads.bodies)
    sync.push_edits(REPLICA, store=store)
    forms = [parse_qs(body.decode()) for body in server.uploads.bodies[already_sent:]]
    sent = [json.loads(form["edits"][0])[0]["features"] for form in forms]
    return [{name: items for name, items in entry.items() if items} for entry in planned], sent


def test_the_plan_leaves_out_the_edits_that_the_push_keeps_back(clock: _Clock) -> None:
    with _after_a_lost_reply() as (server, sync, store):
        store.queue_edit(REPLICA, _rename(-1, "renamed"))
        store.queue_edit(REPLICA, _rename(5, "new"))
        clock.now += 24 * HOUR
        planned, sent = _planned_and_sent(server, sync, store)
        assert planned == sent == [{"updates": [_uploaded_rename(5, "new")]}]

        store.queue_edit(REPLICA, _rename(-1, "renamed again"))
        store.queue_edit(REPLICA, _rename(5, "newer"))
        planned, sent = _planned_and_sent(server, sync, store)
        assert planned == sent == [{"updates": [_uploaded_rename(5, "newer")]}]


def test_the_plan_repeats_an_upload_as_it_was_sent(clock: _Clock) -> None:
    with _after_a_lost_reply() as (server, sync, store):
        store.queue_edit(REPLICA, _rename(5, "new"))
        planned, sent = _planned_and_sent(server, sync, store)
        assert planned == sent == [
            {"adds": [{"attributes": {"name": "hydrant"}}]},
            {"updates": [_uploaded_rename(5, "new")]},
        ]


def test_an_edit_named_in_a_requeue_is_sent_under_a_new_key(clock: _Clock) -> None:
    with _after_a_lost_reply() as (server, sync, store):
        clock.now += 48 * HOUR
        sync.push_edits(REPLICA, store=store)
        (edit,) = store.list_pending_edits(REPLICA)

        assert store.requeue_edits(REPLICA, [edit.edit_id]) == 1
        (requeued,) = store.list_pending_edits(REPLICA)
        assert (requeued.outcome_unknown, requeued.rejection) == (False, None)
        assert sync.push_edits(REPLICA, store=store).applied_adds == 1
        assert store.list_pending_edits(REPLICA) == ()
    assert server.uploads.keys[0] != server.uploads.keys[1]


@pytest.mark.parametrize("stored_object_id", [5, None])
def test_an_edit_queued_after_the_window_does_not_overtake_an_undecided_one(
    clock: _Clock, tmp_path: Path, stored_object_id: int | None
) -> None:
    path = tmp_path / "field.sqlite"
    server = _FirstReplyLost({5: "old", 6: "other"})
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore(path) as store:
            sync = ReplicaSyncClient(client, "field_ops")
            sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            payload = {"attributes": {OBJECT_ID_FIELD: 5, "name": "first"}}
            store.queue_edit(REPLICA, LocalEditDraft(0, "update", 5, payload))
            with sqlite3.connect(path) as database:
                database.execute("UPDATE pending_edits SET object_id = ?", (stored_object_id,))
            with pytest.raises(HonuaTransportError):
                sync.push_edits(REPLICA, store=store)
            clock.now += 24 * HOUR
            sync.push_edits(REPLICA, store=store)
            store.queue_edit(REPLICA, _rename(5, "second"))
            store.queue_edit(REPLICA, _rename(6, "independent"))

            assert not sync.push_edits(REPLICA, store=store).success

            assert server.layer.rows == {5: "first", 6: "independent"}
            first, second = store.list_pending_edits(REPLICA)
            assert (first.outcome_unknown, second.outcome_unknown) == (True, True)

            store.requeue_edits(REPLICA, [second.edit_id])
            assert not sync.push_edits(REPLICA, store=store).success
            assert server.layer.rows[5] == "first"

            store.requeue_edits(REPLICA, [first.edit_id])
            sync.push_edits(REPLICA, store=store)
            assert [edit.edit_id for edit in store.list_pending_edits(REPLICA)] == [second.edit_id]
            store.requeue_edits(REPLICA, [second.edit_id])
            assert sync.push_edits(REPLICA, store=store).success
            assert server.layer.rows[5] == "second"


def test_edits_of_a_new_feature_can_be_decided_one_by_one(clock: _Clock) -> None:
    with _after_a_lost_reply() as (server, sync, store):
        store.queue_edit(REPLICA, _rename(-1, "renamed"))
        clock.now += 24 * HOUR
        sync.push_edits(REPLICA, store=store)
        server.layer.rows.popitem()
        for edit in store.list_pending_edits(REPLICA):
            store.requeue_edits(REPLICA, [edit.edit_id])
            result = sync.push_edits(REPLICA, store=store)
        assert result.success
        assert list(server.layer.rows.values()) == ["old", "renamed"]


def test_the_first_attempt_is_remembered_across_a_restart(clock: _Clock, tmp_path: Path) -> None:
    path = tmp_path / "field.sqlite"
    with _after_a_lost_reply(path):
        clock.now += 20 * HOUR
    server = _FirstReplyLost()
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        sync = ReplicaSyncClient(client, "field_ops")
        with LocalReplicaStore(path) as store:
            with pytest.raises(HonuaTransportError):
                sync.push_edits(REPLICA, store=store)
        clock.now += 20 * HOUR
        with LocalReplicaStore(path) as store:
            assert not sync.push_edits(REPLICA, store=store).success
            assert [edit.outcome_unknown for edit in store.list_pending_edits(REPLICA)] == [True]
    assert len(server.uploads.keys) == 1


def test_a_store_file_without_the_outcome_column_opens(tmp_path: Path) -> None:
    path = tmp_path / "field.sqlite"
    with _after_a_lost_reply(path):
        pass
    with sqlite3.connect(path) as database:
        database.execute("ALTER TABLE pending_edits DROP COLUMN outcome_unknown")
    with LocalReplicaStore(path) as store:
        assert [edit.outcome_unknown for edit in store.list_pending_edits(REPLICA)] == [False]


async def test_the_async_client_waits_for_a_decision(clock: _Clock) -> None:
    server = _FirstReplyLost()
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore() as store:
            sync = AsyncReplicaSyncClient(client, "field_ops")
            await sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            store.queue_edit(REPLICA, _add("hydrant"))
            with pytest.raises(HonuaTransportError):
                await sync.push_edits(REPLICA, store=store)
            clock.now += 24 * HOUR
            assert not (await sync.push_edits(REPLICA, store=store)).success
            assert [edit.outcome_unknown for edit in store.list_pending_edits(REPLICA)] == [True]
    assert list(server.layer.rows.values()) == ["hydrant"]
