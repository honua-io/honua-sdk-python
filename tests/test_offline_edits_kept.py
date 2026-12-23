"""Offline edits are applied in order or kept with a reason, and a partial pull is resumed."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest

from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer, download_window
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaState,
    LocalReplicaStore,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)

pytestmark = pytest.mark.anyio


@contextmanager
def _offline(server: ReplicaServer, sync_model: str = "perReplica") -> Iterator[tuple[ReplicaSyncClient, LocalReplicaStore]]:
    transport = httpx.MockTransport(server)
    with HonuaClient("http://example.test", transport=transport) as client, LocalReplicaStore() as store:
        sync = ReplicaSyncClient(client, "field_ops")
        sync.create_replica(CreateReplicaOptions("tablet", layers=[0], sync_model=sync_model), store=store)  # type: ignore[arg-type]
        yield sync, store


def _add(name: str, local_id: int | None = None) -> LocalEditDraft:
    return LocalEditDraft(0, "add", local_id, {"attributes": {"name": name}})


def _rename(object_id: int, name: str) -> LocalEditDraft:
    return LocalEditDraft(0, "update", object_id, {"attributes": {"name": name}})


def _delete(object_id: int) -> LocalEditDraft:
    return LocalEditDraft(0, "delete", object_id)


def _names(store: LocalReplicaStore) -> dict[int, Any]:
    return {row.object_id: row.attributes["name"] for row in store.list_features(REPLICA, 0)}


def test_an_edit_the_server_did_not_apply_stays_readable() -> None:
    server = ReplicaServer({1: "Hydrant A", 2: "Hydrant B"})
    server.kept_by_server = {1}
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _rename(1, "Repainted"))
        store.queue_edit(REPLICA, _rename(2, "Moved"))
        sync.push_edits(REPLICA, store=store)
        (kept,) = store.list_pending_edits(REPLICA)
        assert (kept.object_id, kept.payload) == (1, {"attributes": {"name": "Repainted"}})
        assert kept.rejection is not None
        assert len(store.list_conflicts(REPLICA, status="open")) == 1

        sync.push_edits(REPLICA, store=store)
        assert len(server.uploads) == 1

        server.kept_by_server = set()
        assert store.requeue_edits(REPLICA, [kept.edit_id]) == 1
        sync.push_edits(REPLICA, store=store)
        assert store.list_pending_edits(REPLICA) == ()
    assert server.rows == {1: "Repainted", 2: "Moved"}


def test_a_failed_add_result_keeps_only_that_edit() -> None:
    server = ReplicaServer()
    server.refused_names = {"taken"}
    with _offline(server) as (sync, store):
        for name in ("first", "taken", "third"):
            store.queue_edit(REPLICA, _add(name))
        result = sync.push_edits(REPLICA, store=store)
        (kept,) = store.list_pending_edits(REPLICA)
    assert result.applied_adds == 2
    assert kept.payload == {"attributes": {"name": "taken"}}
    assert "name is taken" in str(kept.rejection)


@pytest.mark.parametrize(
    "reply",
    [
        {"appliedUpdates": 1},
        {"conflicts": [{"layerId": 0, "objectId": 77, "conflictType": 1, "applied": False, "editIndex": 9}]},
        {"editResults": [{"updateResults": [{"objectId": 77, "success": False}]}]},
    ],
)
def test_a_shortfall_that_names_no_edit_keeps_every_candidate(reply: dict[str, Any]) -> None:
    server = ReplicaServer({1: "a", 2: "b"})
    server.upload_reply = reply
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _rename(1, "A"))
        store.queue_edit(REPLICA, _rename(2, "B"))
        sync.push_edits(REPLICA, store=store)
        assert [edit.object_id for edit in store.list_pending_edits(REPLICA) if edit.rejection] == [1, 2]


@pytest.mark.parametrize("local_id", [None, -1])
def test_edits_of_one_feature_are_applied_in_the_order_they_were_made(local_id: int | None) -> None:
    server = ReplicaServer({5: "old"})
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _delete(5))
        store.queue_edit(REPLICA, _add("draft", local_id))
        if local_id is not None:
            store.queue_edit(REPLICA, _rename(local_id, "second name"))
            store.queue_edit(REPLICA, _rename(local_id, "final name"))
            store.queue_edit(REPLICA, _add("short-lived", -2))
            store.queue_edit(REPLICA, _delete(-2))
        sync.push_edits(REPLICA, store=store)
        assert store.list_pending_edits(REPLICA) == ()
    assert list(server.rows.values()) == ["draft" if local_id is None else "final name"]
    assert OBJECT_ID_FIELD not in server.uploads[0]["features"]["adds"][0]["attributes"]


def test_results_in_another_order_name_their_edit() -> None:
    server = ReplicaServer({1: "a", 2: "b"})
    results = [{"objectId": 2, "success": True}, {"objectId": 1, "success": False}]
    server.upload_reply = {"appliedUpdates": 1, "editResults": [{"id": 0, "updateResults": results}]}
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _rename(1, "A"))
        store.queue_edit(REPLICA, _rename(2, "B"))
        sync.push_edits(REPLICA, store=store)
        assert [edit.object_id for edit in store.list_pending_edits(REPLICA)] == [1]


@pytest.mark.parametrize(
    "refusal",
    [
        {"editResults": [{"id": 0, "addResults": [{"objectId": 101, "success": True}, {"objectId": -1, "success": False}]}]},
        {"conflicts": [{"layerId": 0, "objectId": -1, "conflictType": 1, "applied": False, "editIndex": 1}]},
    ],
)
def test_a_placeholder_id_in_a_reply_is_not_a_local_id(refusal: dict[str, Any]) -> None:
    server = ReplicaServer()
    server.upload_reply = {"appliedAdds": 1, **refusal}
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _add("first", -1))
        store.queue_edit(REPLICA, _add("taken", -2))
        sync.push_edits(REPLICA, store=store)
        assert [edit.object_id for edit in store.list_pending_edits(REPLICA)] == [-2]


def test_edits_of_an_add_that_was_not_applied_still_belong_to_it() -> None:
    server = ReplicaServer()
    server.upload_reply = {"appliedAdds": 0}
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _add("new", -1))
        store.queue_edit(REPLICA, _rename(-1, "renamed"))
        sync.push_edits(REPLICA, store=store)
        kept = store.list_pending_edits(REPLICA)
    assert [(edit.object_id, edit.rejection is not None) for edit in kept] == [(-1, True), (-1, True)]


def test_a_delete_waits_for_an_update_that_was_queued_without_its_object_id(tmp_path: Path) -> None:
    server = ReplicaServer({1: "a"})
    server.kept_by_server = {1}
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        sync = ReplicaSyncClient(client, "field_ops")
        with LocalReplicaStore(tmp_path / "field.db") as store:
            sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            store.queue_edit(REPLICA, LocalEditDraft(0, "update", None, {"attributes": {OBJECT_ID_FIELD: 1, "name": "b"}}))
            store.queue_edit(REPLICA, _delete(1))
        with sqlite3.connect(tmp_path / "field.db") as database:
            database.execute("UPDATE pending_edits SET object_id = NULL WHERE operation = 'update'")
        with LocalReplicaStore(tmp_path / "field.db") as store:
            sync.push_edits(REPLICA, store=store)
            assert [edit.rejection is not None for edit in store.list_pending_edits(REPLICA)] == [True, True]
    assert server.rows == {1: "a"}


def test_later_edits_wait_when_an_earlier_one_is_rejected() -> None:
    server = ReplicaServer({1: "server name"})
    server.kept_by_server = {1}
    server.refused_names = {"taken"}
    with _offline(server) as (sync, store):
        store.queue_edit(REPLICA, _rename(1, "mine"))
        store.queue_edit(REPLICA, _delete(1))
        store.queue_edit(REPLICA, _add("taken", -1))
        store.queue_edit(REPLICA, _rename(-1, "renamed"))
        sync.push_edits(REPLICA, store=store)
        assert [(edit.operation, bool(edit.rejection)) for edit in store.list_pending_edits(REPLICA)] == [
            ("update", True),
            ("delete", True),
            ("add", True),
            ("update", True),
        ]
        _, _, add, update = store.list_pending_edits(REPLICA)
        store.clear_pending_edits(REPLICA, [add.edit_id])
        store.requeue_edits(REPLICA, [update.edit_id])
        sync.push_edits(REPLICA, store=store)
        assert "not known" in str(store.list_pending_edits(REPLICA)[-1].rejection)
    assert [set(entry["features"]) for entry in server.uploads] == [{"updates"}, {"adds"}]


@pytest.mark.parametrize(
    "edit",
    [
        LocalEditDraft(0, "update", None, {"attributes": {"name": "x"}}),
        LocalEditDraft(0, "delete"),
        LocalEditDraft(0, "add"),
        LocalEditDraft(0, "add", None, {}),
        LocalEditDraft(0, "add", None, {"attributes": {}}),
        LocalEditDraft(0, "update", 1),
        LocalEditDraft(0, "update", 1, {"attributes": {OBJECT_ID_FIELD: 1}}),
        LocalEditDraft(0, "update", 1, {"attributes": {OBJECT_ID_FIELD: 2, "name": "x"}}),
        LocalEditDraft(0, "update", 1, {"attribute": {"name": "x"}}),
        LocalEditDraft(0, "update", 1, {"attributes": ["name"]}),  # type: ignore[dict-item]
        LocalEditDraft(0, "update", 1, {"attributes": {"photo": b"raw"}}),
        LocalEditDraft(0, "update", 1, {"attributes": {"depth": float("nan")}}),
        LocalEditDraft(0, "update", "1", {"attributes": {"name": "x"}}),  # type: ignore[arg-type]
        LocalEditDraft(0, "add", 7, {"attributes": {"name": "x"}}),
        LocalEditDraft(0, "delete", -7),
    ],
)
def test_an_edit_that_could_never_be_applied_is_refused_when_queued(edit: LocalEditDraft) -> None:
    with _offline(ReplicaServer({1: "a"})) as (_, store):
        with pytest.raises(HonuaReplicaSyncError):
            store.queue_edit(REPLICA, edit)
        assert store.list_pending_edits(REPLICA) == ()


def test_a_local_id_names_one_queued_add() -> None:
    with _offline(ReplicaServer()) as (_, store):
        store.queue_edit(REPLICA, _add("one", -1))
        with pytest.raises(HonuaReplicaSyncError, match="already"):
            store.queue_edit(REPLICA, _add("two", -1))


def test_the_object_id_field_comes_from_the_layer_metadata() -> None:
    server = ReplicaServer({1: "Hydrant A"})
    with _offline(server) as (sync, store):
        assert _names(store) == {1: "Hydrant A"}
        store.queue_edit(REPLICA, LocalEditDraft(0, "update", None, {"attributes": {OBJECT_ID_FIELD: 1, "name": "B"}}))
        store.queue_edit(REPLICA, LocalEditDraft(0, "add", None, {"attributes": {OBJECT_ID_FIELD: 55, "name": "C"}}))
        sync.push_edits(REPLICA, store=store)
    assert server.rows == {1: "B", 101: "C"}
    assert OBJECT_ID_FIELD not in server.uploads[0]["features"]["adds"][0]["attributes"]


@pytest.mark.parametrize("metadata", [{"id": 0}, {"id": 0, "objectIdField": ""}])
def test_create_replica_stops_before_the_server_registers_it_when_the_field_is_unknown(metadata: dict[str, Any]) -> None:
    paths: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        paths.append(request.url.path)
        return httpx.Response(200, json=metadata)

    with HonuaClient("http://example.test", transport=httpx.MockTransport(answer)) as client, LocalReplicaStore() as store:
        with pytest.raises(HonuaReplicaSyncError, match="objectIdField"):
            ReplicaSyncClient(client, "field_ops").create_replica(CreateReplicaOptions("t", layers="0"), store=store)
    assert not any(path.endswith("createReplica") for path in paths)


def _pull_all(server: ReplicaServer) -> LocalReplicaState:
    with _offline(server) as (sync, store):
        result = sync.pull_changes(REPLICA, store=store)
        assert result.success
        assert not result.exceeded_transfer_limit
        assert _names(store) == {1: "third", 2: "second"}
        assert len(result.edits) == len(server.downloads)
        state = store.get_replica(REPLICA)
        assert state is not None
        return state


def test_a_pull_downloads_every_window_before_it_moves_the_position() -> None:
    server = ReplicaServer({1: "first"})
    server.windows = [
        download_window(12, {2: "second"}, exceededTransferLimit=True),
        download_window(14, {1: "third"}),
    ]
    assert _pull_all(server).server_gen == 14
    assert [form["replicaServerGen"] for form in server.downloads] == ["10", "12"]


@pytest.mark.parametrize(
    ("last_reply", "error"),
    [
        (httpx.Response(500, json={"error": {"code": 500, "message": "down"}}), HonuaError),
        (download_window(12, {1: "third"}, exceededTransferLimit=True), HonuaReplicaSyncError),
        (download_window(14, {1: "third"}, success=False), None),
    ],
)
def test_a_pull_that_stops_part_way_keeps_the_position(last_reply: Any, error: type[Exception] | None) -> None:
    server = ReplicaServer({1: "first"})
    server.windows = [download_window(12, {2: "second"}, exceededTransferLimit=True), last_reply]
    with _offline(server) as (sync, store):
        before = store.get_replica(REPLICA)
        assert before is not None
        if error is None:
            assert not sync.pull_changes(REPLICA, store=store).success
        else:
            with pytest.raises(error):
                sync.pull_changes(REPLICA, store=store)
        after = store.get_replica(REPLICA)
        assert after is not None
        assert (after.server_gen, after.layer_server_gens) == (before.server_gen, before.layer_server_gens)

        server.windows = [download_window(14, {1: "third", 2: "second"})]
        sync.pull_changes(REPLICA, store=store)
        assert server.downloads[-1]["replicaServerGen"] == "10"
        assert _names(store) == {1: "third", 2: "second"}


def test_a_per_layer_replica_pulls_from_the_oldest_layer() -> None:
    def layers(first: int, second: int) -> list[dict[str, int]]:
        return [{"id": 0, "serverGen": first, "serverSibGen": 0}, {"id": 1, "serverGen": second, "serverSibGen": 0}]

    server = ReplicaServer({1: "first"})
    server.windows = [
        download_window(None, {2: "second"}, layerServerGens=layers(12, 20), exceededTransferLimit=True),
        download_window(None, {1: "third"}, layerServerGens=layers(20, 20)),
    ]
    with _offline(server, "perLayer") as (sync, store):
        store.save_replica(
            LocalReplicaState(REPLICA, "field_ops", "tablet", "perLayer", layer_server_gens={0: 10, 1: 15})
        )
        sync.pull_changes(REPLICA, store=store)
        state = store.get_replica(REPLICA)
    assert [form["replicaServerGen"] for form in server.downloads] == ["10", "12"]
    assert state is not None
    assert state.layer_server_gens == {0: 20, 1: 20}


@pytest.mark.parametrize("direction", [None, "", "sideways"])
def test_a_reply_without_a_direction_is_an_error(direction: str | None) -> None:
    server = ReplicaServer({1: "first"})
    server.windows = [download_window(99, {1: "lost"}, syncDirection=direction)]
    with _offline(server) as (sync, store):
        with pytest.raises(HonuaReplicaSyncError, match="syncDirection"):
            sync.synchronize(SynchronizeReplicaOptions(REPLICA), store=store)
        state = store.get_replica(REPLICA)
        assert state is not None
        assert state.server_gen == 10


async def test_the_async_client_keeps_and_resumes_the_same_way() -> None:
    server = ReplicaServer({1: "first"})
    server.kept_by_server = {1}
    server.windows = [
        download_window(12, {2: "second"}, exceededTransferLimit=True),
        download_window(14, {1: "third"}, replicaID=None),
    ]
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore() as store:
            sync = AsyncReplicaSyncClient(client, "field_ops")
            await sync.create_replica(CreateReplicaOptions("tablet"), store=store)
            store.queue_edit(REPLICA, _rename(1, "mine"))
            await sync.push_edits(REPLICA, store=store)
            assert [bool(edit.rejection) for edit in store.list_pending_edits(REPLICA)] == [True]
            assert (await sync.pull_changes(REPLICA, store=store)).replica_id == REPLICA
            assert _names(store) == {1: "third", 2: "second"}
            state = store.get_replica(REPLICA)
            assert state is not None
            assert state.server_gen == 14


@pytest.mark.parametrize("draft", [_add("last", -2000), _rename(-1, "last"), _delete(5)], ids=["add", "update", "delete"])
def test_the_work_to_queue_an_edit_does_not_grow_with_the_queue(draft: LocalEditDraft) -> None:
    def database_steps_to_queue(already_queued: int) -> int:
        with LocalReplicaStore() as store:
            store.set_object_id_fields(REPLICA, {0: OBJECT_ID_FIELD})
            for local_id in range(1, already_queued + 1):
                store.queue_edit(REPLICA, _add(f"hydrant {local_id}", -local_id))
            steps = 0

            def count_step() -> int:
                nonlocal steps
                steps += 1
                return 0

            store._conn.set_progress_handler(count_step, 1)
            store.queue_edit(REPLICA, draft)
            return steps

    assert database_steps_to_queue(1000) < 2 * database_steps_to_queue(10)
