"""Typed event frames and bounded JSON frame parser for FeatureStream."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from honua_sdk._json_parse_errors import JSON_PARSE_ERRORS
from honua_sdk.errors import HonuaError
from honua_sdk.models._helpers import _non_empty_str as _opt_str
from honua_sdk.models._helpers import _strict_int as _opt_int

DEFAULT_MAX_MESSAGE_BYTES = 4 * 1024 * 1024
DEFAULT_MAX_CONTROL_FRAME_BYTES = 64 * 1024


class FeatureStreamError(HonuaError):
    """Error raised by the real-time FeatureStream client."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        subscription_id: str | None = None,
    ) -> None:
        self.code = code
        self.subscription_id = subscription_id
        super().__init__(f"FeatureStream error '{code}': {message}")


@dataclass(frozen=True)
class FeatureChangeEvent:
    """Real-time feature insert/update/delete change envelope."""

    type: Literal["feature-change"] = "feature-change"
    event_id: str = ""
    cursor: int = 0
    resume_cursor: str = ""
    sequence: int | None = None
    timestamp: str = ""
    service_id: str = ""
    layer_id: int = 0
    feature_id: str = ""
    object_id: int = 0
    operation: str = ""
    protocol: str = ""
    request_id: str = ""
    source_id: str | None = None
    subscription_id: str | None = None
    operation_instance_id: str | None = None
    correlation_id: str | None = None
    audit_id: str | None = None
    proposal_id: str | None = None
    geometry: Mapping[str, Any] | None = None
    geometry_crs: str | None = None
    attributes: Mapping[str, Any] | None = None
    changed_attributes: Mapping[str, Any] | None = None
    geometry_changed: bool = False


@dataclass(frozen=True)
class HeartbeatEvent:
    """Periodic server heartbeat frame."""

    timestamp: str
    type: Literal["heartbeat"] = "heartbeat"


@dataclass(frozen=True)
class StreamStatusEvent:
    """Server status frame (``connected``, ``subscribed``, ``unsubscribed``, ``ok``)."""

    status: str
    message: str
    timestamp: str = ""
    session_id: str | None = None
    subscription_id: str | None = None
    cursor: int | None = None
    type: Literal["status"] = "status"


@dataclass(frozen=True)
class StreamResetEvent:
    """Server cursor-reset frame indicating the client must resynchronize at ``head``."""

    reason: str
    head: str
    type: Literal["reset"] = "reset"


@dataclass(frozen=True)
class StreamErrorEvent:
    """Server protocol error frame."""

    code: str
    message: str
    subscription_id: str | None = None
    type: Literal["error"] = "error"


@dataclass(frozen=True)
class SnapshotBeginEvent:
    """Start of a streamed baseline snapshot."""

    snapshot_id: str
    subscription_id: str
    sequence: int
    cursor: int
    reason: str
    layer_ids: tuple[int, ...]
    service_id: str | None = None
    timestamp: str = ""
    type: Literal["snapshot-begin"] = "snapshot-begin"


@dataclass(frozen=True)
class SnapshotFeatureEvent:
    """Single feature inside a streamed baseline snapshot."""

    snapshot_id: str
    subscription_id: str
    sequence: int
    cursor: int
    service_id: str
    layer_id: int
    feature_id: str
    object_id: int
    geometry: Mapping[str, Any] | None = None
    geometry_crs: str | None = None
    attributes: Mapping[str, Any] | None = None
    type: Literal["snapshot-feature"] = "snapshot-feature"


@dataclass(frozen=True)
class SnapshotEndEvent:
    """Completion frame for a streamed baseline snapshot."""

    snapshot_id: str
    subscription_id: str
    sequence: int
    cursor: int
    feature_count: int
    complete: bool
    resume_cursor: str | None = None
    type: Literal["snapshot-end"] = "snapshot-end"


@dataclass(frozen=True)
class SnapshotEvent:
    """Single-frame baseline snapshot replacing client state."""

    snapshot_id: str
    subscription_id: str
    sequence: int
    cursor: int
    reason: str
    layer_ids: tuple[int, ...]
    feature_count: int
    complete: bool
    features: tuple[Mapping[str, Any], ...]
    replace: bool = True
    resume_cursor: str | None = None
    service_id: str | None = None
    timestamp: str = ""
    type: Literal["snapshot"] = "snapshot"


