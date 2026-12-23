"""Tests for REST ReplicaSyncClient, AsyncReplicaSyncClient, and LocalReplicaStore."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient, HonuaResponseError
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    CreateReplicaResult,
    ExtractChangesOptions,
    HonuaReplicaSyncError,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaLayerEdits,
    ReplicaLayerInfo,
    ReplicaLayerServerGen,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)

_BASE = "/rest/services/field_ops/FeatureServer"

_REPLICA_INFO_BODY = {
    "replicaID": "rep-1",
    "replicaName": "tablet-a",
    "syncModel": "perReplica",
    "replicaServerGen": 10,
    "layerServerGens": [{"id": 0, "serverGen": 10, "serverSibGen": 0}],
    "creationDate": 1700000000000,
    "lastSyncDate": 1700000100000,
    "layers": [{"id": 0, "queryOption": "all", "useGeometry": True, "where": "1=1"}],
}

_INITIAL_FEATURES = [
    {"attributes": {"OBJECTID": 1, "GlobalID": "g-1", "name": "Hydrant A"}, "geometry": {"x": -122.4, "y": 37.7}},
    {"attributes": {"OBJECTID": 2, "GlobalID": "g-2", "name": "Hydrant B"}, "geometry": {"x": -122.5, "y": 37.8}},
]

_EXTRACT_BODY = {
    "success": True,
    "serverGen": 12,
    "minServerGen": 10,
    "maxServerGen": 12,
    "layerServerGens": [{"id": 0, "serverGen": 12, "serverSibGen": 0}],
    "layerChanges": [
        {
            "id": 0,
            "adds": 1,
            "updates": 0,
            "deletes": 1,
            "addFeatures": [{"attributes": {"OBJECTID": 3, "name": "Hydrant C"}}],
            "deleteIds": [2],
        }
    ],
}

_UPLOAD_BODY = {
    "success": True,
    "syncDirection": "upload",
    "serverGen": 15,
    "layerServerGens": [{"id": 0, "serverGen": 15, "serverSibGen": 0}],
    "appliedAdds": 1,
    "appliedUpdates": 1,
    "appliedDeletes": 1,
    "conflicts": [
        {"layerId": 0, "objectId": 1, "conflictType": 1, "applied": False, "editIndex": 0, "conflictId": "conf-1"}
    ],
}

_DOWNLOAD_BODY = {
    "success": True,
    "serverGen": 12,
    "layerServerGens": [{"id": 0, "serverGen": 12, "serverSibGen": 0}],
    "edits": [
        {
            "id": 0,
            "adds": 1,
            "updates": 1,
            "deletes": 1,
            "addFeatures": [{"attributes": {"OBJECTID": 3, "name": "Hydrant C"}}],
            "updateFeatures": [{"attributes": {"OBJECTID": 1, "name": "Hydrant A2"}}],
            "deleteIds": [2],
        }
    ],
}


def _form_dict(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


def _upload_body(edits: list[dict[str, Any]]) -> dict[str, Any]:
    updated = [feature["attributes"]["OBJECTID"] for entry in edits for feature in entry["features"].get("updates", [])]
    return _UPLOAD_BODY if 1 in updated else {**_UPLOAD_BODY, "conflicts": []}


def _dispatch_rest(path: str, form: dict[str, str]) -> httpx.Response:
    if path == f"{_BASE}/0":
        return httpx.Response(200, json={"id": 0, "objectIdField": "OBJECTID"})
    if path == f"{_BASE}/replicas":
        return httpx.Response(200, json=[{"replicaID": "rep-1", "replicaName": "tablet-a", "lastSyncDate": 1700000100000}])
    if path == f"{_BASE}/replicas/rep-1":
        return httpx.Response(200, json=_REPLICA_INFO_BODY)
    if path == f"{_BASE}/createReplica":
        return httpx.Response(
            200,
            json={
                "replicaID": "rep-1",
                "replicaName": form["replicaName"],
                "syncModel": form["syncModel"],
                "serverGen": 10,
                "creationDate": 1700000000000,
                "transportType": "esriTransportTypeEmbedded",
                "responseType": "esriReplicaResponseTypeData",
                "layerServerGens": [{"id": 0, "serverGen": 10, "serverSibGen": 0}],
                "layers": [{"id": 0, "serverGen": 10, "features": _INITIAL_FEATURES}],
            },
        )
    if path == f"{_BASE}/extractChanges":
        return httpx.Response(200, json={**_EXTRACT_BODY, "replicaID": form.get("replicaID")})
    if path == f"{_BASE}/synchronizeReplica":
        direction = form.get("syncDirection", "download")
        body = (
            _upload_body(json.loads(form["edits"]))
            if direction == "upload"
            else {**_DOWNLOAD_BODY, "syncDirection": direction}
        )
        return httpx.Response(200, json={**body, "replicaID": form["replicaID"]})
    if path == f"{_BASE}/unRegisterReplica":
        return httpx.Response(200, json={"success": True})
    return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})


def _make_rest_router() -> tuple[list[tuple[str, str, dict[str, str], dict[str, str]]], Any]:
    calls: list[tuple[str, str, dict[str, str], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = _form_dict(request) if request.method == "POST" else dict(request.url.params)
        calls.append((request.method, request.url.path, form, dict(request.headers)))
        return _dispatch_rest(request.url.path, form)

    return calls, handler


def test_sync_create_list_extract_and_pull(tmp_path: Path) -> None:
    calls, handler = _make_rest_router()
    db_path = tmp_path / "offline_pull.sqlite"
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client,
        LocalReplicaStore(db_path) as store,
    ):
        sync = ReplicaSyncClient(base_client, "field_ops")
        created = sync.create_replica(
            CreateReplicaOptions(
                replica_name="tablet-a",
                layers=[0],
                geometry={"xmin": -123, "ymin": 37, "xmax": -122, "ymax": 38},
                geometry_type="esriGeometryEnvelope",
                in_sr=4326,
                replica_sr=4326,
                layer_queries={"0": {"where": "status = 'open'"}},
            ),
            store=store,
        )
        assert created.replica_id == "rep-1"
        assert len(store.list_features("rep-1", 0)) == 2
        assert store.get_feature("rep-1", 0, 1) is not None
        assert sync.list_replicas()[0].replica_id == "rep-1"
        assert sync.get_replica("rep-1").layers[0].where == "1=1"
        assert sync.extract_changes(
            ExtractChangesOptions(replica_id="rep-1", layers=[0], layer_server_gens=[ReplicaLayerServerGen(0, 10)])
        ).server_gen == 12

        pulled = sync.pull_changes("rep-1", store=store)
        assert pulled.server_gen == 12
        assert calls[-1][2]["replicaServerGen"] == "10"
        cached = store.list_features("rep-1", 0)
        assert [feat.object_id for feat in cached] == [1, 3]
        assert cached[0].attributes["name"] == "Hydrant A2"


def test_sync_queue_push_conflicts_persistence_and_unregister(tmp_path: Path) -> None:
    _, handler = _make_rest_router()
    db_path = tmp_path / "offline_push.sqlite"
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client,
        LocalReplicaStore(db_path) as store,
    ):
        sync = ReplicaSyncClient(base_client, "field_ops")
        sync.create_replica(CreateReplicaOptions("tablet-a", layers=[0]), store=store)
        store.queue_edit("rep-1", LocalEditDraft(0, "add", payload={"attributes": {"name": "New Hydrant"}}))
        store.queue_edit(
            "rep-1",
            LocalEditDraft(0, "update", object_id=1, payload={"attributes": {"OBJECTID": 1, "name": "Fixed"}}),
        )
        store.queue_edit("rep-1", LocalEditDraft(0, "delete", object_id=3))
        assert len(store.list_pending_edits("rep-1")) == 3

        pushed = sync.push_edits("rep-1", store=store)
        assert pushed.applied_adds == 1
        (withheld,) = store.list_pending_edits("rep-1")
        assert (withheld.operation, withheld.object_id) == ("update", 1)
        assert withheld.rejection is not None
        assert store.list_conflicts("rep-1", status="open")[0].conflict_id == "conf-1"
        assert store.resolve_conflict("rep-1", LocalConflictResolution(0, 1, "keep_server")) == 1
        assert len(store.list_conflicts("rep-1", status="resolved")) == 1

        with LocalReplicaStore(db_path) as reopened:
            state = reopened.get_replica("rep-1")
            assert state is not None
            # Upload-only sync must preserve download cursors until server deltas are pulled.
            assert state.server_gen == 10
            assert state.layer_server_gens[0] == 10
            assert len(reopened.list_replicas()) == 1

        sync.unregister_replica("rep-1", store=store)
        assert store.get_replica("rep-1") is None


@pytest.mark.parametrize("reply", [{"success": False}, {"success": None}, {"replicaID": "rep-1"}, {}])
def test_an_unregistration_the_server_does_not_confirm_raises_and_keeps_the_local_replica(reply: dict[str, Any]) -> None:
    _, serve = _make_rest_router()

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply) if request.url.path.endswith("/unRegisterReplica") else serve(request)

    async def unregister_async(store: LocalReplicaStore) -> None:
        async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client:
            await AsyncReplicaSyncClient(client, "field_ops").unregister_replica("rep-1", store=store)

    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as client,
        LocalReplicaStore() as store,
    ):
        sync = ReplicaSyncClient(client, "field_ops")
        sync.create_replica(CreateReplicaOptions("tablet-a", layers=[0]), store=store)
        with pytest.raises(HonuaResponseError):
            sync.unregister_replica("rep-1", store=store)
        with pytest.raises(HonuaResponseError):
            asyncio.run(unregister_async(store))
        assert store.get_replica("rep-1") is not None


def test_atomic_initial_snapshot_rollback_and_concurrent_push_preservation() -> None:
    _, handler = _make_rest_router()
    with LocalReplicaStore() as store:
        bad_snapshot = CreateReplicaResult(
            replica_id="rep-atomic",
            replica_name="atomic",
            sync_model="perReplica",
            server_gen=99,
            layers=(
                ReplicaLayerInfo(layer_id=0, server_gen=99, features=({"attributes": {"OBJECTID": 1}},)),
                ReplicaLayerInfo(layer_id=1, server_gen=99, features=({"attributes": {"name": "missing-oid"}},)),
            ),
        )
        with pytest.raises(HonuaReplicaSyncError):
            store.apply_create_replica("field_ops", bad_snapshot, {0: "OBJECTID", 1: "OBJECTID"})
        assert store.get_replica("rep-atomic") is None
        assert store.list_features("rep-atomic", 0) == ()

    async def concurrent_push() -> None:
        with LocalReplicaStore() as store:
            queued_during_upload = False

            def intercept(request: httpx.Request) -> httpx.Response:
                nonlocal queued_during_upload
                if request.url.path.endswith("/synchronizeReplica") and not queued_during_upload:
                    queued_during_upload = True
                    store.queue_edit("rep-1", LocalEditDraft(0, "add", payload={"attributes": {"name": "Concurrent"}}))
                return handler(request)

            async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(intercept)) as client:
                sync = AsyncReplicaSyncClient(client, "field_ops")
                await sync.create_replica(CreateReplicaOptions("tablet-a", layers="0"), store=store)
                store.queue_edit("rep-1", LocalEditDraft(0, "delete", object_id=1))
                await sync.push_edits("rep-1", store=store)
                remaining = store.list_pending_edits("rep-1")
                assert len(remaining) == 1
                assert remaining[0].payload == {"attributes": {"name": "Concurrent"}}

    asyncio.run(concurrent_push())


def test_async_replica_sync_and_idempotency() -> None:
    calls, handler = _make_rest_router()

    async def scenario() -> None:
        async with AsyncHonuaClient("https://example.test", transport=httpx.MockTransport(handler)) as base_client:
            with LocalReplicaStore() as store:
                sync = AsyncReplicaSyncClient(base_client, "field_ops")
                created = await sync.create_replica(CreateReplicaOptions("tablet-a", layers="0"), store=store)
                assert created.replica_id == "rep-1"
                assert len(await sync.list_replicas()) == 1
                assert (await sync.get_replica("rep-1")).replica_id == "rep-1"
                assert (await sync.extract_changes(ExtractChangesOptions(replica_id="rep-1"))).server_gen == 12
                assert (await sync.pull_changes("rep-1", store=store)).server_gen == 12

                pushed = await sync.synchronize(
                    SynchronizeReplicaOptions(
                        replica_id="rep-1",
                        sync_direction="upload",
                        edits=[ReplicaLayerEdits(layer_id=0, adds=[{"attributes": {"name": "X"}}], delete_ids=[3])],
                        edits_upload_id="upload-99",
                        idempotency_key="idem-99",
                    ),
                    store=store,
                )
                assert pushed.applied_adds == 1
                assert calls[-1][2]["editsUploadID"] == "upload-99"
                assert calls[-1][3].get("idempotency-key") == "idem-99"

                store.queue_edit("rep-1", LocalEditDraft(0, "delete", object_id=1))
                assert (await sync.push_edits("rep-1", store=store)).success is True
                assert store.list_pending_edits("rep-1") == ()
                await sync.unregister_replica("rep-1", store=store)
                assert store.get_replica("rep-1") is None

    asyncio.run(scenario())
