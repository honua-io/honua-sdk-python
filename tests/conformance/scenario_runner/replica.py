"""Offline scenarios: download, queue, synchronize and resolve conflicts with the local replica store."""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import grpc
from honua_sdk import HonuaClient, HonuaError
from honua_sdk.errors import HonuaTransportError
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaGrpcSyncOptions,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)

from .environment import ScenarioRun, id_hash, sha256_of
from .sources import EDIT_REQUEST_PATH, open_client, server_rows

LARGEST_DRAIN_COUNT = 5


@dataclass
class LocalReplica:
    """A replica of one layer, registered at the server and stored locally."""

    sync: ReplicaSyncClient
    store: LocalReplicaStore
    replica_id: str
    layer_id: int

    def queue(self, operation: Any, object_id: int | None, attributes: Mapping[str, Any] | None = None, **more: Any) -> None:
        payload = None if attributes is None else {"attributes": dict(attributes), **more}
        self.store.queue_edit(
            self.replica_id,
            LocalEditDraft(layer_id=self.layer_id, operation=operation, object_id=object_id, payload=payload),
        )

    def push(self) -> Any:
        return self.sync.push_edits(self.replica_id, store=self.store)

    def pending_count(self) -> int:
        return len(self.store.list_pending_edits(self.replica_id))

    def local_rows(self) -> list[Any]:
        return list(self.store.list_features(self.replica_id, self.layer_id))


@contextmanager
def downloaded_replica(run: ScenarioRun, layer: str) -> Iterator[LocalReplica]:
    layer_id = run.environment.layer_id(layer)
    with (
        open_client(run, api_key=run.environment.values["apiKey"]) as client,
        LocalReplicaStore(run.work_directory / "replica.db") as store,
    ):
        sync = client.replica_sync(run.environment.service)
        created = sync.create_replica(
            CreateReplicaOptions(replica_name=f"conformance-{uuid.uuid4().hex}", layers=[layer_id]), store
        )
        if created.replica_id is None:
            raise RuntimeError("the server registered no replica")
        yield LocalReplica(sync, store, created.replica_id, layer_id)


def download_ids(run: ScenarioRun, page_size: int) -> list[int]:
    """Download through the replica page stream, the only offline download whose page size a caller can set."""
    environment = run.environment
    layer_id = environment.layer_id("replica")
    with (
        HonuaClient(environment.values["proxyUrl"], api_key=environment.values["apiKey"]) as client,
        LocalReplicaStore(run.work_directory / "replica.db") as store,
        grpc.insecure_channel(environment.grpc_target) as channel,
    ):
        state = client.replica_sync(environment.service).sync_grpc_replica(
            store, channel, ReplicaGrpcSyncOptions(layer_id=layer_id, page_size=page_size)
        )
        return [row.object_id for row in store.list_features(state.replica_id, layer_id)]


def lost_response(run: ScenarioRun, name: str) -> str:
    """Push one queued row while the first reply is lost, and return the outcome a caller learns."""
    with downloaded_replica(run, "replica") as replica:
        attributes = {"globalid": str(uuid.uuid4()), "name": name, "status": "new", "amount": 1}
        replica.queue("add", None, attributes, geometry={"x": -157.9, "y": 21.3})
        run.environment.proxy.clear_log()
        run.environment.proxy.arm("drop-response", match={"method": "POST", "path": EDIT_REQUEST_PATH})
        try:
            return "applied" if replica.push().success else "failed"
        except HonuaTransportError as error:
            run.notes.append(f"{type(error).__name__}: {error}")
            if run.parameters["key"] == "absent":
                return "unknown"
        return "applied" if replica.push().success else "failed"


def drain_two_updates(run: ScenarioRun, object_id: int) -> int:
    with downloaded_replica(run, "editable") as replica:
        for status in ("first", "second"):
            replica.queue("update", object_id, {"objectid": object_id, "status": status})
        run.environment.proxy.arm("respond", match={"method": "POST", "path": EDIT_REQUEST_PATH}, status=503, body="")
        for _ in range(LARGEST_DRAIN_COUNT):
            if not replica.pending_count():
                break
            try:
                replica.push()
            except HonuaError as error:
                run.notes.append(f"{type(error).__name__}: {error}")
        return replica.pending_count()


