"""Tests for REST ReplicaSyncClient, AsyncReplicaSyncClient, and LocalReplicaStore."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.protocols.replica_sync import (
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    ExtractChangesOptions,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaLayerEdits,
    ReplicaLayerServerGen,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)


def _form_dict(request: httpx.Request) -> dict[str, str]:
    parsed = parse_qs(request.content.decode("utf-8"), keep_blank_values=True)
    return {k: v[0] for k, v in parsed.items()}


def _make_rest_router() -> tuple[list[tuple[str, str, dict[str, str], dict[str, str]]], Any]:
    calls: list[tuple[str, str, dict[str, str], dict[str, str]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = _form_dict(request) if request.method == "POST" else dict(request.url.params)
        calls.append((request.method, path, form, dict(request.headers)))
        base = "/rest/services/field_ops/FeatureServer"

        if path == f"{base}/replicas":
            return httpx.Response(
                200,
                json=[{"replicaID": "rep-1", "replicaName": "tablet-a", "lastSyncDate": 1700000100000}],
            )
        if path == f"{base}/replicas/rep-1":
            return httpx.Response(
                200,
                json={
                    "replicaID": "rep-1",
                    "replicaName": "tablet-a",
                    "syncModel": "perReplica",
                    "replicaServerGen": 10,
                    "layerServerGens": [{"id": 0, "serverGen": 10, "serverSibGen": 0}],
                    "creationDate": 1700000000000,
                    "lastSyncDate": 1700000100000,
                    "layers": [{"id": 0, "queryOption": "all", "useGeometry": True, "where": "1=1"}],
                },
            )
        if path == f"{base}/createReplica":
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
                    "layers": [
                        {
                            "id": 0,
                            "serverGen": 10,
                            "features": [
                                {
                                    "attributes": {"OBJECTID": 1, "GlobalID": "g-1", "name": "Hydrant A"},
                                    "geometry": {"x": -122.4, "y": 37.7},
                                },
                                {
                                    "attributes": {"OBJECTID": 2, "GlobalID": "g-2", "name": "Hydrant B"},
                                    "geometry": {"x": -122.5, "y": 37.8},
                                },
                            ],
                        }
                    ],
                },
            )
        if path == f"{base}/extractChanges":
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "replicaID": form.get("replicaID"),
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
                },
            )
        if path == f"{base}/synchronizeReplica":
            direction = form.get("syncDirection", "download")
            if direction == "upload":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "replicaID": form["replicaID"],
                        "syncDirection": "upload",
                        "serverGen": 15,
                        "layerServerGens": [{"id": 0, "serverGen": 15, "serverSibGen": 0}],
                        "appliedAdds": 1,
                        "appliedUpdates": 1,
                        "appliedDeletes": 1,
                        "conflicts": [
                            {
                                "layerId": 0,
                                "objectId": 1,
                                "conflictType": 1,
                                "applied": False,
                                "editIndex": 0,
                                "conflictId": "conf-1",
                            }
                        ],
                    },
                )
            return httpx.Response(
                200,
                json={
                    "success": True,
                    "replicaID": form["replicaID"],
                    "syncDirection": direction,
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
                },
            )
        if path == f"{base}/unRegisterReplica":
            return httpx.Response(200, json={"success": True})
        return httpx.Response(404, json={"error": {"code": 404, "message": "not found"}})

    return calls, handler


def test_sync_replica_lifecycle_with_sqlite_store(tmp_path: Path) -> None:
    calls, handler = _make_rest_router()
    db_path = tmp_path / "offline_replica.sqlite"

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
        assert created.server_gen == 10
        assert len(store.list_features("rep-1", 0)) == 2
        assert store.get_feature("rep-1", 0, 1) is not None

        summaries = sync.list_replicas()
        assert len(summaries) == 1
        assert summaries[0].replica_id == "rep-1"

        info = sync.get_replica("rep-1")
        assert info.replica_server_gen == 10
        assert info.layers[0].where == "1=1"

        extracted = sync.extract_changes(
            ExtractChangesOptions(
                replica_id="rep-1",
                layers=[0],
                layer_server_gens=[ReplicaLayerServerGen(0, 10)],
            )
        )
        assert extracted.success is True
        assert extracted.server_gen == 12

        pulled = sync.pull_changes("rep-1", store=store)
        assert pulled.server_gen == 12
        assert calls[-1][2]["replicaServerGen"] == "10"
        cached = store.list_features("rep-1", 0)
        assert [feat.object_id for feat in cached] == [1, 3]
        assert cached[0].attributes["name"] == "Hydrant A2"

        store.queue_edit("rep-1", LocalEditDraft(0, "add", payload={"attributes": {"name": "New Hydrant"}}))
        store.queue_edit(
            "rep-1",
            LocalEditDraft(0, "update", object_id=1, payload={"attributes": {"OBJECTID": 1, "name": "Fixed"}}),
        )
        store.queue_edit("rep-1", LocalEditDraft(0, "delete", object_id=3))
        assert len(store.list_pending_edits("rep-1")) == 3

        pushed = sync.push_edits("rep-1", store=store)
        assert pushed.applied_adds == 1
        assert len(store.list_pending_edits("rep-1")) == 0
        conflicts = store.list_conflicts("rep-1", status="open")
        assert len(conflicts) == 1
        assert conflicts[0].conflict_id == "conf-1"
        assert store.resolve_conflict("rep-1", LocalConflictResolution(0, 1, "keep_server")) == 1
        assert len(store.list_conflicts("rep-1", status="resolved")) == 1
        assert len(store.list_conflicts("rep-1")) == 1

        with LocalReplicaStore(db_path) as reopened:
            state = reopened.get_replica("rep-1")
            assert state is not None
            assert state.server_gen == 15
            assert state.layer_server_gens[0] == 15
            assert len(reopened.list_replicas()) == 1

        assert sync.unregister_replica("rep-1", store=store) is True
        assert store.get_replica("rep-1") is None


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
                pulled = await sync.pull_changes("rep-1", store=store)
                assert pulled.server_gen == 12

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
                pushed_q = await sync.push_edits("rep-1", store=store)
                assert pushed_q.success is True
                assert store.list_pending_edits("rep-1") == ()
                assert await sync.unregister_replica("rep-1", store=store) is True

    asyncio.run(scenario())
