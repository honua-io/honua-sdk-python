"""An offline edit states the coordinate system that its geometry is in."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)


def _client(server: "_ReplicaServer") -> HonuaClient:
    return HonuaClient("https://example.test", transport=httpx.MockTransport(server))


_POINT = {"type": "Point", "coordinates": [1.0, 2.0]}


class _ReplicaServer:
    """A layer in EPSG:2227 whose replicas are in the system that was asked for."""

    def __init__(self, stated: dict[str, Any] | None) -> None:
        layer: dict[str, Any] = {"id": 0, "serverGen": 1, "features": [_replica_row(7, 1.0)]}
        change: dict[str, Any] = {"id": 0, "adds": 1, "updates": 0, "deletes": 0, "addFeatures": [_replica_row(8, 3.0)]}
        if stated is not None:
            layer["spatialReference"] = change["spatialReference"] = stated
        self._replies = {
            "createReplica": {"replicaID": "r1", "replicaName": "r", "serverGen": 1, "creationDate": 1, "layers": [layer]},
            "synchronizeReplica": {
                "success": True, "replicaID": "r1", "syncDirection": "download", "serverGen": 2, "edits": [change],
            },
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        operation = request.url.path.rsplit("/", 1)[-1]
        return httpx.Response(200, json=self._replies.get(operation, {"objectIdField": "OBJECTID"}))


def _replica_row(object_id: int, x: float) -> dict[str, Any]:
    return {"attributes": {"OBJECTID": object_id}, "geometry": {"x": x, "y": 2.0}}


@pytest.mark.parametrize(
    ("replica_sr", "stated", "label"),
    [(3857, {"wkid": 3857}, {"wkid": 3857}), (3857, None, {"wkid": 3857}), (None, None, None)],
)
def test_an_offline_edit_states_the_system_of_the_replica(
    replica_sr: int | None, stated: dict[str, Any] | None, label: dict[str, Any] | None
) -> None:
    with _client(_ReplicaServer(stated)) as client, LocalReplicaStore() as store:
        sync = ReplicaSyncClient(client, "parcels")
        sync.create_replica(CreateReplicaOptions(replica_name="r", layers=[0], replica_sr=replica_sr), store)
        sync.pull_changes("r1", store=store)
        for feature in store.list_features("r1", 0):
            store.queue_edit("r1", LocalEditDraft(0, "update", feature.object_id, {"geometry": feature.geometry}))
        store.queue_edit("r1", LocalEditDraft(0, "update", 7, {"geometry": {"x": 5.0, "y": 6.0}}))
        store.queue_edit("r1", LocalEditDraft(0, "add", -1, {"geometry": {"x": 5.0, "y": 6.0}}))
        store.queue_edit("r1", LocalEditDraft(0, "add", -2, {"geometry": _POINT}))
        requests = store.build_pending_layer_edits("r1")

    geometries = [feature["geometry"] for sent in requests for feature in (*sent.adds, *sent.updates)]
    labels = [geometry.get("spatialReference") for geometry in geometries]
    assert sorted(labels, key=str) == sorted([label] * 4 + [{"wkid": 4326}], key=str)


def test_an_offline_geometry_that_cannot_be_sent_is_refused_when_it_is_queued() -> None:
    with _client(_ReplicaServer(None)) as client, LocalReplicaStore() as store:
        ReplicaSyncClient(client, "parcels").create_replica(CreateReplicaOptions(replica_name="r", layers=[0]), store)
        with pytest.raises(HonuaReplicaSyncError, match="cannot be sent"):
            store.queue_edit("r1", LocalEditDraft(0, "add", -1, {"geometry": {"latitude": 1.0}}))


def test_a_store_that_did_not_record_the_system_refuses_unlocated_geometries(tmp_path: Path) -> None:
    path = tmp_path / "replica.sqlite"
    with _client(_ReplicaServer(None)) as client, LocalReplicaStore(path) as store:
        ReplicaSyncClient(client, "parcels").create_replica(CreateReplicaOptions(replica_name="r", layers=[0]), store)
        store.queue_edit("r1", LocalEditDraft(0, "add", -1, {"geometry": {"x": 5.0, "y": 6.0}}))
        store.queue_edit("r1", LocalEditDraft(0, "update", -1, {"attributes": {"name": "a"}}))
        store.queue_edit("r1", LocalEditDraft(0, "update", 7, {"attributes": {"name": "b"}}))
        store.queue_edit("r1", LocalEditDraft(0, "update", 7, {"geometry": {"x": 5.0, "y": 6.0}}))
        store.queue_edit("r1", LocalEditDraft(0, "delete", 7))
    with sqlite3.connect(path) as earlier_release:
        earlier_release.execute("ALTER TABLE replicas DROP COLUMN replica_sr")

    located = {"x": 5.0, "y": 6.0, "spatialReference": {"wkid": 3857}}
    with LocalReplicaStore(path) as store:
        with pytest.raises(HonuaReplicaSyncError, match="unknown"):
            store.queue_edit("r1", LocalEditDraft(0, "update", 7, {"geometry": {"x": 5.0, "y": 6.0}}))
        store.queue_edit("r1", LocalEditDraft(0, "add", -2, {"geometry": located}))
        (request,) = store.build_pending_layer_edits("r1")
    assert [add["geometry"] for add in request.adds] == [located]
    assert [update["attributes"] for update in request.updates] == [{"name": "b", "OBJECTID": 7}]
    assert not request.delete_ids
