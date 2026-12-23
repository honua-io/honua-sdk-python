"""Runnable offline walkthrough of Replica Sync (REST + gRPC + SQLite ``LocalReplicaStore``).

Uses ``httpx.MockTransport``, an in-memory SQLite ``LocalReplicaStore``, and a fake
gRPC channel implementing ``DownloadReplicaPage`` so the entire offline lifecycle runs
with zero external server dependencies.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
from typing import Any

import httpx

_REPO_ROOT = Path(__file__).resolve().parents[1]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from examples._mock_helpers import not_found_response, parse_form_body
from honua_sdk import HonuaClient
from honua_sdk.grpc._generated.geospatial.v1 import common_pb2, spatial_types_pb2
from honua_sdk.protocols._replica_grpc_codec import _encode_bytes_field, _encode_varint
from honua_sdk.protocols.replica_sync import (
    CreateReplicaOptions,
    LocalConflictResolution,
    LocalEditDraft,
    LocalReplicaStore,
    ReplicaGrpcSyncOptions,
    ReplicaSyncClient,
)

_BASE = "/rest/services/field_ops/FeatureServer"

_INITIAL_FEATURES = [
    {"attributes": {"OBJECTID": 1, "GlobalID": "g-1", "name": "Hydrant A"}, "geometry": {"x": -157.85, "y": 21.31}},
    {"attributes": {"OBJECTID": 2, "GlobalID": "g-2", "name": "Hydrant B"}, "geometry": {"x": -157.86, "y": 21.32}},
]


@dataclass(frozen=True)
class OfflineReplicaSummary:
    """Structured receipt produced by :func:`run_example`."""

    replica_id: str
    initial_feature_count: int
    open_conflicts_before_resolution: int
    open_conflicts_after_resolution: int
    post_pull_feature_count: int
    grpc_checkpoint: str | None
    grpc_feature_count: int


_UPLOAD_RESPONSE: dict[str, Any] = {
    "success": True,
    "syncDirection": "upload",
    "serverGen": 11,
    "appliedUpdates": 1,
    "conflicts": [{"layerId": 0, "objectId": 1, "conflictType": 1, "applied": False, "conflictId": "c-1"}],
}

_DOWNLOAD_RESPONSE: dict[str, Any] = {
    "success": True,
    "syncDirection": "download",
    "serverGen": 12,
    "layerServerGens": [{"id": 0, "serverGen": 12, "serverSibGen": 0}],
    "edits": [
        {
            "id": 0,
            "adds": 1,
            "updates": 0,
            "deletes": 0,
            "addFeatures": [{"attributes": {"OBJECTID": 3, "name": "Hydrant C"}}],
        }
    ],
}


def _dispatch_rest(path: str, form: dict[str, str]) -> httpx.Response:
    if path == f"{_BASE}/0":
        return httpx.Response(200, json={"id": 0, "objectIdField": "OBJECTID"})
    if path == f"{_BASE}/createReplica":
        return httpx.Response(
            200,
            json={
                "replicaID": "rep-field-1",
                "replicaName": form["replicaName"],
                "syncModel": form["syncModel"],
                "serverGen": 10,
                "layerServerGens": [{"id": 0, "serverGen": 10, "serverSibGen": 0}],
                "layers": [{"id": 0, "serverGen": 10, "features": _INITIAL_FEATURES}],
            },
        )
    if path == f"{_BASE}/synchronizeReplica":
        body = _UPLOAD_RESPONSE if form.get("syncDirection") == "upload" else _DOWNLOAD_RESPONSE
        return httpx.Response(200, json={**body, "replicaID": form["replicaID"]})
    if path == f"{_BASE}/unRegisterReplica":
        return httpx.Response(200, json={"success": True})
    return not_found_response(path)


def build_mock_transport() -> httpx.MockTransport:
    """Build an ``httpx.MockTransport`` serving FeatureServer replica endpoints."""

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_form_body(request) if request.method == "POST" else dict(request.url.params)
        return _dispatch_rest(request.url.path, form)

    return httpx.MockTransport(handler)


def _encode_proto_feature(object_id: int, name: str, coords: tuple[float, float]) -> bytes:
    feature = spatial_types_pb2.Feature(id=object_id)
    feature.attributes["name"].string_value = name
    feature.attributes["GlobalID"].string_value = f"gid-{object_id}"
    feature.geometry.point.x = coords[0]
    feature.geometry.point.y = coords[1]
    return bytes(feature.SerializeToString())


def _encode_replica_page(
    features: list[tuple[int, str, tuple[float, float]]],
    next_token: str | None = None,
    checkpoint: str | None = None,
) -> bytes:
    parts = [_encode_bytes_field(1, _encode_proto_feature(oid, name, pt)) for oid, name, pt in features]
    if next_token is not None:
        parts.append(_encode_bytes_field(3, next_token.encode("utf-8")))
    if checkpoint is not None:
        parts.append(_encode_bytes_field(4, checkpoint.encode("utf-8")))
    sr = common_pb2.SpatialReference(wkid=4326, latest_wkid=4326)
    parts.append(_encode_bytes_field(5, sr.SerializeToString()))
    return b"".join(parts)


def _encode_delta_page(deleted_ids: list[int], checkpoint: str) -> bytes:
    packed_deletes = b"".join(_encode_varint(oid) for oid in deleted_ids)
    return _encode_bytes_field(2, packed_deletes) + _encode_bytes_field(4, checkpoint.encode("utf-8"))


class _MockGrpcChannel:
    """In-memory gRPC channel returning scripted ``DownloadReplicaPage`` payloads."""

    def __init__(self, pages: list[bytes]) -> None:
        self._pages = list(pages)

    def unary_unary(self, method: str, request_serializer: Any, response_deserializer: Any) -> Any:
        del method

        def call(request: Any, **kwargs: Any) -> Any:
            del kwargs
            request_serializer(request)
            return response_deserializer(self._pages.pop(0))

        return call


def _build_mock_grpc_channel() -> _MockGrpcChannel:
    page_1 = _encode_replica_page([(10, "Valve North", (-157.85, 21.31))], next_token="page-2")
    page_2 = _encode_replica_page([(11, "Valve South", (-157.82, 21.28))], checkpoint="chk-gen-10")
    delta_page = _encode_delta_page([10], checkpoint="chk-gen-11")
    return _MockGrpcChannel([page_1, page_2, delta_page])


def _run_rest_lifecycle(sync: ReplicaSyncClient, store: LocalReplicaStore) -> tuple[str, int, int, int, int]:
    created = sync.create_replica(CreateReplicaOptions(replica_name="tablet-1", layers=[0]), store=store)
    replica_id = created.replica_id or "rep-field-1"
    initial_count = len(store.list_features(replica_id, 0))

    store.queue_edit(
        replica_id,
        LocalEditDraft(layer_id=0, operation="update", object_id=1, payload={"attributes": {"OBJECTID": 1, "name": "A2"}}),
    )
    sync.push_edits(replica_id, store=store)
    open_before = len(store.list_conflicts(replica_id, status="open"))
    for conflict in store.list_conflicts(replica_id, status="open"):
        store.resolve_conflict(
            replica_id,
            LocalConflictResolution(layer_id=conflict.layer_id, object_id=conflict.object_id, resolution="keep_server"),
        )
    open_after = len(store.list_conflicts(replica_id, status="open"))
    store.clear_pending_edits(
        replica_id, [edit.edit_id for edit in store.list_pending_edits(replica_id) if edit.rejection is not None]
    )

    sync.pull_changes(replica_id, store=store)
    post_pull_count = len(store.list_features(replica_id, 0))
    sync.unregister_replica(replica_id, store=store)
    return replica_id, initial_count, open_before, open_after, post_pull_count


def run_example(transport: httpx.BaseTransport | None = None) -> OfflineReplicaSummary:
    """Execute REST replica sync, offline edit/conflict handling, and gRPC paged sync."""
    active_transport = transport or build_mock_transport()
    grpc_channel = _build_mock_grpc_channel()
    with (
        HonuaClient("https://demo.honua.example", transport=active_transport) as client,
        LocalReplicaStore(":memory:") as store,
    ):
        sync = ReplicaSyncClient(client, "field_ops")
        replica_id, initial_count, open_before, open_after, post_pull_count = _run_rest_lifecycle(sync, store)

        sync.sync_grpc_replica(store, grpc_channel, ReplicaGrpcSyncOptions(layer_id=0, page_size=50))
        final_state = sync.sync_grpc_replica(store, grpc_channel, ReplicaGrpcSyncOptions(layer_id=0, page_size=50))
        grpc_count = len(store.list_features(final_state.replica_id, 0))

    return OfflineReplicaSummary(
        replica_id=replica_id,
        initial_feature_count=initial_count,
        open_conflicts_before_resolution=open_before,
        open_conflicts_after_resolution=open_after,
        post_pull_feature_count=post_pull_count,
        grpc_checkpoint=final_state.checkpoint,
        grpc_feature_count=grpc_count,
    )


def format_summary(summary: OfflineReplicaSummary) -> str:
    """Format an :class:`OfflineReplicaSummary` for terminal output."""
    return "\n".join(
        [
            f"REST replica: {summary.replica_id} (initial features: {summary.initial_feature_count})",
            f"Conflicts open before/after resolution: {summary.open_conflicts_before_resolution} -> {summary.open_conflicts_after_resolution}",
            f"Features after pull_changes: {summary.post_pull_feature_count}",
            f"gRPC replica checkpoint: {summary.grpc_checkpoint} (cached features: {summary.grpc_feature_count})",
        ]
    )


def main() -> int:
    """Run the offline replica sync example."""
    print(format_summary(run_example()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
