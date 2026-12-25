"""Tests for replica protocol reply-shape alignment and server-assigned Global IDs."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaHttpError, HonuaResponseError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    ExtractChangesOptions,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaLayerChanges,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
    SynchronizeReplicaResult,
)
from honua_sdk.protocols.version_management import (
    StopEditingOptions,
    VersionManagementClient,
)

from _replica_server import OBJECT_ID_FIELD, REPLICA, ReplicaServer, feature


def _created(server_gen: int | None = 10, **extra: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "replicaID": REPLICA,
        "replicaName": "tablet",
        "syncModel": "perReplica",
        "layers": [{"id": 0, "serverGen": 10, "features": [feature(1, "first"), feature(2, "second")]}],
    }
    if server_gen is not None:
        body["serverGen"] = server_gen
    body.update(extra)
    return body


def _make_store(tmp_path: Path) -> LocalReplicaStore:
    return LocalReplicaStore(tmp_path / "replica.db")


def _seed_store(store: LocalReplicaStore, reply: dict[str, Any]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/0"):
            return httpx.Response(200, json={"id": 0, "objectIdField": OBJECT_ID_FIELD})
        return httpx.Response(200, json=reply)

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        client.replica_sync("field").create_replica(CreateReplicaOptions("tablet", layers=[0]), store)


def _sync_reply(edits: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
    return {
        "success": True,
        "replicaID": REPLICA,
        "syncDirection": "download",
        "serverGen": 12,
        "layerServerGens": [{"id": 0, "serverGen": 12, "serverSibGen": 0}],
        "edits": edits,
        **extra,
    }


def _names(store: LocalReplicaStore) -> dict[int, str]:
    return {row.object_id: row.attributes["name"] for row in store.list_features(REPLICA, 0)}


@pytest.mark.parametrize("mode", ["sync", "async"])
def test_pull_and_synchronize_read_standard_features_shape(tmp_path: Path, mode: str) -> None:
    reply = _sync_reply(
        [
            {
                "id": 0,
                "adds": 1,
                "updates": 1,
                "deletes": 1,
                "features": {
                    "adds": [feature(3, "added")],
                    "updates": [feature(1, "updated")],
                    "deleteIds": [2],
                },
            }
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/0"):
            return httpx.Response(200, json={"id": 0, "objectIdField": OBJECT_ID_FIELD})
        return httpx.Response(200, json=reply)

    async def pull_async(store: LocalReplicaStore) -> None:
        async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
            await AsyncReplicaSyncClient(client, "field").pull_changes(REPLICA, store)

    with _make_store(tmp_path) as store:
        _seed_store(store, _created())
        if mode == "sync":
            with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
                client.replica_sync("field").pull_changes(REPLICA, store)
        else:
            asyncio.run(pull_async(store))

        assert _names(store) == {1: "updated", 3: "added"}
        state = store.get_replica(REPLICA)
        assert state is not None and state.server_gen == 12


def test_synchronize_merges_both_shapes_without_duplicating_changes(tmp_path: Path) -> None:
    reply = _sync_reply(
        [
            {
                "id": 0,
                "adds": 2,
                "updates": 1,
                "deletes": 1,
                "addFeatures": [feature(3, "added")],
                "updateFeatures": [feature(1, "updated")],
                "deleteIds": [2],
                "features": {
                    "adds": [feature(3, "added"), feature(4, "nested-only")],
                    "updates": [feature(1, "updated")],
                    "deleteIds": [2],
                },
            }
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/0"):
            return httpx.Response(200, json={"id": 0, "objectIdField": OBJECT_ID_FIELD})
        return httpx.Response(200, json=reply)

    with _make_store(tmp_path) as store:
        _seed_store(store, _created())
        with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
            result = client.replica_sync("field").synchronize(
                SynchronizeReplicaOptions(replica_id=REPLICA), store=store
            )

        assert len(result.edits[0].add_features) == 2
        assert len(result.edits[0].update_features) == 1
        assert result.edits[0].delete_ids == (2,)
        assert _names(store) == {1: "updated", 3: "added", 4: "nested-only"}


def test_extract_changes_reads_edits_and_merges_with_layer_changes() -> None:
    replies = [
        {
            "success": True,
            "serverGen": 12,
            "minServerGen": 10,
            "maxServerGen": 12,
            "edits": [
                {
                    "id": 0,
                    "adds": 1,
                    "updates": 0,
                    "deletes": 1,
                    "features": {"adds": [feature(3, "from-edits")], "deleteIds": [2]},
                }
            ],
        },
        {
            "success": True,
            "serverGen": 13,
            "minServerGen": 12,
            "maxServerGen": 13,
            "layerChanges": [
                {
                    "id": 0,
                    "adds": 1,
                    "updates": 0,
                    "deletes": 1,
                    "addFeatures": [feature(4, "both")],
                    "deleteIds": [5],
                }
            ],
            "edits": [
                {
                    "id": 0,
                    "adds": 1,
                    "updates": 0,
                    "deletes": 1,
                    "features": {"adds": [feature(4, "both")], "deleteIds": [5]},
                }
            ],
        },
    ]

    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=replies.pop(0))

    with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
        sync = client.replica_sync("field")
        first = sync.extract_changes(ExtractChangesOptions(replica_id=REPLICA))
        second = sync.extract_changes(ExtractChangesOptions(replica_id=REPLICA))

    assert len(first.layer_changes) == 1
    assert first.layer_changes[0].add_features == (feature(3, "from-edits"),)
    assert first.layer_changes[0].delete_ids == (2,)
    assert len(second.layer_changes) == 1
    assert second.layer_changes[0].add_features == (feature(4, "both"),)
    assert second.layer_changes[0].delete_ids == (5,)


@pytest.mark.parametrize(
    "bad_entry",
    [
        {"id": 0, "adds": 1, "updates": 0, "deletes": 0},
        {"id": 0, "inserted": [feature(3, "unknown-shape")]},
        {"id": 0, "adds": 2, "updates": 0, "deletes": 0, "addFeatures": [feature(3, "only-one")]},
        {"id": 0, "adds": 0, "updates": 2, "deletes": 0, "features": {"updates": [feature(1, "only-one")]}},
        {"id": 0, "adds": 0, "updates": 0, "deletes": 2, "features": {"deleteIds": [2]}},
    ],
)
@pytest.mark.parametrize("resync_mode", ["delta", "full_resync"])
def test_bad_or_short_layer_entry_raises_and_keeps_stored_state(
    tmp_path: Path, bad_entry: dict[str, Any], resync_mode: str
) -> None:
    reply = _sync_reply([bad_entry], fullResyncRequired=resync_mode == "full_resync")

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/0"):
            return httpx.Response(200, json={"id": 0, "objectIdField": OBJECT_ID_FIELD})
        return httpx.Response(200, json=reply)

    with _make_store(tmp_path) as store:
        _seed_store(store, _created())
        with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(HonuaReplicaSyncError):
                client.replica_sync("field").pull_changes(REPLICA, store)

        assert _names(store) == {1: "first", 2: "second"}
        state = store.get_replica(REPLICA)
        assert state is not None and state.server_gen == 10


def test_apply_sync_result_rejects_short_counts_before_replacing_full_copy(tmp_path: Path) -> None:
    with _make_store(tmp_path) as store:
        _seed_store(store, _created())
        short = SynchronizeReplicaResult(
            success=True,
            replica_id=REPLICA,
            sync_direction="download",
            server_gen=20,
            full_resync_required=True,
            edits=(ReplicaLayerChanges(layer_id=0, adds=1, add_features=()),),
        )
        with pytest.raises(HonuaReplicaSyncError):
            store.apply_sync_result(short)

        assert _names(store) == {1: "first", 2: "second"}
        state = store.get_replica(REPLICA)
        assert state is not None and state.server_gen == 10


def test_replica_server_gen_is_accepted_in_create_and_synchronize(tmp_path: Path) -> None:
    created = _created(server_gen=None, replicaServerGen=10)
    sync_reply = {
        "success": True,
        "replicaID": REPLICA,
        "syncDirection": "download",
        "replicaServerGen": 14,
        "layerServerGens": [{"id": 0, "serverGen": 14, "serverSibGen": 0}],
        "edits": [{"id": 0, "adds": 1, "features": {"adds": [feature(3, "third")]}}],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/0"):
            return httpx.Response(200, json={"id": 0, "objectIdField": OBJECT_ID_FIELD})
        if request.url.path.endswith("/createReplica"):
            return httpx.Response(200, json=created)
        return httpx.Response(200, json=sync_reply)

    with _make_store(tmp_path) as store:
        with HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
            sync = client.replica_sync("field")
            made = sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
            pulled = sync.pull_changes(REPLICA, store)

        assert made.server_gen == 10
        assert pulled.server_gen == 14
        state = store.get_replica(REPLICA)
        assert state is not None and state.server_gen == 14


def test_conflicting_server_gen_and_replica_server_gen_raises() -> None:
    reply = _sync_reply(
        [{"id": 0, "adds": 0, "features": {}}],
        replicaServerGen=99,
    )

    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=reply))
    with HonuaClient("https://example.test", transport=transport) as client:
        with pytest.raises(HonuaReplicaSyncError, match="Conflicting generation values"):
            client.replica_sync("field").synchronize(SynchronizeReplicaOptions(replica_id=REPLICA))


def test_upload_summary_and_zero_change_download_entries_without_feature_arrays() -> None:
    replies = [
        {
            "success": True,
            "replicaID": REPLICA,
            "syncDirection": "upload",
            "serverGen": 11,
            "edits": [{"id": 72007, "adds": 0, "updates": 1, "deletes": 0}],
        },
        {
            "success": True,
            "replicaID": REPLICA,
            "syncDirection": "download",
            "serverGen": 12,
            "edits": [{"id": 72007, "adds": 0, "updates": 0, "deletes": 0}],
        },
    ]
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json=replies.pop(0)))
    with HonuaClient("https://example.test", transport=transport) as client:
        sync = client.replica_sync("field")
        uploaded = sync.synchronize(SynchronizeReplicaOptions(replica_id=REPLICA, sync_direction="upload"))
        downloaded = sync.synchronize(SynchronizeReplicaOptions(replica_id=REPLICA, sync_direction="download"))

    assert uploaded.edits[0].updates == 1
    assert uploaded.edits[0].update_features == ()
    assert downloaded.edits[0].adds == 0
    assert downloaded.edits[0].add_features == ()


def test_push_edits_stores_server_assigned_global_id_on_local_add(tmp_path: Path) -> None:
    server = ReplicaServer({1: "first"})

    def handler(request: httpx.Request) -> httpx.Response:
        response = server(request)
        if request.url.path.endswith("/synchronizeReplica"):
            body = json.loads(response.content)
            for group in body.get("editResults", []):
                for item in group.get("addResults", []):
                    item["globalId"] = "{11111111-2222-3333-4444-555555555555}"
            return httpx.Response(response.status_code, json=body)
        return response

    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client,
        _make_store(tmp_path) as store,
    ):
        sync = client.replica_sync("field")
        sync.create_replica(CreateReplicaOptions("tablet", layers=[0]), store)
        store.queue_edit(REPLICA, LocalEditDraft(0, "add", payload={"attributes": {"name": "added"}}))
        sync.push_edits(REPLICA, store=store)

        added = store.get_feature(REPLICA, 0, 101)
        assert added is not None
        assert added.global_id == "{11111111-2222-3333-4444-555555555555}"
        assert added.attributes["GlobalID"] == "{11111111-2222-3333-4444-555555555555}"


def test_stop_editing_discard_failure_raises_sdk_error() -> None:
    guid = "11111111-2222-3333-4444-555555555555"
    seen_save_edits: list[str] = []

    def refuse_discard(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/startEditing"):
            return httpx.Response(200, json={"success": True, "moment": 1})
        form = parse_qs(request.content.decode())
        seen_save_edits.append(form["saveEdits"][0])
        return httpx.Response(200, json={"success": False})

    with HonuaClient("https://example.test", transport=httpx.MockTransport(refuse_discard)) as client:
        vm = VersionManagementClient(client, "parcels")
        with pytest.raises(HonuaResponseError):
            with vm.edit_session(guid, save_edits=False):
                pass
    assert seen_save_edits == ["false"]

    def http_error_discard(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"code": 400, "message": "discard unsupported"}})

    with HonuaClient("https://example.test", transport=httpx.MockTransport(http_error_discard)) as client:
        vm = VersionManagementClient(client, "parcels")
        with pytest.raises(HonuaHttpError):
            vm.stop_editing(guid, StopEditingOptions(save_edits=False))