@dataclass(frozen=True)
class UnknownStreamEvent:
    """Forward-compatible container for unrecognized server frame types."""

    type: str
    payload: Mapping[str, Any]


FeatureStreamEvent = (
    FeatureChangeEvent
    | HeartbeatEvent
    | StreamStatusEvent
    | StreamResetEvent
    | StreamErrorEvent
    | SnapshotBeginEvent
    | SnapshotFeatureEvent
    | SnapshotEndEvent
    | SnapshotEvent
    | UnknownStreamEvent
)


def _int_tuple(value: Any) -> tuple[int, ...]:
    if not isinstance(value, list):
        return ()
    return tuple(int(item) for item in value if isinstance(item, int) and not isinstance(item, bool))


def _opt_mapping(value: Any) -> Mapping[str, Any] | None:
    return dict(value) if isinstance(value, Mapping) else None


def parse_stream_frame(
    raw_frame: str | bytes,
    *,
    max_message_bytes: int = DEFAULT_MAX_MESSAGE_BYTES,
) -> FeatureStreamEvent:
    """Decode and validate a single FeatureStream JSON frame with size enforcement."""
    encoded = raw_frame.encode("utf-8") if isinstance(raw_frame, str) else raw_frame
    if len(encoded) > max_message_bytes:
        raise FeatureStreamError(
            "message-too-large",
            f"Received WebSocket frame of {len(encoded)} bytes exceeding limit of {max_message_bytes} bytes.",
        )
    try:
        payload = json.loads(encoded.decode("utf-8"))
    except JSON_PARSE_ERRORS as exc:
        raise FeatureStreamError("invalid-json", "Received malformed JSON WebSocket frame.") from exc
    if not isinstance(payload, Mapping):
        raise FeatureStreamError("invalid-frame", "FeatureStream frame must be a JSON object.")
    frame_type = _opt_str(payload.get("type"))
    if not frame_type:
        raise FeatureStreamError("invalid-frame", "FeatureStream frame is missing 'type'.")
    parser = _FRAME_PARSERS.get(frame_type)
    if parser is None:
        return UnknownStreamEvent(type=frame_type, payload=dict(payload))
    return parser(payload)