def drain_with_one_bad_edit(run: ScenarioRun, updated_ids: list[int], deleted_ids: list[int]) -> list[int]:
    """Drain updates and deletes, one of which names a missing row, and return the ids the SDK lists as rejected."""
    with downloaded_replica(run, "editable") as replica:
        for object_id in updated_ids:
            replica.queue("update", object_id, {"objectid": object_id, "status": "queued"})
        for object_id in deleted_ids:
            replica.queue("delete", object_id)
        rejected: set[int] = set()
        for _ in range(LARGEST_DRAIN_COUNT):
            if not replica.pending_count():
                break
            try:
                result = replica.push()
            except HonuaError as error:
                run.notes.append(f"{type(error).__name__}: {error}")
                break
            rejected.update(conflict.object_id for conflict in result.conflicts)
            rejected.update(_failed_ids(result.edit_results))
            if not result.success:
                run.notes.append(f"the push failed and left {replica.pending_count()} edits queued")
                break
        rejected.update(conflict.object_id for conflict in replica.store.list_conflicts(replica.replica_id))
        return sorted(rejected)


def _failed_ids(edit_results: Any) -> Iterator[int]:
    """Object ids of failed rows in the per-layer receipts, which the SDK hands over as the server sent them."""
    for receipt in edit_results:
        for group in ("addResults", "updateResults", "deleteResults"):
            for row in receipt.get(group) or ():
                if not row.get("success"):
                    yield int(row["objectId"])


def _row_text(row: Any) -> str:
    values = row.attributes
    global_id = str(row.global_id or values["globalid"]).strip("{}").lower()
    return f"{row.object_id}|{global_id}|{values['name']}|{values['status']}|{values['amount']}"


def round_trip_with_server_deletes(run: ScenarioRun) -> None:
    with downloaded_replica(run, "replica") as replica:
        ids = [row.object_id for row in replica.local_rows()]
        run.observations.update(downloadedCount=len(ids), downloadedIdsSha256=id_hash(ids))
        run.environment.change_data("server-edit")
        replica.sync.pull_changes(replica.replica_id, replica.store)
        rows = sorted(replica.local_rows(), key=lambda row: row.object_id)
    run.observations.update(
        localCount=len(rows),
        localIdsSha256=id_hash(row.object_id for row in rows),
        localRowsSha256=sha256_of(_row_text(row) for row in rows),
    )


def _synchronize_with_review(replica: LocalReplica) -> Any:
    state = replica.store.get_replica(replica.replica_id)
    edits, edit_ids = replica.store.snapshot_pending_layer_edits(replica.replica_id)
    result = replica.sync.synchronize(
        SynchronizeReplicaOptions(
            replica_id=replica.replica_id,
            sync_direction="bidirectional" if edits else "download",
            edits=edits,
            replica_server_gen=state.server_gen,
            conflict_handling="manualReview",
        ),
        replica.store,
    )
    if result.success and edit_ids:
        replica.store.clear_pending_edits(replica.replica_id, edit_ids)
    return result


def _status_in(details: Mapping[str, Any], *sides: str) -> str:
    """The status of one side of a conflict as the record's free-form details carry it."""
    for side in sides:
        row = details.get(side)
        if isinstance(row, Mapping):
            return str(row.get("attributes", row).get("status"))
    return ""


def conflict(run: ScenarioRun) -> None:
    object_id = 727000001
    with downloaded_replica(run, "replica") as replica:
        replica.queue("update", object_id, {"objectid": object_id, "status": "client-edited"})
        run.environment.change_data("server-edit")
        _synchronize_with_review(replica)
        conflicts = replica.store.list_conflicts(replica.replica_id, status="open")
        run.observations["conflictIds"] = [record.object_id for record in conflicts]
        if conflicts:
            details = conflicts[0].details
            run.notes.append(f"conflict details: {sorted(details)}")
            run.observations["clientStatus"] = _status_in(details, "clientFeature", "clientAttributes", "client")
            run.observations["serverStatus"] = _status_in(details, "serverFeature", "serverAttributes", "server")
            replica.store.resolve_conflict(
                replica.replica_id,
                LocalConflictResolution(
                    layer_id=replica.layer_id, object_id=object_id, resolution=run.parameters["choice"]
                ),
            )
        _synchronize_with_review(replica)
        local = replica.store.get_feature(replica.replica_id, replica.layer_id, object_id)
        run.observations["finalLocalStatus"] = local.attributes["status"] if local else ""
    run.observations["finalServerStatus"] = server_rows(run, "replica", f"objectid = {object_id}")[0]["status"]
