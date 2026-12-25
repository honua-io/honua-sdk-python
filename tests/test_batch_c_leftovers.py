"""Tests for remaining batch-C fixes: realtime baseline retry, geopandas CRS mark, gRPC offset timestamps, LayerSelection out_fields, and custom credential headers."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from _feature_stream_server import Socket, StreamServer, change, failure
from honua_sdk import (
    HonuaClient,
    HonuaInvalidArgumentError,
    HonuaInvalidFeatureError,
    mark_credential_header,
    marked_credential_headers,
    unmark_credential_header,
)
from honua_sdk._redaction import is_credential_header, redact_document
from honua_sdk.geoprocessing import LayerSelection
from honua_sdk.grpc import ApplyEditsRequest, Feature
from honua_sdk.grpc._edits import to_proto_edits
from honua_sdk.realtime import FeatureStreamConfig, StreamStatusEvent, SubscriptionFilter
from honua_sdk.realtime._client import AsyncFeatureStreamClient

_INCOMPLETE = "The baseline snapshot was incomplete: byte budget. Re-subscribe to take a fresh snapshot."
_INITIAL_INCOMPLETE = "The baseline snapshot was incomplete: byte budget. Reconnect without a cursor to take a fresh snapshot."


@pytest.mark.anyio
async def test_first_dynamic_baseline_failure_retries_once_without_reconnect() -> None:
    socket = Socket([failure("a", _INCOMPLETE), change("features:10", "a"), failure("a", _INCOMPLETE)], close_code=1000)
    server = StreamServer(socket)
    events: list[str] = []

    async with server.stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        async for event in stream:
            if isinstance(event, StreamStatusEvent):
                events.append(event.status)

    assert events == ["error", "error"]
    assert [(frame["subscriptionId"], frame.get("cursor")) for frame in socket.sent] == [
        ("a", None),
        ("a", None),
    ]


@pytest.mark.anyio
async def test_first_dynamic_baseline_failure_does_not_loop_when_retry_also_fails() -> None:
    socket = Socket([failure("a", _INCOMPLETE), failure("a", _INCOMPLETE)], close_code=1000)
    server = StreamServer(socket)
    statuses: list[str] = []

    async with server.stream() as stream:
        await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="a")
        async for event in stream:
            if isinstance(event, StreamStatusEvent):
                statuses.append(event.status)

    assert statuses == ["error", "error"]
    assert [(frame["subscriptionId"], frame.get("cursor")) for frame in socket.sent] == [
        ("a", None),
        ("a", None),
    ]


@pytest.mark.anyio
async def test_first_initial_baseline_failure_retries_once_by_reconnecting() -> None:
    first = Socket([failure("default", _INITIAL_INCOMPLETE)])
    second = Socket([change("features:5", "default")], close_code=1000)
    sockets = iter((first, second))
    connections = 0

    async def connect(_request: Any) -> Socket:
        nonlocal connections
        connections += 1
        return next(sockets)

    config = FeatureStreamConfig(
        base_url="https://example.test",
        transport="websocket",
        subscription=SubscriptionFilter(layer_ids=(1,)),
        connection_factory=connect,
    )
    cursors: list[str | None] = []
    async with AsyncFeatureStreamClient(config) as stream:
        async for event in stream:
            cursor = getattr(event, "resume_cursor", None)
            if cursor is not None:
                cursors.append(cursor)

    assert connections == 2
    assert cursors == ["features:5"]


def test_dissolve_and_sjoin_keep_unknown_crs_mark() -> None:
    gpd = pytest.importorskip("geopandas")
    from shapely.geometry import Point, box

    from honua_sdk.geopandas import _is_unknown, _marked_unknown, dissolve, sjoin

    left_unknown = _marked_unknown(gpd.GeoDataFrame({"zone": ["a", "a"], "geometry": [box(0, 0, 1, 1), box(1, 0, 2, 1)]}))
    dissolved = dissolve(left_unknown, by="zone")
    assert _is_unknown(dissolved)

    plain_left = gpd.GeoDataFrame({"id": [1], "geometry": [Point(0.5, 0.5)]})
    right_unknown = _marked_unknown(gpd.GeoDataFrame({"zone": ["a"], "geometry": [box(0, 0, 2, 2)]}))
    joined = sjoin(plain_left, right_unknown, how="left", predicate="intersects")
    assert _is_unknown(joined)

    known_left = gpd.GeoDataFrame({"id": [1], "geometry": [Point(0.5, 0.5)]}, crs="EPSG:4326")
    joined_known = sjoin(known_left, gpd.GeoDataFrame({"zone": ["a"], "geometry": [box(0, 0, 2, 2)]}, crs="EPSG:4326"))
    assert not _is_unknown(joined_known)
    assert joined_known.crs == "EPSG:4326"


def test_grpc_apply_edits_refuses_offset_datetime_with_sdk_error() -> None:
    aware = datetime(2024, 2, 29, 23, 59, 59, tzinfo=UTC)
    request = ApplyEditsRequest(adds=[Feature(attributes={"seen": aware})])
    with pytest.raises(HonuaInvalidFeatureError, match="offset"):
        to_proto_edits(request)


def test_layer_selection_out_fields_raises_helpful_sdk_error() -> None:
    with pytest.raises(HonuaInvalidArgumentError, match="out_fields") as exc_info:
        LayerSelection(where="1=1", out_fields=["id"])  # type: ignore[call-arg]
    assert "layer.query" in str(exc_info.value)


def test_layer_selection_unknown_kwarg_still_raises_type_error() -> None:
    with pytest.raises(TypeError, match="bogus_arg"):
        LayerSelection(where="1=1", bogus_arg=123)  # type: ignore[call-arg]


def test_marked_credential_header_refused_over_plain_http_and_redacted() -> None:
    header = "X-Internal-Badge"
    secret = "badge-value-99"
    assert not is_credential_header(header)

    with marked_credential_headers(header):
        assert is_credential_header(header)
        supplied = httpx.Client(
            headers={header: secret},
            transport=httpx.MockTransport(lambda _request: httpx.Response(200, json={})),
        )
        with pytest.raises(ValueError, match="plain HTTP"):
            with HonuaClient("http://honua.internal:8080", client=supplied) as client:
                client.layer("roads", 0, protocol="geoservices-feature-service").query(limit=1)
        masked = redact_document({header: secret})
        assert masked.value == {header: "[REDACTED]"}

    assert not is_credential_header(header)

    mark_credential_header(header)
    try:
        assert is_credential_header(header.lower())
    finally:
        unmark_credential_header(header)
    assert not is_credential_header(header)


def test_mark_credential_header_rejects_blank_or_header_injection() -> None:
    for bad in ("", "   ", "X-Bad\r\nName"):
        with pytest.raises(ValueError):
            mark_credential_header(bad)