def _frame_int(payload: Mapping[str, Any], key: str, default: int = 0) -> int:
    if key not in payload:
        return default
    value = payload[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise FeatureStreamError("invalid-frame", f"FeatureStream frame field {key!r} must be an integer.")
    return value


def _parse_feature_change(payload: Mapping[str, Any]) -> FeatureChangeEvent:
    cursor = _frame_int(payload, "cursor")
    resume_cursor = _opt_str(payload.get("resumeCursor")) or f"features:{cursor}"
    return FeatureChangeEvent(
        event_id=str(payload.get("eventId", "")),
        cursor=cursor,
        resume_cursor=resume_cursor,
        sequence=_opt_int(payload.get("sequence")),
        timestamp=str(payload.get("timestamp", "")),
        service_id=str(payload.get("serviceId", "")),
        layer_id=_frame_int(payload, "layerId"),
        feature_id=str(payload.get("featureId", "")),
        object_id=_frame_int(payload, "objectId"),
        operation=str(payload.get("operation", "")),
        protocol=str(payload.get("protocol", "")),
        request_id=str(payload.get("requestId", "")),
        source_id=_opt_str(payload.get("sourceId")),
        subscription_id=_opt_str(payload.get("subscriptionId")),
        operation_instance_id=_opt_str(payload.get("operationInstanceId")),
        correlation_id=_opt_str(payload.get("correlationId")),
        audit_id=_opt_str(payload.get("auditId")),
        proposal_id=_opt_str(payload.get("proposalId")),
        geometry=_opt_mapping(payload.get("geometry")),
        geometry_crs=_opt_str(payload.get("geometryCrs")),
        attributes=_opt_mapping(payload.get("attributes")),
        changed_attributes=_opt_mapping(payload.get("changedAttributes")),
        geometry_changed=bool(payload.get("geometryChanged", False)),
    )


def _parse_heartbeat(payload: Mapping[str, Any]) -> HeartbeatEvent:
    return HeartbeatEvent(timestamp=str(payload.get("timestamp", "")))


def _parse_status(payload: Mapping[str, Any]) -> StreamStatusEvent:
    return StreamStatusEvent(
        status=str(payload.get("status", "")),
        message=str(payload.get("message", "")),
        timestamp=str(payload.get("timestamp", "")),
        session_id=_opt_str(payload.get("sessionId")),
        subscription_id=_opt_str(payload.get("subscriptionId")),
        cursor=_opt_int(payload.get("cursor")),
    )


def _parse_reset(payload: Mapping[str, Any]) -> StreamResetEvent:
    return StreamResetEvent(reason=str(payload.get("reason", "")), head=str(payload.get("head", "")))


def _parse_error(payload: Mapping[str, Any]) -> StreamErrorEvent:
    return StreamErrorEvent(
        code=str(payload.get("code", "")),
        message=str(payload.get("message", "")),
        subscription_id=_opt_str(payload.get("subscriptionId")),
    )


def _parse_snapshot_begin(payload: Mapping[str, Any]) -> SnapshotBeginEvent:
    return SnapshotBeginEvent(
        snapshot_id=str(payload.get("snapshotId", "")),
        subscription_id=str(payload.get("subscriptionId", "")),
        sequence=_frame_int(payload, "sequence"),
        cursor=_frame_int(payload, "cursor"),
        reason=str(payload.get("reason", "")),
        layer_ids=_int_tuple(payload.get("layerIds")),
        service_id=_opt_str(payload.get("serviceId")),
        timestamp=str(payload.get("timestamp", "")),
    )


def _parse_snapshot_feature(payload: Mapping[str, Any]) -> SnapshotFeatureEvent:
    return SnapshotFeatureEvent(
        snapshot_id=str(payload.get("snapshotId", "")),
        subscription_id=str(payload.get("subscriptionId", "")),
        sequence=_frame_int(payload, "sequence"),
        cursor=_frame_int(payload, "cursor"),
        service_id=str(payload.get("serviceId", "")),
        layer_id=_frame_int(payload, "layerId"),
        feature_id=str(payload.get("featureId", "")),
        object_id=_frame_int(payload, "objectId"),
        geometry=_opt_mapping(payload.get("geometry")),
        geometry_crs=_opt_str(payload.get("geometryCrs")),
        attributes=_opt_mapping(payload.get("attributes")),
    )


def _parse_snapshot_end(payload: Mapping[str, Any]) -> SnapshotEndEvent:
    return SnapshotEndEvent(
        snapshot_id=str(payload.get("snapshotId", "")),
        subscription_id=str(payload.get("subscriptionId", "")),
        sequence=_frame_int(payload, "sequence"),
        cursor=_frame_int(payload, "cursor"),
        resume_cursor=_opt_str(payload.get("resumeCursor")),
        feature_count=_frame_int(payload, "featureCount"),
        complete=bool(payload.get("complete", False)),
    )


def _parse_snapshot(payload: Mapping[str, Any]) -> SnapshotEvent:
    raw_features = payload.get("features")
    features = (
        tuple(dict(item) for item in raw_features if isinstance(item, Mapping))
        if isinstance(raw_features, list)
        else ()
    )
    return SnapshotEvent(
        snapshot_id=str(payload.get("snapshotId", "")),
        subscription_id=str(payload.get("subscriptionId", "")),
        sequence=_frame_int(payload, "sequence"),
        cursor=_frame_int(payload, "cursor"),
        resume_cursor=_opt_str(payload.get("resumeCursor")),
        reason=str(payload.get("reason", "")),
        replace=bool(payload.get("replace", True)),
        service_id=_opt_str(payload.get("serviceId")),
        layer_ids=_int_tuple(payload.get("layerIds")),
        feature_count=_frame_int(payload, "featureCount", len(features)),
        complete=bool(payload.get("complete", False)),
        features=features,
        timestamp=str(payload.get("timestamp", "")),
    )


_FRAME_PARSERS: dict[str, Callable[[Mapping[str, Any]], FeatureStreamEvent]] = {
    "feature-change": _parse_feature_change,
    "heartbeat": _parse_heartbeat,
    "status": _parse_status,
    "reset": _parse_reset,
    "error": _parse_error,
    "snapshot-begin": _parse_snapshot_begin,
    "snapshot-feature": _parse_snapshot_feature,
    "snapshot-end": _parse_snapshot_end,
    "snapshot": _parse_snapshot,
}
