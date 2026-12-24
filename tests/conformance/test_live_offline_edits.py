"""An offline edit against a running server: no change of another user is overwritten unseen."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

import pytest

from honua_sdk import HonuaClient
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaSyncClient,
)
from live_layers import GEOSERVICES, SCRATCH_LAYER, ask_server, client_options, open_layer
from scripts._conformance import ConformanceTarget

pytestmark = [pytest.mark.integration, pytest.mark.conformance]

LAYER = SCRATCH_LAYER.index


@dataclass(frozen=True, slots=True)
class OfflineRow:
    """One row of the scratch layer, at the server and in a replica of the layer."""

    target: ConformanceTarget
    layer: Any
    sync: ReplicaSyncClient
    store: LocalReplicaStore
    replica_id: str
    object_id: int

    def rename_at_the_server(self, name: str) -> None:
        change = {"attributes": {"objectid": self.object_id, "name": name}}
        assert self.layer.apply_edits(updates=[change]).all_succeeded

    def queue(self, payload: dict[str, Any]) -> None:
        self.store.queue_edit(self.replica_id, LocalEditDraft(LAYER, "update", self.object_id, payload))

    def push(self) -> Any:
        return self.sync.push_edits(self.replica_id, store=self.store, conflict_handling="manualReview")

    def pull(self) -> None:
        self.sync.pull_changes(self.replica_id, self.store)

    def at_the_server(self) -> dict[str, Any]:
        """Read the row without the SDK."""
        params = {"where": f"objectid = {self.object_id}", "outFields": "*", "returnGeometry": "true"}
        (row,) = ask_server(self.target, SCRATCH_LAYER, params)["features"]
        return dict(row)


@pytest.fixture
def row(conformance_target: ConformanceTarget) -> Iterator[OfflineRow]:
    name = f"sdk-offline-{uuid.uuid4().hex}"
    add = {"attributes": {"name": name, "status": "active"}, "geometry": {"x": 1.0, "y": 2.0}}
    with (
        HonuaClient(conformance_target.base_url, **client_options(conformance_target)) as client,
        LocalReplicaStore() as store,
    ):
        layer = open_layer(client, GEOSERVICES, SCRATCH_LAYER)
        object_id = int(layer.apply_edits(adds=[add]).add_results[0].object_id)
        sync = client.replica_sync(SCRATCH_LAYER.service_id)
        replica_id = str(sync.create_replica(CreateReplicaOptions(name, layers=[LAYER]), store).replica_id)
        try:
            yield OfflineRow(conformance_target, layer, sync, store, replica_id, object_id)
        finally:
            sync.unregister_replica(replica_id)
            layer.apply_edits(deletes=[object_id])


def test_a_pull_before_the_push_does_not_hide_the_change_of_another_user(row: OfflineRow) -> None:
    row.queue({"attributes": {"name": "edited offline"}})
    row.rename_at_the_server("edited at the server")

    row.pull()
    row.push()

    assert row.at_the_server()["attributes"]["name"] == "edited at the server"
    (conflict,) = row.store.list_conflicts(row.replica_id, status="open")
    assert conflict.server_feature is not None
    assert conflict.server_feature["attributes"]["name"] == "edited at the server"

    row.store.resolve_conflict(row.replica_id, LocalConflictResolution(LAYER, row.object_id, "keep_client"))

    assert row.push().success
    assert row.at_the_server()["attributes"]["name"] == "edited offline"
