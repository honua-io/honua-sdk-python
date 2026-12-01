"""Unit tests for FeatureStream filters, reconnect policy, config, and frame parsing."""

from __future__ import annotations

import json

import pytest

from honua_sdk.realtime import (
    FeatureChangeEvent,
    FeatureStreamConfig,
    FeatureStreamError,
    HeartbeatEvent,
    ReconnectPolicy,
    SnapshotBeginEvent,
    SnapshotEndEvent,
    SnapshotEvent,
    SnapshotFeatureEvent,
    StreamErrorEvent,
    StreamResetEvent,
    StreamStatusEvent,
    SubscriptionFilter,
    UnknownStreamEvent,
    parse_stream_frame,
)


def test_subscription_filter_query_and_control_frame_encoding() -> None:
    sub = SubscriptionFilter(
        service_id="default",
        layer_ids=(1, 2),
        bbox=(-122.5, 37.7, -122.3, 37.9),
        bbox_crs="EPSG:4326",
        filter="status = 'active'",
        filter_lang="cql2-text",
        datetime="2026-01-01T00:00:00Z/..",
        mode="snapshot-then-delta",
        cursor="features:42",
    )
    assert sub.to_query_params(client_label="fleet-worker") == {
        "serviceId": "default",
        "layers": "1,2",
        "bbox": "-122.5,37.7,-122.3,37.9",
        "bboxCrs": "EPSG:4326",
        "filter": "status = 'active'",
        "filter-lang": "cql2-text",
        "datetime": "2026-01-01T00:00:00Z/..",
        "mode": "snapshot-then-delta",
        "cursor": "features:42",
        "clientLabel": "fleet-worker",
    }
    assert sub.to_subscribe_frame(subscription_id="sub-1", cursor_override="features:99") == {
        "type": "subscribe",
        "subscriptionId": "sub-1",
        "serviceId": "default",
        "layers": [1, 2],
        "bbox": [-122.5, 37.7, -122.3, 37.9],
        "bboxCrs": "EPSG:4326",
        "filter": "status = 'active'",
        "filterLang": "cql2-text",
        "datetime": "2026-01-01T00:00:00Z/..",
        "mode": "snapshot-then-delta",
        "cursor": "features:99",
    }


def test_subscription_filter_and_config_validation() -> None:
    with pytest.raises(ValueError, match="Unsupported subscription mode"):
        SubscriptionFilter(mode="invalid")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Unsupported filter_lang"):
        SubscriptionFilter(filter_lang="sql")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="non-negative integers"):
        SubscriptionFilter(layer_ids=(-1,))
    with pytest.raises(ValueError, match="min coordinates"):
        SubscriptionFilter(bbox=(10.0, 0.0, 5.0, 1.0))
    with pytest.raises(ValueError, match="4 coordinates"):
        SubscriptionFilter(bbox=(1.0, 2.0, 3.0))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="finite"):
        SubscriptionFilter(bbox=(0.0, 0.0, float("nan"), 1.0))
    with pytest.raises(ValueError, match="non-empty"):
        SubscriptionFilter(cursor="   ")
    with pytest.raises(ValueError, match="max_message_bytes"):
        FeatureStreamConfig(base_url="wss://honua.example.com", max_message_bytes=0)
    with pytest.raises(ValueError, match="max_control_frame_bytes"):
        FeatureStreamConfig(base_url="wss://honua.example.com", max_control_frame_bytes=0)
    with pytest.raises(ValueError, match="heartbeat_timeout_seconds"):
        FeatureStreamConfig(base_url="wss://honua.example.com", heartbeat_interval_seconds=20.0, heartbeat_timeout_seconds=10.0)


def test_reconnect_policy_backoff_overflow_guard_and_validation() -> None:
    policy = ReconnectPolicy(max_attempts=3, initial_delay_seconds=1.0, max_delay_seconds=5.0, multiplier=2.0, jitter_ratio=0.0)
    assert policy.can_retry(1) and policy.can_retry(3) and not policy.can_retry(4)
    assert [policy.delay_for_attempt(i) for i in (1, 2, 3, 4)] == [1.0, 2.0, 4.0, 5.0]
    # Huge attempt counts must saturate without float OverflowError
    assert ReconnectPolicy(jitter_ratio=0.0).delay_for_attempt(10_000) == 30.0
    assert ReconnectPolicy(initial_delay_seconds=0.0, max_delay_seconds=0.0).delay_for_attempt(5) == 0.0

    jittered = ReconnectPolicy(initial_delay_seconds=10.0, max_delay_seconds=10.0, jitter_ratio=0.2)
    assert jittered.delay_for_attempt(1, rng=lambda: 0.0) == pytest.approx(8.0)
    assert jittered.delay_for_attempt(1, rng=lambda: 1.0) == pytest.approx(12.0)
    assert not ReconnectPolicy(enabled=False).can_retry(1)

    with pytest.raises(ValueError, match="max_attempts"):
        ReconnectPolicy(max_attempts=-1)
    with pytest.raises(ValueError, match="max_delay_seconds"):
        ReconnectPolicy(initial_delay_seconds=5.0, max_delay_seconds=1.0)
    with pytest.raises(ValueError, match="multiplier"):
        ReconnectPolicy(multiplier=0.5)
    with pytest.raises(ValueError, match="jitter_ratio"):
        ReconnectPolicy(jitter_ratio=1.5)


