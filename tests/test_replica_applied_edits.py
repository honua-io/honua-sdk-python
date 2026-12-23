"""The server leaves the edits of a replica out of its downloads, so a push applies them to the local copy."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)

from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer, download_window

POINT = {"x": 1.0, "y": 2.0}


@pytest.fixture
def server() -> ReplicaServer:
    return ReplicaServer({1: "first", 2: "second"})


@pytest.fixture
def store(tmp_path: Path) -> Iterator[LocalReplicaStore]:
    with LocalReplicaStore(tmp_path / "replica.db") as store:
        yield store


@pytest.fixture
def sync(server: ReplicaServer, store: LocalReplicaStore) -> Iterator[ReplicaSyncClient]:
    with HonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client:
        sync = client.replica_sync("field")
        sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
        yield sync


def _local(store: LocalReplicaStore) -> dict[int, Any]:
    return {row.object_id: row.attributes["name"] for row in store.list_features(REPLICA, 0)}


def test_applied_edits_change_the_local_copy(
    server: ReplicaServer, store: LocalReplicaStore, sync: ReplicaSyncClient
) -> None:
    store.queue_edit(REPLICA, LocalEditDraft(0, "update", 1, {"attributes": {"NAME": "renamed"}, "geometry": POINT}))
    store.queue_edit(REPLICA, LocalEditDraft(0, "delete", 2))
    store.queue_edit(REPLICA, LocalEditDraft(0, "add", payload={"attributes": {"name": "added"}, "geometry": POINT}))
    assert _local(store) == {1: "first", 2: "second"}

    sync.push_edits(REPLICA, store=store)

    assert _local(store) == {1: "renamed", 101: "added"}
    updated, added = store.list_features(REPLICA, 0)
    assert updated.attributes == {"id": 900, "fid": 901, OBJECT_ID_FIELD: 1, "name": "renamed"}
    assert added.attributes == {"name": "added", OBJECT_ID_FIELD: 101}
    assert (updated.geometry, added.geometry) == (POINT, POINT)


def test_an_edit_that_the_server_refused_does_not_change_the_local_copy(
    server: ReplicaServer, store: LocalReplicaStore, sync: ReplicaSyncClient
) -> None:
    server.refused_names.add("taken")
    server.kept_by_server.add(1)
    store.queue_edit(REPLICA, LocalEditDraft(0, "add", payload={"attributes": {"name": "taken"}}))
    store.queue_edit(REPLICA, LocalEditDraft(0, "update", 1, {"attributes": {"name": "renamed"}}))

    sync.push_edits(REPLICA, store=store, conflict_handling="manualReview")

    assert _local(store) == {1: "first", 2: "second"}


def test_a_change_downloaded_before_the_reply_arrived_is_downloaded_again(
    server: ReplicaServer, store: LocalReplicaStore, sync: ReplicaSyncClient
) -> None:
    store.queue_edit(REPLICA, LocalEditDraft(0, "update", 1, {"attributes": {"name": "renamed"}}))
    store.next_upload(REPLICA)
    server.windows.append(download_window(12, {1: "changed later by someone else"}))
    sync.pull_changes(REPLICA, store)

    sync.push_edits(REPLICA, store=store)
    server.windows.append(download_window(12, {1: "changed later by someone else"}))
    sync.pull_changes(REPLICA, store)

    assert [download["replicaServerGen"] for download in server.downloads] == ["10", "10"]
    assert _local(store)[1] == "changed later by someone else"
