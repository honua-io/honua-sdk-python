"""Protobuf wire codec for gRPC ``geospatial.v1.FeatureService/DownloadReplicaPage``."""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass, replace
from typing import Any

from honua_sdk._page_walk import Continuation, PageReading

from ._replica_sync_models import (
    GRPC_DOWNLOAD_REPLICA_PAGE_METHOD,
    MAX_GRPC_REPLICA_PAGE_SIZE,
    HonuaReplicaSyncError,
    LocalReplicaState,
    ReplicaGrpcOptions,
    ReplicaGrpcSyncOptions,
    ReplicaPageFeature,
    ReplicaPageRequest,
    ReplicaPageResponse,
)

_WIRE_VARINT = 0
_WIRE_FIXED64 = 1
_WIRE_LENGTH_DELIMITED = 2
_WIRE_FIXED32 = 5
_VARINT_CONTINUATION = 0x80
_VARINT_MASK = 0x7F
_VARINT_SHIFT_STEP = 7
_MAX_VARINT_BITS = 64
_SIGNED_64_LIMIT = 1 << 63
_UINT64_MOD = 1 << 64
_FIELD_UPSERTS = 1
_FIELD_DELETED_IDS = 2
_FIELD_NEXT_PAGE_TOKEN = 3
_FIELD_CHECKPOINT = 4
_FIELD_SPATIAL_REFERENCE = 5
_FIXED64_SIZE = 8
_FIXED32_SIZE = 4
#: The server's answers to a stored position that has expired or that it cannot continue from.
_LOST_POSITION_ANSWERS = {
    "FAILED_PRECONDITION": "reinitialize the replica",
    "INVALID_ARGUMENT": "invalid or expired replica page token",
}


def _encode_varint(value: int) -> bytes:
    if value < 0:
        value += _UINT64_MOD
    out = bytearray()
    while True:
        chunk = value & _VARINT_MASK
        value >>= _VARINT_SHIFT_STEP
        if value:
            out.append(chunk | _VARINT_CONTINUATION)
        else:
            out.append(chunk)
            break
    return bytes(out)


def _encode_tag(field_number: int, wire_type: int) -> bytes:
    return _encode_varint((field_number << 3) | wire_type)


def _encode_bytes_field(field_number: int, raw: bytes) -> bytes:
    return _encode_tag(field_number, _WIRE_LENGTH_DELIMITED) + _encode_varint(len(raw)) + raw