def test_parse_stream_frame_delta_and_control_frames() -> None:
    change = parse_stream_frame(
        json.dumps(
            {
                "type": "feature-change",
                "eventId": "evt-1",
                "cursor": 15,
                "resumeCursor": "features:15",
                "sequence": 3,
                "timestamp": "2026-06-01T00:00:00Z",
                "serviceId": "default",
                "layerId": 1,
                "featureId": "f-1",
                "objectId": 101,
                "operation": "update",
                "protocol": "geoservices",
                "requestId": "req-1",
                "geometry": {"type": "Point", "coordinates": [-122.4, 37.8]},
                "geometryCrs": "EPSG:4326",
                "attributes": {"name": "Truck 1"},
                "changedAttributes": {"name": "Truck 1"},
                "geometryChanged": True,
            }
        )
    )
    assert isinstance(change, FeatureChangeEvent)
    assert change.resume_cursor == "features:15" and change.sequence == 3 and change.geometry_changed is True
    assert isinstance(parse_stream_frame(b'{"type":"heartbeat","timestamp":"t"}'), HeartbeatEvent)
    status = parse_stream_frame('{"type":"status","status":"connected","message":"ok","sessionId":"s-1"}')
    assert isinstance(status, StreamStatusEvent) and status.session_id == "s-1"
    reset = parse_stream_frame('{"type":"reset","reason":"retention","head":"features:200"}')
    assert isinstance(reset, StreamResetEvent) and reset.head == "features:200"
    err = parse_stream_frame('{"type":"error","code":"invalid-cursor","message":"bad","subscriptionId":"sub-1"}')
    assert isinstance(err, StreamErrorEvent) and err.code == "invalid-cursor"


def test_parse_stream_frame_snapshots_unknown_and_size_bounds() -> None:
    s_begin = parse_stream_frame(
        '{"type":"snapshot-begin","snapshotId":"s1","subscriptionId":"sub","sequence":1,"cursor":10,"reason":"initial","layerIds":[1]}'
    )
    assert isinstance(s_begin, SnapshotBeginEvent) and s_begin.layer_ids == (1,)
    s_feat = parse_stream_frame(
        '{"type":"snapshot-feature","snapshotId":"s1","subscriptionId":"sub","sequence":2,"cursor":10,"serviceId":"d","layerId":1,"featureId":"f1","objectId":1}'
    )
    assert isinstance(s_feat, SnapshotFeatureEvent)
    s_end = parse_stream_frame(
        '{"type":"snapshot-end","snapshotId":"s1","subscriptionId":"sub","sequence":3,"cursor":10,"resumeCursor":"features:10","featureCount":1,"complete":true}'
    )
    assert isinstance(s_end, SnapshotEndEvent) and s_end.complete is True
    snap = parse_stream_frame(
        '{"type":"snapshot","snapshotId":"s2","subscriptionId":"sub","sequence":1,"cursor":11,"resumeCursor":"features:11","reason":"initial","replace":true,"layerIds":[1],"featureCount":1,"complete":true,"features":[{"id":"f-1"}]}'
    )
    assert isinstance(snap, SnapshotEvent) and len(snap.features) == 1
    unknown = parse_stream_frame('{"type":"future-frame","extra":123}')
    assert isinstance(unknown, UnknownStreamEvent) and unknown.type == "future-frame"

    with pytest.raises(FeatureStreamError, match="message-too-large"):
        parse_stream_frame('{"type":"heartbeat","timestamp":"x"}', max_message_bytes=10)
    with pytest.raises(FeatureStreamError, match="invalid-json"):
        parse_stream_frame("{not-json")
    with pytest.raises(FeatureStreamError, match="invalid-frame"):
        parse_stream_frame("[]")
    with pytest.raises(FeatureStreamError, match="invalid-frame"):
        parse_stream_frame('{"missingType":true}')
