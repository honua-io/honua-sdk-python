"""Tests for gRPC DownloadReplicaPage codec, resumable sync, and replica validation errors."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from honua_sdk import AsyncHonuaClient, HonuaClient
from honua_sdk.errors import HonuaHttpError, HonuaIncompleteResultError
from honua_sdk.grpc._generated.geospatial.v1 import common_pb2, spatial_types_pb2
from honua_sdk.protocols._replica_grpc_codec import (
    _encode_bytes_field,
    _encode_tag,
    _encode_varint,
    decode_download_replica_page_response,
    encode_download_replica_page_request,
)
from honua_sdk.protocols.replica_sync import (
    GRPC_DOWNLOAD_REPLICA_PAGE_METHOD,
    AsyncReplicaSyncClient,
    CreateReplicaOptions,
    HonuaReplicaSyncError,
    LocalEditDraft,
    LocalReplicaState,
    LocalReplicaStore,
    ReplicaConflictRecord,
    ReplicaGrpcOptions,
    ReplicaGrpcSyncOptions,
    ReplicaPageRequest,
    ReplicaSyncClient,
    SynchronizeReplicaOptions,
)


@dataclass(frozen=True)
class _WirePageSpec:
    features: list[tuple[int, str, tuple[float, float] | None]]
    deleted_ids: list[int] | None = None
    next_page_token: str | None = None
    checkpoint: str | None = None
    wkid: int | None = 4326
    unpacked_deletes: bool = False


def _build_proto_feature(oid: int, name: str, point: tuple[float, float] | None) -> bytes:
    feat = spatial_types_pb2.Feature(id=oid)
    feat.attributes["name"].string_value = name
    feat.attributes["GlobalID"].string_value = f"gid-{oid}"
    feat.attributes["raw_blob"].bytes_value = b"\x00\x01\xfe"
    if point is not None:
        feat.geometry.point.x = point[0]
        feat.geometry.point.y = point[1]
    return feat.SerializeToString()


def _build_wire_replica_page(spec: _WirePageSpec) -> bytes:
    parts = [_encode_bytes_field(1, _build_proto_feature(oid, name, pt)) for oid, name, pt in spec.features]
    if spec.deleted_ids:
        if spec.unpacked_deletes:
            parts.extend(_encode_tag(2, 0) + _encode_varint(did) for did in spec.deleted_ids)
        else:
            parts.append(_encode_bytes_field(2, b"".join(_encode_varint(did) for did in spec.deleted_ids)))
    if spec.next_page_token is not None:
        parts.append(_encode_bytes_field(3, spec.next_page_token.encode("utf-8")))
    if spec.checkpoint is not None:
        parts.append(_encode_bytes_field(4, spec.checkpoint.encode("utf-8")))
    if spec.wkid is not None:
        sr = common_pb2.SpatialReference(wkid=spec.wkid, latest_wkid=spec.wkid)
        parts.append(_encode_bytes_field(5, sr.SerializeToString()))
    return b"".join(parts)


class _FakeSyncGrpcChannel:
    def __init__(self, pages: list[bytes]) -> None:
        self._pages = list(pages)
        self.requests: list[bytes] = []
        self.method_names: list[str] = []

    def unary_unary(self, method: str, request_serializer: Any, response_deserializer: Any) -> Any:
        self.method_names.append(method)

        def call(request: Any, **kwargs: Any) -> Any:
            self.requests.append(request_serializer(request))
            return response_deserializer(self._pages.pop(0))

        return call


class _FakeAsyncGrpcChannel:
    def __init__(self, pages: list[bytes]) -> None:
        self._pages = list(pages)
        self.requests: list[bytes] = []

    def unary_unary(self, method: str, request_serializer: Any, response_deserializer: Any) -> Any:
        async def call(request: Any, **kwargs: Any) -> Any:
            self.requests.append(request_serializer(request))
            return response_deserializer(self._pages.pop(0))

        return call


def test_grpc_download_replica_page_with_geometry_and_resume() -> None:
    page1 = _build_wire_replica_page(
        _WirePageSpec(features=[(1, "Alpha", (-157.85, 21.31))], next_page_token="tok-page-2")
    )
    page2 = _build_wire_replica_page(
        _WirePageSpec(
            features=[(2, "Beta", (-157.90, 21.35))],
            deleted_ids=[99],
            checkpoint="chk-gen-42",
            unpacked_deletes=True,
        )
    )
    delta = _build_wire_replica_page(
        _WirePageSpec(features=[(3, "Gamma", None)], deleted_ids=[1], checkpoint="chk-gen-45")
    )
    channel = _FakeSyncGrpcChannel([page1, page2, delta])
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as base_client,
        LocalReplicaStore() as store,
    ):
        sync = ReplicaSyncClient(base_client, "field_ops")
        state = sync.sync_grpc_replica(
            store,
            channel,
            ReplicaGrpcSyncOptions(
                layer_id=0,
                page_size=50,
                grpc_options=ReplicaGrpcOptions(metadata=[("x-api-key", "k")], timeout=5.0),
            ),
        )
        assert channel.method_names == [GRPC_DOWNLOAD_REPLICA_PAGE_METHOD, GRPC_DOWNLOAD_REPLICA_PAGE_METHOD]
        assert state.checkpoint == "chk-gen-42"
        assert state.page_token is None
        feat1 = store.get_feature(state.replica_id, 0, 1)
        assert feat1 is not None
        assert feat1.attributes["raw_blob"] == b"\x00\x01\xfe"
        assert feat1.geometry is not None
        assert feat1.geometry["x"] == pytest.approx(-157.85)
        assert feat1.geometry["y"] == pytest.approx(21.31)

        state2 = sync.sync_grpc_replica(store, channel, ReplicaGrpcSyncOptions(layer_id=0, page_size=50))
        assert state2.checkpoint == "chk-gen-45"
        assert [f.object_id for f in store.list_features(state2.replica_id, 0)] == [2, 3]


def test_grpc_replica_sync_raises_when_the_server_repeats_a_page_token() -> None:
    page = _build_wire_replica_page(_WirePageSpec(features=[(1, "Alpha", None)], next_page_token="tok-page-2"))
    channel = _FakeSyncGrpcChannel([page, page, page])
    with (
        HonuaClient("https://example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200))) as client,
        LocalReplicaStore() as store,
        pytest.raises(HonuaIncompleteResultError),
    ):
        ReplicaSyncClient(client, "field_ops").sync_grpc_replica(store, channel, ReplicaGrpcSyncOptions(layer_id=0))

    assert len(channel.requests) == 2


def test_grpc_replica_store_namespaces_by_server_origin() -> None:
    page_a = _build_wire_replica_page(_WirePageSpec(features=[(1, "ServerA", None)], checkpoint="chk-a"))
    page_b = _build_wire_replica_page(_WirePageSpec(features=[(2, "ServerB", None)], checkpoint="chk-b"))
    transport = httpx.MockTransport(lambda _: httpx.Response(200))
    with (
        HonuaClient("https://alpha.example.test", transport=transport) as client_a,
        HonuaClient("https://beta.example.test", transport=transport) as client_b,
        LocalReplicaStore() as store,
    ):
        state_a = ReplicaSyncClient(client_a, "field_ops").sync_grpc_replica(
            store, _FakeSyncGrpcChannel([page_a]), ReplicaGrpcSyncOptions(layer_id=0)
        )
        state_b = ReplicaSyncClient(client_b, "field_ops").sync_grpc_replica(
            store, _FakeSyncGrpcChannel([page_b]), ReplicaGrpcSyncOptions(layer_id=0)
        )
        assert state_a.replica_id != state_b.replica_id
        assert [f.object_id for f in store.list_features(state_a.replica_id, 0)] == [1]
        assert [f.object_id for f in store.list_features(state_b.replica_id, 0)] == [2]


def test_async_grpc_download_replica_page() -> None:
    page = _build_wire_replica_page(
        _WirePageSpec(features=[(7, "Delta", (-122.4, 37.7))], deleted_ids=[5], checkpoint="chk-7")
    )
    channel = _FakeAsyncGrpcChannel([page])

    async def scenario() -> None:
        async with AsyncHonuaClient(
            "https://example.test", transport=httpx.MockTransport(lambda _: httpx.Response(200))
        ) as base_client:
            with LocalReplicaStore() as store:
                sync = AsyncReplicaSyncClient(base_client, "field_ops")
                state = await sync.sync_grpc_replica(store, channel, ReplicaGrpcSyncOptions(layer_id=2))
                assert state.checkpoint == "chk-7"
                feat = store.get_feature(state.replica_id, 2, 7)
                assert feat is not None
                assert feat.attributes["name"] == "Delta"
                assert feat.geometry is not None
                assert feat.geometry["x"] == pytest.approx(-122.4)

    asyncio.run(scenario())


def test_grpc_request_and_unknown_field_codec() -> None:
    req_bytes = encode_download_replica_page_request(
        ReplicaPageRequest(service_id="svc", layer_id=1, checkpoint="c1", page_size=25)
    )
    assert b"svc" in req_bytes
    assert b"c1" in req_bytes

    raw_with_unknown = _encode_tag(99, 0) + _encode_varint(123) + _build_wire_replica_page(
        _WirePageSpec(features=[], checkpoint="chk-ok", wkid=None)
    )
    decoded = decode_download_replica_page_response(raw_with_unknown)
    assert decoded.checkpoint == "chk-ok"
    assert decoded.is_complete is True

    for bad_request in (
        ReplicaPageRequest(service_id="svc", layer_id=0, checkpoint="c", page_token="p"),
        ReplicaPageRequest(service_id="svc", layer_id=0, page_size=501),
        ReplicaPageRequest(service_id=" ", layer_id=0),
        ReplicaPageRequest(service_id="svc", layer_id=-1),
    ):
        with pytest.raises(HonuaReplicaSyncError):
            encode_download_replica_page_request(bad_request)


def test_replica_client_and_store_validation_errors() -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(501, json={"error": {"message": "unsupported"}}))
    with HonuaClient("https://example.test", transport=transport) as base_client, LocalReplicaStore() as store:
        with pytest.raises(HonuaReplicaSyncError):
            ReplicaSyncClient(base_client, "   ")

        sync = ReplicaSyncClient(base_client, "field_ops")
        with pytest.raises(HonuaReplicaSyncError):
            sync.create_replica(CreateReplicaOptions(" "))
        with pytest.raises(HonuaReplicaSyncError):
            sync.create_replica(CreateReplicaOptions("r", sync_model="bad"))  # type: ignore[arg-type]
        with pytest.raises(HonuaReplicaSyncError):
            sync.synchronize(SynchronizeReplicaOptions("rep-1", sync_direction="bad"))  # type: ignore[arg-type]
        with pytest.raises(HonuaReplicaSyncError):
            sync.synchronize(SynchronizeReplicaOptions("rep-1", conflict_handling="bad"))  # type: ignore[arg-type]
        with pytest.raises(HonuaReplicaSyncError):
            sync.synchronize(SynchronizeReplicaOptions("rep-1", replica_server_gen=-1))
        with pytest.raises(HonuaReplicaSyncError):
            sync.push_edits("rep-1")
        with pytest.raises(HonuaReplicaSyncError):
            sync.download_replica_page(ReplicaPageRequest("svc", 0), grpc_channel=object())
        with pytest.raises(HonuaHttpError) as exc_info:
            sync.unregister_replica("rep-1")
        assert exc_info.value.status_code == 501

        with pytest.raises(HonuaReplicaSyncError):
            store.queue_edit("rep-1", LocalEditDraft(0, "invalid"))  # type: ignore[arg-type]
        with pytest.raises(HonuaReplicaSyncError, match="not known"):
            store.upsert_features("rep-1", 0, [{"attributes": {"OBJECTID": 1}}])
        store.set_object_id_fields("rep-1", {0: "OBJECTID"})
        with pytest.raises(HonuaReplicaSyncError, match="OBJECTID"):
            store.upsert_features("rep-1", 0, [{"attributes": {"name": "no-id"}}])
        store.save_replica(LocalReplicaState(replica_id="r2", service_id="s", replica_name="n"))
        store.clear_pending_edits("r2", [1, 2])
        store.record_conflicts("r2", [ReplicaConflictRecord(0, 1, "attribute")])
        assert len(store.list_conflicts("r2")) == 1
