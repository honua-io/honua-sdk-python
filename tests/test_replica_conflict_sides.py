"""A replica conflict carries the edit of the replica and the row of the server, and either can be kept."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    HonuaReplicaSyncError,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaConflictRecord,
    ReplicaLayerEdits,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)

from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer, download_window, feature


class ReviewedReplica:
    """A replica of two rows whose row 1 the server changed after the download."""

    def __init__(self, server: ReplicaServer, sync: ReplicaSyncClient, store: LocalReplicaStore) -> None:
        self.path = Path(store._path)
        self.server = server
        self.sync = sync
        self.store = store

    def queue(self, name: str, object_id: int = 1) -> None:
        payload = {"attributes": {"name": name}}
        self.store.queue_edit(REPLICA, LocalEditDraft(0, "update", object_id=object_id, payload=payload))

    def push(self) -> Any:
        return self.sync.push_edits(REPLICA, store=self.store, conflict_handling="manualReview")

    def pull(self, **reply: Any) -> None:
        self.server.kept_by_server.clear()
        changed = {1: self.server.rows[1]} if 1 in self.server.rows else {}
        self.server.windows.append(download_window(11, changed, **reply))
        self.sync.pull_changes(REPLICA, self.store)

    def resolve(self, choice: Any) -> int:
        return self.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, choice))

    def open_conflicts(self) -> tuple[ReplicaConflictRecord, ...]:
        return self.store.list_conflicts(REPLICA, status="open")

    def queued_names(self) -> list[str]:
        return [str((edit.payload or {})["attributes"]["name"]) for edit in self.store.list_pending_edits(REPLICA)]

    def local_name(self) -> str | None:
        row = self.store.get_feature(REPLICA, 0, 1)
        return row.attributes["name"] if row else None


@pytest.fixture
def replica(tmp_path: Path) -> Iterator[ReviewedReplica]:
    server = ReplicaServer({1: "first", 2: "second"})
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client,
        LocalReplicaStore(tmp_path / "replica.db") as store,
    ):
        sync = client.replica_sync("field")
        sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
        server.rows[1] = "server name"
        server.kept_by_server.add(1)
        yield ReviewedReplica(server, sync, store)


def test_a_conflict_shows_both_sides(replica: ReviewedReplica) -> None:
    replica.queue("client name")

    replica.push()

    (before_download,) = replica.open_conflicts()
    assert before_download.client_edit == LocalEditDraft(0, "update", 1, {"attributes": {"name": "client name"}})
    assert (before_download.server_feature, before_download.server_deleted) == (None, None)

    replica.pull()

    (conflict,) = replica.open_conflicts()
    assert conflict.client_edit == before_download.client_edit
    assert conflict.server_feature == {**feature(1, "server name"), "geometry": None}
    assert conflict.server_deleted is False


def test_keeping_the_edit_of_the_replica_applies_it_with_the_next_push(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.queue("later client name")
    replica.push()
    replica.pull()

    assert replica.resolve("keep_client") == 1
    replica.push()

    assert replica.server.rows[1] == "later client name"
    assert (replica.queued_names(), replica.open_conflicts()) == ([], ())


def test_keeping_the_row_of_the_server_discards_the_edits_that_waited(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.queue("later client name")
    replica.push()
    replica.queue("other row", object_id=2)
    replica.pull()

    assert replica.resolve("keep_server") == 1
    assert replica.queued_names() == ["other row"]
    replica.push()

    assert replica.server.rows == {1: "server name", 2: "other row"}
    assert replica.local_name() == "server name"


def test_an_edit_waits_until_the_row_of_the_server_is_downloaded(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()

    with pytest.raises(HonuaReplicaSyncError, match="pull_changes"):
        replica.resolve("keep_client")

    assert len(replica.open_conflicts()) == 1
    assert replica.store.list_pending_edits(REPLICA)[0].rejection is not None


def test_a_conflict_says_that_the_server_deleted_the_feature(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    del replica.server.rows[1]

    replica.pull(edits=[{"id": 0, "deleteIds": [1]}])

    (conflict,) = replica.open_conflicts()
    assert (conflict.server_feature, conflict.server_deleted) == (None, True)


def test_a_complete_copy_delivers_the_row_of_the_server(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    del replica.server.rows[1]

    replica.pull(fullResyncRequired=True, edits=[{"id": 0, "addFeatures": [feature(2, "second")]}])

    assert [conflict.server_deleted for conflict in replica.open_conflicts()] == [True]


def test_a_push_asks_for_the_conflict_handling_of_its_caller(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    upload = replica.store.next_upload(REPLICA, conflict_handling="manualReview")

    assert upload is not None
    assert upload.form["conflictHandling"] == "manualReview"


def test_a_conflict_of_a_request_with_explicit_edits_can_be_kept(replica: ReviewedReplica) -> None:
    update = {"attributes": {OBJECT_ID_FIELD: 1, "name": "client name"}}
    edits = [ReplicaLayerEdits(0, adds=[{"attributes": {"name": "added"}}], updates=[update])]

    result = replica.sync.synchronize(SynchronizeReplicaOptions(REPLICA, "upload", edits), replica.store)
    assert [conflict.client_edit for conflict in result.conflicts] == [LocalEditDraft(0, "update", 1, update)]
    replica.pull()
    replica.resolve("keep_client")
    replica.push()

    assert replica.server.rows[1] == "client name"


def test_an_unknown_resolution_is_refused(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()

    with pytest.raises(HonuaReplicaSyncError, match="keep_client"):
        replica.resolve("mine")

    assert len(replica.open_conflicts()) == 1


def test_a_database_from_an_earlier_release_keeps_its_conflicts(tmp_path: Path) -> None:
    path = tmp_path / "earlier.db"
    with LocalReplicaStore(path) as store:
        store.record_conflicts(REPLICA, [ReplicaConflictRecord(0, 1, 1)])
    with sqlite3.connect(path) as database:
        for column in ("client_operation", "client_payload_json", "server_attributes_json", "server_geometry_json"):
            database.execute(f"ALTER TABLE conflicts DROP COLUMN {column}")
        database.execute("ALTER TABLE conflicts DROP COLUMN server_deleted")
    database.close()

    with LocalReplicaStore(path) as store:
        assert store.list_conflicts(REPLICA) == (ReplicaConflictRecord(0, 1, 1),)
        assert store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_server")) == 1


@pytest.mark.anyio
async def test_an_async_push_keeps_both_sides(tmp_path: Path, anyio_backend: str) -> None:
    server = ReplicaServer({1: "first"})
    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore(tmp_path / "replica.db") as store:
            sync = AsyncReplicaSyncClient(client, "field")
            await sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
            server.kept_by_server.add(1)
            store.queue_edit(REPLICA, LocalEditDraft(0, "update", 1, {"attributes": {"name": "client name"}}))
            await sync.push_edits(REPLICA, store=store, conflict_handling="manualReview")

            (conflict,) = store.list_conflicts(REPLICA)
            assert conflict.client_edit is not None


def test_a_conflict_after_a_lost_reply_shows_the_row_that_an_earlier_pull_delivered(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    replica.pull()
    replica.server.kept_by_server.add(1)
    replica.push()

    replica.pull(edits=[])

    (conflict,) = replica.open_conflicts()
    assert conflict.server_feature == {**feature(1, "server name"), "geometry": None}
    replica.resolve("keep_client")
    replica.push()
    assert replica.server.rows[1] == "client name"


def test_a_partial_pull_does_not_say_what_the_server_holds(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    window = download_window(11, {2: "second"}, exceededTransferLimit=True)
    replica.server.windows += [window, httpx.Response(400)]

    with pytest.raises(HonuaHttpError):
        replica.sync.pull_changes(REPLICA, replica.store)

    assert [conflict.server_deleted for conflict in replica.open_conflicts()] == [None]


def test_an_edit_that_the_server_applied_is_not_sent_again(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    replica.pull()
    replica.store.requeue_edits(REPLICA)
    replica.queue("newer client name")
    replica.push()

    assert replica.resolve("keep_client") == 0
    replica.push()

    assert replica.server.rows[1] == "newer client name"
    assert [conflict.resolution for conflict in replica.store.list_conflicts(REPLICA)] == ["keep_client"]


def test_keeping_a_requeued_edit_leaves_it_in_the_queue_once(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    replica.pull()
    replica.store.requeue_edits(REPLICA)

    assert replica.resolve("keep_client") == 1
    assert replica.queued_names() == ["client name"]


@pytest.mark.parametrize(("choice", "name"), [("keep_client", "later client name"), ("keep_server", "server name")])
def test_an_edit_queued_after_the_conflict_waits_for_the_choice(
    replica: ReviewedReplica, choice: str, name: str
) -> None:
    replica.queue("client name")
    replica.push()
    replica.pull()
    replica.queue("later client name")

    replica.push()
    assert replica.server.rows[1] == "server name"
    replica.resolve(choice)
    replica.push()

    assert replica.server.rows[1] == name
    assert replica.queued_names() == []


def test_the_row_of_the_server_cannot_be_kept_while_an_upload_is_undecided(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    replica.pull()
    replica.store.requeue_edits(REPLICA)
    replica.store.next_upload(REPLICA)

    with pytest.raises(HonuaReplicaSyncError, match="Push again"):
        replica.resolve("keep_server")

    assert len(replica.open_conflicts()) == 1


def test_a_discarded_edit_cannot_be_kept(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    replica.pull()
    replica.store.clear_pending_edits(REPLICA)

    with pytest.raises(HonuaReplicaSyncError, match="no longer in the queue"):
        replica.resolve("keep_client")

    assert replica.resolve("keep_server") == 1


def test_an_explicit_edit_waits_in_the_queue_with_the_later_ones(replica: ReviewedReplica) -> None:
    update = {"attributes": {OBJECT_ID_FIELD: 1, "name": "client name"}}
    replica.sync.push_edits(REPLICA, [ReplicaLayerEdits(0, updates=[update])], replica.store)
    replica.queue("later client name")
    replica.pull()

    assert all(edit.rejection for edit in replica.store.list_pending_edits(REPLICA))
    replica.resolve("keep_client")
    replica.push()

    assert replica.server.rows[1] == "later client name"


def test_a_conflict_from_an_earlier_release_can_keep_either_side(replica: ReviewedReplica) -> None:
    replica.queue("client name")
    replica.push()
    replica.server.kept_by_server.clear()
    with sqlite3.connect(replica.path) as database:
        database.execute("UPDATE conflicts SET client_operation = NULL, client_payload_json = NULL")
        database.execute("UPDATE features SET attributes_json = json_set(attributes_json, '$.name', 'server name')")
    database.close()

    replica.pull(edits=[])
    replica.resolve("keep_client")
    replica.push()

    assert replica.server.rows[1] == "client name"


@pytest.mark.parametrize(("choice", "name"), [("keep_client", "client name"), ("keep_server", "server name")])
def test_the_local_row_is_the_row_of_the_server_after_the_choice(
    replica: ReviewedReplica, choice: str, name: str
) -> None:
    replica.queue("client name")
    replica.push()
    replica.pull()
    replica.resolve(choice)
    replica.push()

    replica.pull(edits=[])

    assert (replica.local_name(), replica.server.rows[1]) == (name, name)


def test_an_edit_queued_before_an_explicit_one_waits_with_it(replica: ReviewedReplica) -> None:
    replica.queue("queued name")
    update = {"attributes": {OBJECT_ID_FIELD: 1, "name": "explicit name"}}
    edits = [ReplicaLayerEdits(0, updates=[update])]
    replica.sync.push_edits(REPLICA, edits, replica.store, conflict_handling="manualReview")
    replica.pull()

    replica.push()

    assert replica.server.rows[1] == "server name"
    assert len(replica.open_conflicts()) == 1
    replica.resolve("keep_client")
    replica.push()
    assert replica.server.rows[1] == "explicit name"


@pytest.mark.parametrize(("choice", "name"), [("keep_client", "client name"), ("keep_server", "server name")])
def test_an_edit_that_an_earlier_release_queued_without_an_object_id_can_be_settled(
    replica: ReviewedReplica, choice: str, name: str
) -> None:
    replica.store.queue_edit(
        REPLICA, LocalEditDraft(0, "update", payload={"attributes": {OBJECT_ID_FIELD: 1, "name": "client name"}})
    )
    with sqlite3.connect(replica.path) as database:
        database.execute("UPDATE pending_edits SET object_id = NULL")
        database.execute("DELETE FROM replica_layers")
    database.close()
    replica.push()
    replica.pull()

    replica.resolve(choice)
    assert replica.store.requeue_edits(REPLICA) == 0
    replica.push()

    assert (replica.server.rows[1], replica.queued_names()) == (name, [])
