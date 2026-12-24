"""After a lost reply no push overwrites the change of another user unseen, and every edit can still be decided."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaHttpError
from honua_sdk.protocols import _replica_store
from honua_sdk.protocols.replica_sync import (
    HonuaReplicaSyncError,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    SynchronizeReplicaOptions,
)

from _replica_server import REPLICA, SharedReplica, download_window, feature, shared_replica

_CHANGED = {"updateFeatures": [feature(1, "server name")]}


@pytest.fixture
def replica(tmp_path: Path) -> Iterator[SharedReplica]:
    with shared_replica(tmp_path / "replica.db") as shared:
        yield shared


def test_a_pull_that_does_not_finish_blocks_the_push_until_one_does(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.server.rows[1] = "server name"
    replica.server.windows.append(httpx.Response(504))
    with pytest.raises(HonuaHttpError):
        replica.sync.pull_changes(REPLICA, replica.store)

    with pytest.raises(HonuaReplicaSyncError, match="pull_changes"):
        replica.push()
    assert replica.server.uploads == []

    replica.pull(_CHANGED)
    replica.push()

    assert replica.server.rows[1] == "server name"
    assert len(replica.open_conflicts()) == 1


def _lose_the_reply_to_a_pull(replica: SharedReplica) -> None:
    replica.server.rows[1] = "server name"
    replica.server.windows.append(httpx.Response(504))
    with pytest.raises(HonuaHttpError):
        replica.sync.pull_changes(REPLICA, replica.store)


def test_a_repeated_upload_waits_for_the_unfinished_pull(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    _lose_the_reply_to_a_pull(replica)

    with pytest.raises(HonuaReplicaSyncError, match="pull_changes"):
        replica.push()
    assert replica.server.uploads == []

    replica.pull(_CHANGED)
    assert len(replica.open_conflicts()) == 1


def test_a_withdrawn_upload_still_updates_the_other_features(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.queue("other client name", 2)
    replica.store.queue_edit(REPLICA, LocalEditDraft(0, "add", payload={"attributes": {"name": "new"}}))
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    replica.pull(_CHANGED)

    result = replica.push()

    assert replica.server.rows == {1: "server name", 2: "other client name"}
    assert [(edit.operation, edit.outcome_unknown) for edit in result.rejected_edits] == [("update", True), ("add", True)]


@pytest.mark.parametrize(("choice", "name"), [("keep_client", "client name"), ("keep_server", "server name")])
def test_a_choice_after_a_lost_reply_reaches_the_server(replica: SharedReplica, choice: Any, name: str) -> None:
    replica.queue("client name")
    replica.push_and_lose_the_reply()
    replica.pull(_CHANGED)

    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, choice))

    assert replica.push().success
    assert replica.server.rows[1] == name
    stored = replica.store.get_feature(REPLICA, 0, 1)
    assert stored is not None
    assert stored.attributes["name"] == name


def test_an_applied_edit_that_another_user_undid_is_not_sent_again(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.queue("other client name", 2)
    replica.push_and_lose_the_reply()
    replica.pull({"updateFeatures": [feature(1, "server name"), feature(2, "second")]})

    assert not replica.push().success

    assert replica.server.rows == {1: "server name", 2: "second"}
    assert [conflict.object_id for conflict in replica.open_conflicts()] == [1, 2]


def test_an_edit_that_was_sent_again_is_still_compared_with_the_next_pull(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.queue("other client name", 2)
    replica.push_and_lose_the_reply()
    replica.pull(_CHANGED)
    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_server"))
    replica.pull({"updateFeatures": [feature(2, "second")]})

    replica.push()

    assert replica.server.rows == {1: "server name", 2: "second"}


def test_an_upload_that_was_repeated_over_a_change_is_not_discarded_unseen(replica: SharedReplica) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA)
    replica.pull(_CHANGED)
    replica.push_and_lose_the_reply("lastWriteWins")
    replica.pull({"updateFeatures": [feature(2, "second")]})
    assert replica.server.rows[1] == "client name"

    with pytest.raises(HonuaReplicaSyncError, match="may have applied your edit"):
        replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_server"))

    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_client"))
    assert replica.push().success
    stored = replica.store.get_feature(REPLICA, 0, 1)
    assert stored is not None
    assert stored.attributes["name"] == replica.server.rows[1] == "client name"


@pytest.mark.parametrize("cause", ["changed neighbour", "review", "expired key"])
def test_an_edit_that_may_be_applied_is_not_discarded_unseen(
    replica: SharedReplica, monkeypatch: pytest.MonkeyPatch, cause: str
) -> None:
    replica.queue("client name")
    replica.queue("other client name", 2)
    replica.pull(_CHANGED)
    replica.push_and_lose_the_reply("lastWriteWins")
    if cause == "expired key":
        monkeypatch.setattr(_replica_store, "may_repeat_upload", lambda *_: False)
        replica.push()
    else:
        replica.pull({"updateFeatures": [feature(2, "second")]})
    if cause == "changed neighbour":
        replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 2, "keep_server"))
    if cause == "review":
        replica.push()

    with pytest.raises(HonuaReplicaSyncError, match="may have applied your edit"):
        replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_server"))
    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_client"))
    replica.push()

    stored = replica.store.get_feature(REPLICA, 0, 1)
    assert stored is not None
    assert stored.attributes["name"] == replica.server.rows[1] == "client name"


def test_a_store_of_an_earlier_release_needs_a_pull_first(tmp_path: Path) -> None:
    path = tmp_path / "replica.db"
    with shared_replica(path):
        pass
    with sqlite3.connect(path) as earlier:
        earlier.execute("ALTER TABLE replicas DROP COLUMN download_unfinished")
    earlier.close()

    with LocalReplicaStore(path) as store:
        store.queue_edit(REPLICA, LocalEditDraft(0, "update", object_id=1, payload={"attributes": {"name": "mine"}}))
        with pytest.raises(HonuaReplicaSyncError, match="pull_changes"):
            store.next_upload(REPLICA, conflict_handling="manualReview")


def test_a_download_into_the_store_starts_at_the_stored_position(replica: SharedReplica) -> None:
    replica.queue("client name")
    _lose_the_reply_to_a_pull(replica)
    replica.server.windows.append(download_window(11, {1: "server name"}))

    replica.sync.synchronize(SynchronizeReplicaOptions(REPLICA), replica.store)

    assert replica.server.downloads[-1]["replicaServerGen"] == "10"
    replica.push()
    assert replica.server.rows[1] == "server name"


def test_a_download_that_would_skip_changes_is_refused(replica: SharedReplica) -> None:
    with pytest.raises(HonuaReplicaSyncError, match="skips changes"):
        replica.sync.synchronize(SynchronizeReplicaOptions(REPLICA, replica_server_gen=11), replica.store)

    assert replica.server.downloads == []


@pytest.mark.parametrize("full_copy", [False, True])
def test_a_pull_that_stops_between_two_windows_blocks_the_push(replica: SharedReplica, *, full_copy: bool) -> None:
    replica.queue("client name")
    first = download_window(11, {1: "server name"}, exceededTransferLimit=True, fullResyncRequired=full_copy)
    replica.server.windows += [first, httpx.Response(504)]

    with pytest.raises(HonuaHttpError):
        replica.sync.pull_changes(REPLICA, replica.store)
    if full_copy:
        with pytest.raises(HonuaReplicaSyncError, match="pull_changes"):
            replica.push()
    else:
        replica.push()

    assert replica.server.uploads == []


def test_an_unfinished_pull_does_not_block_the_last_write_or_new_features(replica: SharedReplica) -> None:
    replica.store.begin_download(REPLICA)
    replica.store.queue_edit(REPLICA, LocalEditDraft(0, "add", payload={"attributes": {"name": "new"}}))
    assert replica.push().success

    replica.queue("client name")
    assert replica.push("lastWriteWins").success


def test_an_edit_with_an_unknown_outcome_does_not_overwrite_a_pulled_change(
    replica: SharedReplica, monkeypatch: pytest.MonkeyPatch
) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    replica.queue("later client name")
    monkeypatch.setattr(_replica_store, "may_repeat_upload", lambda *_: False)
    replica.push()
    unknown = [edit.edit_id for edit in replica.store.list_pending_edits(REPLICA) if edit.outcome_unknown]
    assert len(unknown) == 2

    replica.pull(_CHANGED)
    assert len(replica.open_conflicts()) == 1
    replica.store.requeue_edits(REPLICA, unknown)
    replica.push()

    assert replica.server.uploads == []
    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, "keep_client"))
    assert replica.push().success
    assert replica.server.rows[1] == "later client name"


@pytest.mark.parametrize("choice", ["keep_client", "keep_server"])
def test_a_choice_settles_an_edit_with_an_unknown_outcome(
    replica: SharedReplica, monkeypatch: pytest.MonkeyPatch, choice: Any
) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    monkeypatch.setattr(_replica_store, "may_repeat_upload", lambda *_: False)
    replica.push()
    replica.pull(_CHANGED)

    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, choice))

    assert replica.push().success
    assert replica.server.rows[1] == ("client name" if choice == "keep_client" else "server name")


@pytest.mark.parametrize("choice", ["keep_client", "keep_server"])
def test_a_later_edit_can_still_be_decided_after_an_upload_was_withdrawn(replica: SharedReplica, choice: Any) -> None:
    replica.queue("client name")
    replica.store.next_upload(REPLICA, conflict_handling="manualReview")
    replica.queue("later client name")
    replica.pull(_CHANGED)
    assert len(replica.push().rejected_edits) == 2
    assert [conflict.applied for conflict in replica.open_conflicts()] == [False]

    replica.pull(_CHANGED)
    replica.store.resolve_conflict(REPLICA, LocalConflictResolution(0, 1, choice))
    result = replica.push()

    assert result.success
    assert (replica.store.list_pending_edits(REPLICA), replica.open_conflicts()) == ((), ())
    assert replica.server.rows[1] == ("later client name" if choice == "keep_client" else "server name")