def _decode_varint(buf: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    length = len(buf)
    while pos < length:
        byte = buf[pos]
        pos += 1
        result |= (byte & _VARINT_MASK) << shift
        if not (byte & _VARINT_CONTINUATION):
            return result, pos
        shift += _VARINT_SHIFT_STEP
        if shift >= _MAX_VARINT_BITS:
            raise HonuaReplicaSyncError("Malformed varint in DownloadReplicaPage response.")
    raise HonuaReplicaSyncError("Truncated varint in DownloadReplicaPage response.")


def _as_signed_int64(value: int) -> int:
    return value - _UINT64_MOD if value >= _SIGNED_64_LIMIT else value


def _skip_field(buf: bytes, pos: int, wire_type: int) -> int:
    if wire_type == _WIRE_VARINT:
        _, next_pos = _decode_varint(buf, pos)
        return next_pos
    if wire_type == _WIRE_FIXED64:
        return pos + _FIXED64_SIZE
    if wire_type == _WIRE_LENGTH_DELIMITED:
        size, start = _decode_varint(buf, pos)
        return start + size
    if wire_type == _WIRE_FIXED32:
        return pos + _FIXED32_SIZE
    raise HonuaReplicaSyncError(f"Unsupported protobuf wire type {wire_type} in DownloadReplicaPage response.")


def validate_replica_page_request(request: ReplicaPageRequest) -> ReplicaPageRequest:
    """Validate client arguments matching ``HonuaFeatureService.DownloadReplicaPage``."""
    if not request.service_id or not request.service_id.strip():
        raise HonuaReplicaSyncError("service_id must be a non-empty string.")
    if request.layer_id < 0:
        raise HonuaReplicaSyncError("layer_id must be a non-negative integer.")
    if request.checkpoint is not None and request.page_token is not None:
        raise HonuaReplicaSyncError("Specify at most one of checkpoint or page_token.")
    if request.page_size < 0 or request.page_size > MAX_GRPC_REPLICA_PAGE_SIZE:
        raise HonuaReplicaSyncError(f"page_size must be between 0 and {MAX_GRPC_REPLICA_PAGE_SIZE}.")
    return request


def encode_download_replica_page_request(request: ReplicaPageRequest) -> bytes:
    """Serialize ``DownloadReplicaPageRequest`` to protobuf wire bytes."""
    validated = validate_replica_page_request(request)
    parts: list[bytes] = [_encode_bytes_field(1, validated.service_id.strip().encode("utf-8"))]
    if validated.layer_id != 0:
        parts.append(_encode_tag(2, _WIRE_VARINT) + _encode_varint(validated.layer_id))
    if validated.checkpoint is not None:
        parts.append(_encode_bytes_field(3, validated.checkpoint.encode("utf-8")))
    if validated.page_token is not None:
        parts.append(_encode_bytes_field(4, validated.page_token.encode("utf-8")))
    if validated.page_size != 0:
        parts.append(_encode_tag(5, _WIRE_VARINT) + _encode_varint(validated.page_size))
    return b"".join(parts)


def _decode_proto_feature(raw_feature: bytes) -> ReplicaPageFeature:
    spatial_pb2 = importlib.import_module("honua_sdk.grpc._generated.geospatial.v1.spatial_types_pb2")
    adapter = importlib.import_module("honua_sdk.grpc._proto_adapter")
    proto_feature = spatial_pb2.Feature.FromString(raw_feature)
    converted = adapter._convert_feature(proto_feature)
    geometry_dict: dict[str, Any] | None = None
    raw_geom = converted.geometry
    if isinstance(raw_geom, Mapping):
        geometry_dict = dict(raw_geom)
    elif raw_geom is not None and is_dataclass(raw_geom) and not isinstance(raw_geom, type):
        geometry_dict = asdict(raw_geom)
    global_id_raw = converted.attributes.get("GlobalID") or converted.attributes.get("globalid")
    global_id = str(global_id_raw) if isinstance(global_id_raw, str) else None
    return ReplicaPageFeature(
        object_id=int(converted.id),
        attributes=dict(converted.attributes),
        geometry=geometry_dict,
        global_id=global_id,
    )


def _decode_proto_spatial_reference(raw_sr: bytes) -> dict[str, Any]:
    common = importlib.import_module("honua_sdk.grpc._generated.geospatial.v1.common_pb2")
    sr = common.SpatialReference.FromString(raw_sr)
    result: dict[str, Any] = {}
    if sr.wkid:
        result["wkid"] = int(sr.wkid)
    if sr.latest_wkid:
        result["latestWkid"] = int(sr.latest_wkid)
    if sr.wkt:
        result["wkt"] = str(sr.wkt)
    return result


def _decode_packed_int64(raw: bytes) -> list[int]:
    values: list[int] = []
    pos = 0
    end = len(raw)
    while pos < end:
        raw_val, pos = _decode_varint(raw, pos)
        values.append(_as_signed_int64(raw_val))
    return values


def decode_download_replica_page_response(payload: bytes) -> ReplicaPageResponse:
    """Deserialize ``DownloadReplicaPageResponse`` protobuf wire bytes."""
    upserts: list[ReplicaPageFeature] = []
    deleted_ids: list[int] = []
    next_page_token: str | None = None
    checkpoint: str | None = None
    spatial_reference: dict[str, Any] | None = None

    pos = 0
    length = len(payload)
    while pos < length:
        tag, pos = _decode_varint(payload, pos)
        field_num = tag >> 3
        wire_type = tag & 0x07
        if field_num == _FIELD_UPSERTS and wire_type == _WIRE_LENGTH_DELIMITED:
            size, start = _decode_varint(payload, pos)
            upserts.append(_decode_proto_feature(payload[start : start + size]))
            pos = start + size
        elif field_num == _FIELD_DELETED_IDS and wire_type == _WIRE_LENGTH_DELIMITED:
            size, start = _decode_varint(payload, pos)
            deleted_ids.extend(_decode_packed_int64(payload[start : start + size]))
            pos = start + size
        elif field_num == _FIELD_DELETED_IDS and wire_type == _WIRE_VARINT:
            val, pos = _decode_varint(payload, pos)
            deleted_ids.append(_as_signed_int64(val))
        elif field_num == _FIELD_NEXT_PAGE_TOKEN and wire_type == _WIRE_LENGTH_DELIMITED:
            size, start = _decode_varint(payload, pos)
            next_page_token = payload[start : start + size].decode("utf-8")
            pos = start + size
        elif field_num == _FIELD_CHECKPOINT and wire_type == _WIRE_LENGTH_DELIMITED:
            size, start = _decode_varint(payload, pos)
            checkpoint = payload[start : start + size].decode("utf-8")
            pos = start + size
        elif field_num == _FIELD_SPATIAL_REFERENCE and wire_type == _WIRE_LENGTH_DELIMITED:
            size, start = _decode_varint(payload, pos)
            spatial_reference = _decode_proto_spatial_reference(payload[start : start + size])
            pos = start + size
        else:
            pos = _skip_field(payload, pos, wire_type)

    return ReplicaPageResponse(
        upserts=tuple(upserts),
        deleted_object_ids=tuple(deleted_ids),
        next_page_token=next_page_token,
        checkpoint=checkpoint,
        spatial_reference=spatial_reference,
    )


def next_grpc_page_request(
    service_id: str,
    state: LocalReplicaState,
    options: ReplicaGrpcSyncOptions,
) -> ReplicaPageRequest:
    """Build the next resumable ``ReplicaPageRequest`` from persisted store tokens."""
    if state.page_token is not None:
        return ReplicaPageRequest(
            service_id=service_id,
            layer_id=options.layer_id,
            page_token=state.page_token,
            page_size=options.page_size,
        )
    return ReplicaPageRequest(
        service_id=service_id,
        layer_id=options.layer_id,
        checkpoint=state.checkpoint,
        page_size=options.page_size,
    )


def resumable_states(state: LocalReplicaState) -> tuple[LocalReplicaState, ...]:
    """Return the positions to try before the whole layer is downloaded again.

    A page token expires long before the checkpoint that its download started from.
    """
    if state.page_token is None or state.checkpoint is None:
        return (state,)
    return state, replace(state, page_token=None)


def lost_position(error: Exception, start: LocalReplicaState) -> bool:
    """Whether *error* is the server's answer that it cannot continue from the position in *start*."""
    if start.page_token is None and start.checkpoint is None:
        return False
    code, details = getattr(error, "code", None), getattr(error, "details", None)
    if not callable(code) or not callable(details):
        return False
    expected = _LOST_POSITION_ANSWERS.get(getattr(code(), "name", ""))
    return expected is not None and expected in str(details()).lower()


def replica_page_reading(page: ReplicaPageResponse) -> PageReading[ReplicaPageResponse]:
    """Read the token of the next replica page; only the last page carries none."""
    token = page.next_page_token
    return PageReading(
        page=page,
        row_count=len(page.upserts) + len(page.deleted_object_ids),
        more=False,
        continuation=None if token is None else Continuation(token, token),
    )


def grpc_call_kwargs(options: ReplicaGrpcOptions | None) -> dict[str, Any]:
    """Translate ``ReplicaGrpcOptions`` into keyword arguments for a gRPC unary call."""
    if options is None:
        return {}
    kwargs: dict[str, Any] = {}
    if options.metadata is not None:
        kwargs["metadata"] = tuple(options.metadata)
    if options.timeout is not None:
        kwargs["timeout"] = options.timeout
    return kwargs


def make_unary_replica_callable(grpc_channel: Any) -> Any:
    """Bind ``/geospatial.v1.FeatureService/DownloadReplicaPage`` on a gRPC channel."""
    if not hasattr(grpc_channel, "unary_unary"):
        raise HonuaReplicaSyncError("grpc_channel must expose a gRPC unary_unary method.")
    return grpc_channel.unary_unary(
        GRPC_DOWNLOAD_REPLICA_PAGE_METHOD,
        request_serializer=encode_download_replica_page_request,
        response_deserializer=decode_download_replica_page_response,
    )
