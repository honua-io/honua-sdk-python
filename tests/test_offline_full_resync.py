"""When the server asks for a full resync, its copy replaces the local one."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
import pytest

from _replica_server import REPLICA, ReplicaServer, download_window, feature
from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    ExtractChangesOptions,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)

pytestmark = pytest.mark.anyio

DOWNLOADED_AT = 10


def _full_copy(server_gen: int, names: dict[int, str], **reply: Any) -> dict[str, Any]:
    return download_window(server_gen, names, fullResyncRequired=True, **reply)


@contextmanager
def _local_copy(*windows: Any) -> Iterator[tuple[ReplicaServer, ReplicaSyncClient, LocalReplicaStore]]:
    server = ReplicaServer({1: "kept", 2: "deleted on the server"})
    server.windows = list(windows)
    with HonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore() as store:
            sync = ReplicaSyncClient(client, "field_ops")
            sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            yield server, sync, store


def _names(store: LocalReplicaStore, layer_id: int = 0) -> dict[int, Any]:
    return {row.object_id: row.attributes["name"] for row in store.list_features(REPLICA, layer_id)}


def _position(store: LocalReplicaStore) -> int | None:
    state = store.get_replica(REPLICA)
    assert state is not None
    return state.server_gen


def test_rows_deleted_on_the_server_leave_the_local_copy() -> None:
    with _local_copy(_full_copy(40, {1: "kept", 3: "new"})) as (_, sync, store):
        store.set_object_id_fields(REPLICA, {1: "station_id"})
        store.upsert_features(REPLICA, 1, [feature(8, "in a layer that is empty now")])
        store.queue_edit(REPLICA, LocalEditDraft(0, "add", payload={"attributes": {"name": "queued"}}))

        result = sync.pull_changes(REPLICA, store=store)

        assert result.full_resync_required
        assert _names(store) == {1: "kept", 3: "new"}
        assert _names(store, 1) == {}
        assert _position(store) == 40
        assert len(store.list_pending_edits(REPLICA)) == 1


@pytest.mark.parametrize(
    ("server_gen", "layer_gens"), [(None, {0: 40}), (40, {}), (40, {0: 40})], ids=["per layer", "one", "both"]
)
def test_a_full_copy_replaces_every_stored_position(server_gen: int | None, layer_gens: dict[int, int]) -> None:
    stated = [{"id": layer_id, "serverGen": generation} for layer_id, generation in layer_gens.items()]
    windows = (
        download_window(None, {}, layerServerGens=[{"id": 0, "serverGen": 20}, {"id": 1, "serverGen": 20}]),
        _full_copy(server_gen, {1: "kept"}, layerServerGens=stated),
    )
    with _local_copy(*windows) as (_, sync, store):
        sync.pull_changes(REPLICA, store=store)
        sync.pull_changes(REPLICA, store=store)
        state = store.get_replica(REPLICA)
        assert state is not None
        assert (state.server_gen, state.layer_server_gens) == (server_gen, layer_gens)


@pytest.mark.parametrize("window", [_full_copy(40, {1: "kept"}), download_window(40, {}), download_window(DOWNLOADED_AT, {})])
def test_a_pull_makes_its_replica_the_latest_one(monkeypatch: pytest.MonkeyPatch, window: dict[str, Any]) -> None:
    with _local_copy(window) as (_, sync, store):
        an_hour_later = time.time() + 3600
        monkeypatch.setattr(time, "time", lambda: an_hour_later)

        sync.pull_changes(REPLICA, store=store)

        state = store.get_replica(REPLICA)
        assert state is not None
        assert state.updated_at == int(an_hour_later * 1000)


def test_a_full_copy_in_several_windows_keeps_the_position_of_each_layer() -> None:
    both = [{"id": 0, "serverGen": 5}, {"id": 1, "serverGen": 30}]
    windows = (
        _full_copy(5, {1: "kept"}, exceededTransferLimit=True, layerServerGens=both),
        download_window(40, {3: "new"}, layerServerGens=[{"id": 0, "serverGen": 40}]),
    )
    with _local_copy(*windows) as (_, sync, store):
        sync.pull_changes(REPLICA, store=store)
        state = store.get_replica(REPLICA)
        assert state is not None
        assert state.layer_server_gens == {0: 40, 1: 30}


def test_a_full_copy_in_several_windows_keeps_the_rows_of_each_window() -> None:
    windows = (
        _full_copy(5, {1: "kept"}, exceededTransferLimit=True),
        download_window(40, {3: "new"}),
    )
    with _local_copy(*windows) as (server, sync, store):
        result = sync.pull_changes(REPLICA, store=store)

        assert _names(store) == {1: "kept", 3: "new"}
        assert result.full_resync_required
        assert len(result.edits) == 2
        assert [form["replicaServerGen"] for form in server.downloads] == ["10", "5"]


@pytest.mark.parametrize(
    ("last_reply", "error"),
    [
        (httpx.Response(500, json={"error": {"code": 500, "message": "down"}}), HonuaError),
        (download_window(5, {}, exceededTransferLimit=True), HonuaReplicaSyncError),
        (_full_copy(5, {1: "again"}, exceededTransferLimit=True), HonuaReplicaSyncError),
        (download_window(40, {}, success=False), None),
    ],
)
def test_a_full_copy_that_stops_part_way_changes_nothing(last_reply: Any, error: type[Exception] | None) -> None:
    with _local_copy(_full_copy(5, {1: "renamed"}, exceededTransferLimit=True), last_reply) as (server, sync, store):
        before = _names(store)
        if error is None:
            assert not sync.pull_changes(REPLICA, store=store).success
        else:
            with pytest.raises(error):
                sync.pull_changes(REPLICA, store=store)
        assert _names(store) == before
        assert _position(store) == DOWNLOADED_AT

        server.windows = [_full_copy(40, {1: "renamed"})]
        sync.pull_changes(REPLICA, store=store)
        assert server.downloads[-1]["replicaServerGen"] == str(DOWNLOADED_AT)
        assert _names(store) == {1: "renamed"}


def test_a_full_resync_can_start_in_the_middle_of_a_pull() -> None:
    windows = (
        download_window(12, {4: "deleted during the pull"}, exceededTransferLimit=True),
        _full_copy(11, {1: "kept"}, exceededTransferLimit=True),
        _full_copy(30, {1: "kept"}, exceededTransferLimit=True),
        download_window(40, {3: "new"}),
    )
    with _local_copy(*windows) as (_, sync, store):
        result = sync.pull_changes(REPLICA, store=store)
        assert _names(store) == {1: "kept", 3: "new"}
        assert len(result.edits) == 2


def test_one_synchronize_call_replaces_the_copy_only_when_the_reply_is_complete() -> None:
    windows = (_full_copy(5, {3: "new"}, exceededTransferLimit=True), _full_copy(40, {3: "new"}))
    with _local_copy(*windows) as (_, sync, store):
        sync.synchronize(SynchronizeReplicaOptions(REPLICA), store=store)
        assert {1, 2} <= set(_names(store))
        assert _position(store) == DOWNLOADED_AT
        sync.synchronize(SynchronizeReplicaOptions(REPLICA), store=store)
        assert _names(store) == {3: "new"}


def test_extract_changes_reports_the_request() -> None:
    def answer(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"success": True, "fullResyncRequired": True})

    with HonuaClient("http://example.test", transport=httpx.MockTransport(answer)) as client:
        changes = ReplicaSyncClient(client, "field_ops").extract_changes(ExtractChangesOptions(REPLICA))
    assert changes.full_resync_required


async def test_the_async_client_replaces_the_copy() -> None:
    server = ReplicaServer({1: "kept", 2: "deleted on the server"})
    server.windows = [_full_copy(5, {1: "kept"}, exceededTransferLimit=True), download_window(40, {3: "new"})]
    async with AsyncHonuaClient("http://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore() as store:
            sync = AsyncReplicaSyncClient(client, "field_ops")
            await sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store=store)
            await sync.pull_changes(REPLICA, store=store)
            assert _names(store) == {1: "kept", 3: "new"}
