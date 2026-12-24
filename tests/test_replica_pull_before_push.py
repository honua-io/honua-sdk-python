"""A pull that changes a feature with a queued edit opens a conflict, so that no push overwrites the change unseen."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError
from honua_sdk.protocols import _replica_store
from honua_sdk.protocols._replica_sync_codec import parse_synchronize_replica
from honua_sdk.protocols._replica_uploads import QueueWindow
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    HonuaReplicaSyncError,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaConflictRecord,
    ReplicaPageFeature,
    ReplicaPageResponse,
)

from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer, SharedReplica, download_window, feature, shared_replica

_CHANGED = {"updateFeatures": [feature(1, "server name")]}
_DELETED = {"deleteIds": [1]}


@pytest.fixture
def replica(tmp_path: Path) -> Iterator[SharedReplica]:
    with shared_replica(tmp_path / "replica.db") as shared:
        yield shared


def test_a_pull_opens_the_conflict_and_the_push_does_not_send_the_edit(replica: SharedReplica) -> None:
    replica.queue("client name")

    replica.pull(_CHANGED)

    (conflict,) = replica.open_conflicts()
    assert conflict.client_edit == LocalEditDraft(0, "update", 1, {"attributes": {"name": "client name"}})
    assert conflict.server_feature == {**feature(1, "server name"), "geometry": None}
    assert (conflict.server_deleted, conflict.applied) == (False, False)

    result = replica.push()

    assert replica.server.uploads == []
    assert replica.server.rows[1] == "server name"
    assert not result.success
    assert [edit.object_id for edit in result.rejected_edits] == [1]
    assert len(replica.open_conflicts()) == 1


@pytest.mark.parametrize(
    ("operation", "change_and_type"),
    [("update", (_CHANGED, 0)), ("delete", (_CHANGED, 2)), ("update", (_DELETED, 3)), ("delete", (_DELETED, 7))],
    ids=["both update", "deleted here", "deleted there", "both delete"],
)
def test_a_conflict_has_the_type_that_the_server_would_give_it(
    replica: SharedReplica, operation: Any, change_and_type: tuple[dict[str, Any], int]
) -> None:
    change, conflict_type = change_and_type
    payload = {"attributes": {"name": "client name"}} if operation == "update" else None
    replica.store.queue_edit(REPLICA, LocalEditDraft(0, operation, 1, payload))

    replica.pull(change)

    (conflict,) = replica.open_conflicts()
    assert conflict.conflict_type == conflict_type
    assert conflict.server_deleted is ("deleteIds" in change)


@pytest.mark.parametrize("pushed_before_the_choice", [True, False], ids=["push first", "choose first"])
def test_either_side_can_be_kept(replica: SharedReplica, *, pushed_before_the_choice: bool) -> None:
    replica.queue("client name")
    replica.queue("other client name", object_id=2)
    replica.pull({"updateFeatures": [feature(1, "server name"), feature(2, "other server name")]})
    if pushed_before_the_choice:
        replica.push()

    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_client"))
    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 2, "keep_server"))
    result = replica.push()

    assert result.success
    assert replica.server.rows == {1: "client name", 2: "other server name"}
    assert (replica.store.list_pending_edits(REPLICA), replica.open_conflicts()) == ((), ())


def test_later_edits_of_the_feature_wait_and_other_features_are_sent(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.pull(_CHANGED)
    replica.queue("later client name")
    replica.queue("other row", object_id=2)

    replica.push()

    assert replica.server.rows == {1: "server name", 2: "other row"}
    assert len(replica.store.list_pending_edits(REPLICA)) == 2


def test_a_requeued_edit_is_sent_and_closes_the_conflict(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.pull(_CHANGED)
    replica.push()

    replica.store.requeue_edits(REPLICA)
    replica.push()

    assert replica.server.rows[1] == "client name"
    assert replica.open_conflicts() == ()


def test_a_change_after_the_choice_is_a_new_conflict(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.pull(_CHANGED)
    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_client"))

    replica.pull({"updateFeatures": [feature(1, "newer server name")]})
    replica.push()

    assert replica.server.rows[1] == "newer server name"
    (conflict,) = replica.open_conflicts()
    assert (conflict.server_feature or {})["attributes"]["name"] == "newer server name"


def test_the_last_write_wins_by_default_and_the_conflict_says_so(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.pull(_CHANGED)

    assert replica.push("lastWriteWins").success

    assert replica.server.rows[1] == "client name"
    (conflict,) = replica.open_conflicts()
    assert conflict.applied
    assert (conflict.server_feature or {})["attributes"]["name"] == "server name"


def test_an_upload_with_a_lost_reply_does_not_overwrite_a_pulled_change_unseen(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    replica.pull(_CHANGED)

    replica.push()

    assert replica.server.rows[1] == "client name"
    (conflict,) = replica.open_conflicts()
    assert conflict.applied
    assert (conflict.server_feature or {})["attributes"]["name"] == "server name"


@pytest.mark.parametrize(
    ("name", "conflicts"), [("first", 0), ("server name", 1)], ids=["row is as it was", "row changed"]
)
def test_a_complete_copy_conflicts_only_where_it_differs(replica: SharedReplica, name: str, conflicts: int) -> None:
    replica.queue("client name")

    replica.pull({"updateFeatures": [feature(1, name), feature(2, "changed")]}, fullResyncRequired=True)

    assert len(replica.open_conflicts()) == conflicts


def test_a_change_that_arrives_twice_is_one_conflict(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.pull(_CHANGED)
    replica.pull(_CHANGED)
    replica.pull({"updateFeatures": [feature(1, "newer server name")]})

    (conflict,) = replica.open_conflicts()
    assert (conflict.server_feature or {})["attributes"]["name"] == "newer server name"


def test_the_edits_after_a_last_write_are_not_held_for_the_change_it_replaced(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.queue("later client name")
    replica.pull(_CHANGED)
    upload = replica.store.next_upload(REPLICA, queued=QueueWindow(max_edits=1))
    assert upload is not None
    reply = {"success": True, "syncDirection": "upload", "appliedUpdates": 1}
    replica.store.settle_upload(upload, parse_synchronize_replica(reply))

    assert replica.push().success
    assert replica.server.rows[1] == "later client name"


def test_a_conflict_that_the_server_reports_takes_the_place_of_the_pulled_one(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA)
    replica.pull(_CHANGED)
    reported = {"layerId": 0, "objectId": 1, "conflictType": 0, "applied": True, "editIndex": 0}
    replica.server.upload_reply = {"conflicts": [reported]}

    replica.push("lastWriteWins")

    assert [conflict.edit_index for conflict in replica.open_conflicts()] == [0]


def test_an_add_that_an_earlier_release_stored_with_a_positive_id_is_no_edit_of_that_row(
    replica: SharedReplica, tmp_path: Path
) -> None:
    replica.store.queue_edit(REPLICA, LocalEditDraft(0, "add", -1, {"attributes": {"name": "new"}}))
    with sqlite3.connect(tmp_path / "replica.db") as earlier:
        earlier.execute("UPDATE pending_edits SET object_id = 1")
    earlier.close()

    replica.pull(_CHANGED)

    assert replica.open_conflicts() == ()
    assert replica.push().success
    assert replica.server.rows == {1: "server name", 2: "second", 101: "new"}


@pytest.mark.parametrize("complete_copy", [False, True], ids=["page of changes", "complete copy"])
def test_a_page_over_grpc_opens_the_conflict_too(replica: SharedReplica, *, complete_copy: bool) -> None:
    replica.queue("client name")
    page = ReplicaPageResponse(upserts=(ReplicaPageFeature(1, feature(1, "server name")["attributes"]),))

    if complete_copy:
        replica.store.replace_with_replica_pages(REPLICA, 0, [page])
    else:
        replica.store.apply_replica_page(REPLICA, 0, page)
    replica.push()

    assert len(replica.open_conflicts()) == 1
    assert replica.server.uploads == []


def test_a_file_of_an_earlier_release_gets_the_protection(tmp_path: Path) -> None:
    path = tmp_path / "replica.db"
    server = ReplicaServer({1: "first"})
    with HonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore(path) as store:
            client.replica_sync("field").create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
            SharedReplica(server, client, store).queue("client name")
        with sqlite3.connect(path) as earlier:
            earlier.execute("ALTER TABLE pending_edits DROP COLUMN overtaken")
            earlier.execute("ALTER TABLE replicas DROP COLUMN is_partial")
            earlier.execute("ALTER TABLE replicas DROP COLUMN download_unfinished")
            earlier.execute("UPDATE pending_edits SET object_id = NULL, payload_json = ?", (_LEGACY_PAYLOAD,))
        earlier.close()
        with LocalReplicaStore(path) as store:
            replica = SharedReplica(server, client, store)
            replica.pull(_CHANGED)
            replica.push()

            assert server.rows == {1: "server name"}
            assert len(replica.open_conflicts()) == 1


_LEGACY_PAYLOAD = f'{{"attributes":{{"{OBJECT_ID_FIELD}":1,"name":"client name"}}}}'


@pytest.mark.anyio
async def test_an_async_pull_opens_the_conflict(tmp_path: Path) -> None:
    server = ReplicaServer({1: "first"})
    async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(server)) as client:
        with LocalReplicaStore(tmp_path / "replica.db") as store:
            sync = AsyncReplicaSyncClient(client, "field")
            await sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
            store.queue_edit(REPLICA, LocalEditDraft(0, "update", 1, {"attributes": {"name": "client name"}}))
            server.rows[1] = "server name"
            server.windows.append(download_window(11, {1: "server name"}))

            await sync.pull_changes(REPLICA, store)
            await sync.push_edits(REPLICA, store=store, conflict_handling="manualReview")

            assert server.rows == {1: "server name"}
            assert len(store.list_conflicts(REPLICA, status="open")) == 1
