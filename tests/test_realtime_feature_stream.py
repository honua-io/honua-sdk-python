"""Unit tests for honua_sdk.realtime AsyncFeatureStreamClient and models."""

from __future__ import annotations

import importlib
import json
from collections import deque
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import anyio
import httpx
import pytest

from honua_sdk.auth import AsyncRefreshableBearerTokenProvider, StaticAuthProvider
from honua_sdk.errors import HonuaAuthError
from honua_sdk.realtime import (
    WS_CLOSE_NORMAL,
    WS_CLOSE_POLICY_VIOLATION,
    WS_CLOSE_SERVICE_RESTART,
    AsyncFeatureStreamClient,
    FeatureChangeEvent,
    FeatureStreamCapabilities,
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
    WebSocketClosedError,
    WebSocketConnectRequest,
    parse_stream_frame,
    resolve_stream_endpoints,
)
from honua_sdk.realtime._transport import default_websocket_connect


class _FakeWebSocket:
    """Deterministic in-memory WebSocket connection for unit tests."""

    def __init__(self, incoming: list[str | bytes | BaseException]) -> None:
        self._incoming: deque[str | bytes | BaseException] = deque(incoming)
        self.sent: list[str] = []
        self.closed_with: tuple[int, str] | None = None
        self._recv_delay: float = 0.0

    async def send(self, data: str) -> None:
        self.sent.append(data)

    async def recv(self) -> str | bytes:
        if self._recv_delay > 0:
            await anyio.sleep(self._recv_delay)
        if not self._incoming:
            raise WebSocketClosedError(WS_CLOSE_NORMAL, "eof")
        item = self._incoming.popleft()
        if isinstance(item, BaseException):
            raise item
        return item

    async def close(self, code: int = WS_CLOSE_NORMAL, reason: str = "") -> None:
        self.closed_with = (code, reason)


def test_resolve_stream_endpoints_and_cleartext_credential_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HONUA_ALLOW_INSECURE_HTTP", raising=False)

    ep = resolve_stream_endpoints("https://maps.example.com/honua", credential_mode="authenticated")
    assert ep.websocket_base_url == "wss://maps.example.com/honua/api/v1/streaming/features"
    assert ep.capabilities_url == "https://maps.example.com/honua/api/v1/streaming/features/capabilities"

    already = resolve_stream_endpoints("wss://maps.example.com/api/v1/streaming/features")
    assert already.websocket_base_url == "wss://maps.example.com/api/v1/streaming/features"
    assert already.capabilities_url == "https://maps.example.com/api/v1/streaming/features/capabilities"

    # Loopback ws:// and http:// allowed with credentials
    for host in ("http://localhost:8080", "ws://127.0.0.1:8080", "ws://[::1]:8080"):
        loopback = resolve_stream_endpoints(host, credential_mode="authenticated")
        assert loopback.websocket_base_url.startswith("ws://")

    # Anonymous cleartext allowed
    anon = resolve_stream_endpoints("http://maps.example.com", credential_mode="anonymous")
    assert anon.websocket_base_url == "ws://maps.example.com/api/v1/streaming/features"

    # Authenticated non-loopback cleartext refused
    for bad in ("http://maps.example.com", "ws://maps.example.com"):
        with pytest.raises(ValueError, match="cleartext"):
            FeatureStreamConfig(base_url=bad, api_key="secret-key")
        with pytest.raises(ValueError, match="cleartext"):
            FeatureStreamConfig(
                base_url=bad,
                auth_provider=StaticAuthProvider({"Authorization": "Bearer tok"}),
            )

    # Explicit opt-in via config or env succeeds
    opted_in = FeatureStreamConfig(base_url="ws://maps.example.com", api_key="secret-key", allow_insecure_http=True)
    assert "secret-key" not in repr(opted_in)

    monkeypatch.setenv("HONUA_ALLOW_INSECURE_HTTP", "1")
    assert resolve_stream_endpoints("ws://maps.example.com", credential_mode="authenticated").websocket_base_url == (
        "ws://maps.example.com/api/v1/streaming/features"
    )

    with pytest.raises(ValueError, match="userinfo"):
        resolve_stream_endpoints("wss://user:pw@maps.example.com")
    with pytest.raises(ValueError, match="http://"):
        resolve_stream_endpoints("ftp://maps.example.com")


def test_subscription_filter_encoding_and_validation() -> None:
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

    query = sub.to_query_params(client_label="fleet-worker")
    assert query == {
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

    frame = sub.to_subscribe_frame(subscription_id="sub-1", cursor_override="features:99")
    assert frame == {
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


def test_reconnect_policy_backoff_and_validation() -> None:
    policy = ReconnectPolicy(
        max_attempts=3,
        initial_delay_seconds=1.0,
        max_delay_seconds=5.0,
        multiplier=2.0,
        jitter_ratio=0.0,
    )
    assert policy.can_retry(1)
    assert policy.can_retry(3)
    assert not policy.can_retry(4)
    assert policy.delay_for_attempt(1) == 1.0
    assert policy.delay_for_attempt(2) == 2.0
    assert policy.delay_for_attempt(3) == 4.0
    assert policy.delay_for_attempt(4) == 5.0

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


def test_parse_stream_frame_all_server_frame_types_and_size_bounds() -> None:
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
    assert change.resume_cursor == "features:15"
    assert change.sequence == 3
    assert change.geometry_changed is True

    hb = parse_stream_frame(b'{"type":"heartbeat","timestamp":"2026-06-01T00:00:30Z"}')
    assert isinstance(hb, HeartbeatEvent)

    status = parse_stream_frame('{"type":"status","status":"connected","message":"ok","sessionId":"s-1"}')
    assert isinstance(status, StreamStatusEvent)
    assert status.session_id == "s-1"

    reset = parse_stream_frame('{"type":"reset","reason":"retention","head":"features:200"}')
    assert isinstance(reset, StreamResetEvent)
    assert reset.head == "features:200"

    err = parse_stream_frame('{"type":"error","code":"invalid-cursor","message":"bad","subscriptionId":"sub-1"}')
    assert isinstance(err, StreamErrorEvent)
    assert err.code == "invalid-cursor"

    s_begin = parse_stream_frame(
        '{"type":"snapshot-begin","snapshotId":"snap-1","subscriptionId":"sub-1","sequence":1,"cursor":10,"reason":"initial","layerIds":[1]}'
    )
    assert isinstance(s_begin, SnapshotBeginEvent)
    assert s_begin.layer_ids == (1,)

    s_feat = parse_stream_frame(
        '{"type":"snapshot-feature","snapshotId":"snap-1","subscriptionId":"sub-1","sequence":2,"cursor":10,"serviceId":"default","layerId":1,"featureId":"f-1","objectId":1}'
    )
    assert isinstance(s_feat, SnapshotFeatureEvent)

    s_end = parse_stream_frame(
        '{"type":"snapshot-end","snapshotId":"snap-1","subscriptionId":"sub-1","sequence":3,"cursor":10,"resumeCursor":"features:10","featureCount":1,"complete":true}'
    )
    assert isinstance(s_end, SnapshotEndEvent)
    assert s_end.complete is True

    snap = parse_stream_frame(
        '{"type":"snapshot","snapshotId":"snap-2","subscriptionId":"sub-1","sequence":1,"cursor":11,"resumeCursor":"features:11","reason":"initial","replace":true,"layerIds":[1],"featureCount":1,"complete":true,"features":[{"id":"f-1"}]}'
    )
    assert isinstance(snap, SnapshotEvent)
    assert len(snap.features) == 1

    unknown = parse_stream_frame('{"type":"future-frame","extra":123}')
    assert isinstance(unknown, UnknownStreamEvent)
    assert unknown.type == "future-frame"

    with pytest.raises(FeatureStreamError, match="message-too-large"):
        parse_stream_frame('{"type":"heartbeat","timestamp":"x"}', max_message_bytes=10)
    with pytest.raises(FeatureStreamError, match="invalid-json"):
        parse_stream_frame("{not-json")
    with pytest.raises(FeatureStreamError, match="invalid-frame"):
        parse_stream_frame("[]")
    with pytest.raises(FeatureStreamError, match="invalid-frame"):
        parse_stream_frame('{"missingType":true}')


def test_stream_client_reconnect_backoff_resume_cursor_and_dynamic_subscriptions() -> None:
    requests: list[WebSocketConnectRequest] = []
    sockets: list[_FakeWebSocket] = []
    sleeps: list[float] = []
    token_counter = 0

    async def next_token() -> dict[str, Any]:
        nonlocal token_counter
        token_counter += 1
        return {"access_token": f"tok-{token_counter}", "expires_in": 0}

    provider = AsyncRefreshableBearerTokenProvider(next_token, refresh_window_seconds=60)

    async def fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    async def factory(req: WebSocketConnectRequest) -> _FakeWebSocket:
        requests.append(req)
        if len(requests) == 1:
            sock = _FakeWebSocket(
                [
                    json.dumps({"type": "status", "status": "connected", "message": "hi", "sessionId": "sess-1"}),
                    json.dumps(
                        {
                            "type": "feature-change",
                            "eventId": "e1",
                            "cursor": 42,
                            "resumeCursor": "features:42",
                            "sequence": 1,
                            "timestamp": "2026-06-01T00:00:00Z",
                            "serviceId": "default",
                            "layerId": 1,
                            "featureId": "f1",
                            "objectId": 1,
                            "operation": "insert",
                            "protocol": "grpc",
                            "requestId": "r1",
                        }
                    ),
                    json.dumps(
                        {
                            "type": "feature-change",
                            "eventId": "e2",
                            "cursor": 50,
                            "resumeCursor": "features:50",
                            "sequence": 2,
                            "timestamp": "2026-06-01T00:00:01Z",
                            "serviceId": "default",
                            "layerId": 2,
                            "featureId": "f2",
                            "objectId": 2,
                            "operation": "update",
                            "protocol": "grpc",
                            "requestId": "r2",
                            "subscriptionId": "dyn-sub",
                        }
                    ),
                    # Simulate server restart close 1012
                    WebSocketClosedError(WS_CLOSE_SERVICE_RESTART, "service restarting"),
                ]
            )
            sockets.append(sock)
            return sock
        if len(requests) == 2:
            # First reconnect attempt fails transiently
            raise OSError("temporary network outage")
        sock = _FakeWebSocket(
            [
                json.dumps({"type": "reset", "reason": "retention", "head": "features:88"}),
                json.dumps({"type": "heartbeat", "timestamp": "2026-06-01T00:01:00Z"}),
            ]
        )
        sockets.append(sock)
        return sock

    async def _run() -> None:
        config = FeatureStreamConfig(
            base_url="https://honua.example.com",
            subscription=SubscriptionFilter(service_id="default", layer_ids=(1,)),
            client_label="py-sdk-test",
            auth_provider=provider,
            heartbeat_interval_seconds=None,
            heartbeat_timeout_seconds=None,
            reconnect=ReconnectPolicy(
                max_attempts=3,
                initial_delay_seconds=0.25,
                max_delay_seconds=2.0,
                multiplier=2.0,
                jitter_ratio=0.0,
            ),
            connection_factory=factory,
            sleep=fake_sleep,
        )
        events = []
        async with AsyncFeatureStreamClient(config) as stream:
            assert stream.is_connected
            sub_id = await stream.subscribe(
                SubscriptionFilter(service_id="default", layer_ids=(2,)),
                subscription_id="dyn-sub",
            )
            assert sub_id == "dyn-sub"
            await stream.ping()

            async for event in stream:
                events.append(event)

            assert stream.session_id == "sess-1"
            assert stream.last_resume_cursor == "features:88"
            assert stream.last_sequence == 2

        assert not stream.is_connected
        assert len(events) == 5
        assert isinstance(events[0], StreamStatusEvent)
        assert isinstance(events[1], FeatureChangeEvent)
        assert isinstance(events[3], StreamResetEvent)
        assert isinstance(events[4], HeartbeatEvent)

        # Verify reconnect backoff delays (attempt 1 = 0.25, attempt 2 = 0.50)
        assert sleeps == [0.25, 0.5]
        # Verify fresh auth tokens on each connect attempt
        assert requests[0].headers["Authorization"] == "Bearer tok-1"
        assert requests[1].headers["Authorization"] == "Bearer tok-2"
        assert requests[2].headers["Authorization"] == "Bearer tok-3"
        # Verify reconnect query URL carried the resumed cursor features:42
        reconnected_query = parse_qs(urlsplit(requests[2].url).query)
        assert reconnected_query["cursor"] == ["features:42"]
        assert reconnected_query["clientLabel"] == ["py-sdk-test"]
        # Verify dynamic subscription was replayed with its own resume cursor features:50
        replayed = [json.loads(frame) for frame in sockets[1].sent]
        assert replayed == [
            {
                "type": "subscribe",
                "subscriptionId": "dyn-sub",
                "serviceId": "default",
                "layers": [2],
                "cursor": "features:50",
            }
        ]

    anyio.run(_run)


def test_stream_client_heartbeat_ping_and_liveness_timeout() -> None:
    sent_pings: list[str] = []

    class _SilentSocket(_FakeWebSocket):
        async def send(self, data: str) -> None:
            sent_pings.append(data)
            await super().send(data)

        async def recv(self) -> str | bytes:
            await anyio.sleep(10.0)
            return ""

    async def _run() -> None:
        config = FeatureStreamConfig(
            base_url="wss://honua.example.com",
            heartbeat_interval_seconds=0.02,
            heartbeat_timeout_seconds=0.05,
            reconnect=ReconnectPolicy(enabled=False),
            connection_factory=lambda _req: _make_silent(),
        )

        async def _make_silent() -> _SilentSocket:
            return _SilentSocket([])

        async with AsyncFeatureStreamClient(config) as stream:
            with pytest.raises(FeatureStreamError, match="disconnected"):
                async for _ in stream:
                    pass

        assert any(json.loads(msg) == {"type": "ping"} for msg in sent_pings)

    anyio.run(_run)


def test_stream_client_policy_violation_and_control_frame_limits() -> None:
    async def _run() -> None:
        sock = _FakeWebSocket([WebSocketClosedError(WS_CLOSE_POLICY_VIOLATION, "layer access revoked")])

        async def factory(_req: WebSocketConnectRequest) -> _FakeWebSocket:
            return sock

        config = FeatureStreamConfig(
            base_url="wss://honua.example.com",
            max_control_frame_bytes=32,
            heartbeat_interval_seconds=None,
            heartbeat_timeout_seconds=None,
            reconnect=ReconnectPolicy(max_attempts=5),
            connection_factory=factory,
        )
        async with AsyncFeatureStreamClient(config) as stream:
            with pytest.raises(FeatureStreamError, match="control-frame-too-large"):
                await stream.subscribe(
                    SubscriptionFilter(service_id="default", filter="a = 'very long filter string exceeding 32 bytes'")
                )
            with pytest.raises(FeatureStreamError, match="policy-violation"):
                async for _ in stream:
                    pass

    anyio.run(_run)


def test_stream_client_unsubscribe_and_capabilities_fetch() -> None:
    def caps_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["X-API-Key"] == "k-123"
        if "unauthorized" in str(request.url):
            return httpx.Response(401, json={"error": "denied"})
        return httpx.Response(
            200,
            json={
                "success": True,
                "data": {
                    "enabled": True,
                    "edition": "Pro",
                    "minimumEdition": "Pro",
                    "transports": ["websocket", "sse"],
                    "filterFamilies": ["layer", "bbox", "attribute", "temporal"],
                    "replaySupported": True,
                    "cursorRetentionLimit": 10000,
                    "heartbeatIntervalSeconds": 30.0,
                    "maxConcurrentSessions": 256,
                    "deleteBeforeImages": True,
                    "modes": ["delta", "snapshot", "snapshot-then-delta"],
                    "subscriptionSequence": True,
                    "maxSnapshotFeatures": 5000,
                    "maxSnapshotScanRows": 20000,
                    "maxSnapshotBytes": 4194304,
                    "serverVersion": "2026.2.0",
                    "deploymentRevision": "abc123",
                    "layers": [
                        {
                            "layerId": 1,
                            "name": "parcels",
                            "canSubscribe": True,
                            "canCompleteBaseline": True,
                            "supportsSpatialFilters": True,
                            "supportsTemporalFilters": False,
                            "temporalFields": None,
                            "crs": "EPSG:4326",
                        }
                    ],
                },
            },
        )

    async def _run() -> None:
        sock = _FakeWebSocket([])

        async def factory(_req: WebSocketConnectRequest) -> _FakeWebSocket:
            return sock

        async with httpx.AsyncClient(transport=httpx.MockTransport(caps_handler)) as http_client:
            config = FeatureStreamConfig(
                base_url="https://honua.example.com",
                api_key="k-123",
                connection_factory=factory,
                http_client=http_client,
            )
            async with AsyncFeatureStreamClient(config) as stream:
                assert "k-123" not in repr(stream)
                sub_id = await stream.subscribe(SubscriptionFilter(layer_ids=(1,)), subscription_id="s1")
                assert sub_id in stream.active_subscriptions
                await stream.unsubscribe("s1")
                assert "s1" not in stream.active_subscriptions
                assert json.loads(sock.sent[-1]) == {"type": "unsubscribe", "subscriptionId": "s1"}

                caps = await stream.get_capabilities()
                assert isinstance(caps, FeatureStreamCapabilities)
                assert caps.enabled is True
                assert caps.edition == "Pro"
                assert caps.transports == ("websocket", "sse")
                assert len(caps.layers) == 1
                assert caps.layers[0].name == "parcels"
                assert caps.layers[0].can_complete_baseline is True

            bad_cfg = FeatureStreamConfig(
                base_url="https://unauthorized.example.com",
                api_key="k-123",
                http_client=http_client,
            )
            bad_client = AsyncFeatureStreamClient(bad_cfg)
            with pytest.raises(HonuaAuthError):
                await bad_client.get_capabilities()

    anyio.run(_run)


def test_default_websocket_connect_lazy_import_missing_and_adapter(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def missing_import(name: str, package: str | None = None) -> Any:
        if name.startswith("websockets"):
            raise ModuleNotFoundError("No module named 'websockets'")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", missing_import)

    async def _run_missing() -> None:
        with pytest.raises(FeatureStreamError, match="honua-sdk\\[realtime\\]"):
            await default_websocket_connect(WebSocketConnectRequest(url="wss://honua.example.com/api/v1/streaming/features"))

    anyio.run(_run_missing)

    class _FakeClosed(Exception):
        def __init__(self, code: int, reason: str) -> None:
            self.rcvd = SimpleNamespace(code=code, reason=reason)

    class _FakeRawSocket:
        def __init__(self) -> None:
            self.sent: list[str] = []
            self.closed = False

        async def send(self, data: str) -> None:
            self.sent.append(data)

        async def recv(self) -> bytes:
            raise _FakeClosed(1012, "restart")

        async def close(self, code: int = 1000, reason: str = "") -> None:
            self.closed = True

    fake_raw = _FakeRawSocket()
    seen_connect: dict[str, Any] = {}

    async def fake_connect(url: str, **kwargs: Any) -> _FakeRawSocket:
        seen_connect["url"] = url
        seen_connect["kwargs"] = kwargs
        return fake_raw

    fake_client_mod = SimpleNamespace(__name__="websockets.asyncio.client", connect=fake_connect)
    fake_exc_mod = SimpleNamespace(ConnectionClosed=_FakeClosed)

    def stub_import(name: str, package: str | None = None) -> Any:
        if name == "websockets.exceptions":
            return fake_exc_mod
        if name == "websockets.asyncio.client":
            return fake_client_mod
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", stub_import)

    async def _run_adapter() -> None:
        conn = await default_websocket_connect(
            WebSocketConnectRequest(
                url="wss://honua.example.com/api/v1/streaming/features",
                headers={"Authorization": "Bearer abc"},
                max_message_bytes=1024,
                open_timeout_seconds=10.0,
            )
        )
        assert seen_connect["kwargs"]["additional_headers"] == {"Authorization": "Bearer abc"}
        assert seen_connect["kwargs"]["max_size"] == 1024
        await conn.send('{"type":"ping"}')
        assert fake_raw.sent == ['{"type":"ping"}']
        with pytest.raises(WebSocketClosedError) as closed:
            await conn.recv()
        assert closed.value.code == 1012
        await conn.close()
        assert fake_raw.closed

    anyio.run(_run_adapter)


def test_realtime_validation_reconnect_exhaustion_snapshots_and_legacy_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError, match="max_message_bytes"):
        FeatureStreamConfig(base_url="wss://honua.example.com", max_message_bytes=0)
    with pytest.raises(ValueError, match="max_control_frame_bytes"):
        FeatureStreamConfig(base_url="wss://honua.example.com", max_control_frame_bytes=0)
    with pytest.raises(ValueError, match="heartbeat_timeout_seconds"):
        FeatureStreamConfig(
            base_url="wss://honua.example.com",
            heartbeat_interval_seconds=20.0,
            heartbeat_timeout_seconds=10.0,
        )
    with pytest.raises(ValueError, match="non-empty"):
        SubscriptionFilter(cursor="   ")
    with pytest.raises(ValueError, match="finite"):
        SubscriptionFilter(bbox=(0.0, 0.0, float("nan"), 1.0))
    with pytest.raises(ValueError, match="non-empty"):
        resolve_stream_endpoints("   ")

    async def _run() -> None:
        # Not-connected guard + snapshot cursor/sequence tracking
        disconnected = AsyncFeatureStreamClient(FeatureStreamConfig(base_url="wss://honua.example.com"))
        with pytest.raises(FeatureStreamError, match="not-connected"):
            await disconnected.ping()

        snap_sock = _FakeWebSocket(
            [
                json.dumps(
                    {
                        "type": "snapshot-begin",
                        "snapshotId": "s1",
                        "subscriptionId": "default",
                        "sequence": 1,
                        "cursor": 10,
                        "reason": "initial",
                        "layerIds": [1],
                    }
                ),
                json.dumps(
                    {
                        "type": "snapshot-end",
                        "snapshotId": "s1",
                        "subscriptionId": "default",
                        "sequence": 2,
                        "cursor": 10,
                        "resumeCursor": "features:10",
                        "featureCount": 0,
                        "complete": True,
                    }
                ),
            ]
        )

        async def snap_factory(_req: WebSocketConnectRequest) -> _FakeWebSocket:
            return snap_sock

        async with AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="wss://honua.example.com",
                client_label="snap-test",
                heartbeat_interval_seconds=None,
                heartbeat_timeout_seconds=None,
                connection_factory=snap_factory,
            )
        ) as stream:
            collected = [ev async for ev in stream]
            assert len(collected) == 2
            assert stream.last_resume_cursor == "features:10"
            assert stream.last_sequence == 2

        # Reconnect-failed after max_attempts exhausted on factory error
        attempts = 0

        async def failing_reconnect_factory(_req: WebSocketConnectRequest) -> _FakeWebSocket:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return _FakeWebSocket([OSError("drop")])
            raise OSError("still down")

        async def instant_sleep(_delay: float) -> None:
            return None

        failing_stream = AsyncFeatureStreamClient(
            FeatureStreamConfig(
                base_url="wss://honua.example.com",
                heartbeat_interval_seconds=None,
                heartbeat_timeout_seconds=None,
                reconnect=ReconnectPolicy(max_attempts=2, initial_delay_seconds=0.0, max_delay_seconds=0.0),
                connection_factory=failing_reconnect_factory,
                sleep=instant_sleep,
            )
        )
        with pytest.raises(FeatureStreamError, match="reconnect-failed"):
            async for _ in failing_stream:
                pass
        assert attempts == 3

        # Capabilities transport error & non-object JSON
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: (_ for _ in ()).throw(httpx.ConnectError("down")))
        ) as err_http:
            err_client = AsyncFeatureStreamClient(
                FeatureStreamConfig(base_url="https://honua.example.com", http_client=err_http)
            )
            with pytest.raises(FeatureStreamError, match="capabilities-failed"):
                await err_client.get_capabilities()

        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _r: httpx.Response(200, json=["not-an-object"]))
        ) as bad_http:
            bad_client = AsyncFeatureStreamClient(
                FeatureStreamConfig(base_url="https://honua.example.com", http_client=bad_http)
            )
            with pytest.raises(FeatureStreamError, match="invalid-capabilities"):
                await bad_client.get_capabilities()

    anyio.run(_run)

    # Legacy websockets.client fallback (extra_headers + send ConnectionClosed)
    real_import = importlib.import_module

    class _LegacyClosed(Exception):
        code = 1006
        reason = "gone"

    class _LegacySocket:
        async def send(self, _data: str) -> None:
            raise _LegacyClosed()

        async def recv(self) -> bytearray:
            return bytearray(b'{"type":"heartbeat","timestamp":"t"}')

        async def close(self, code: int = 1000, reason: str = "") -> None:
            return None

    seen_legacy: dict[str, Any] = {}

    async def legacy_connect(url: str, **kwargs: Any) -> _LegacySocket:
        seen_legacy["kwargs"] = kwargs
        return _LegacySocket()

    def legacy_import(name: str, package: str | None = None) -> Any:
        if name == "websockets.exceptions":
            return SimpleNamespace(ConnectionClosed=_LegacyClosed)
        if name == "websockets.asyncio.client":
            raise ModuleNotFoundError("no asyncio subpackage")
        if name == "websockets.client":
            return SimpleNamespace(__name__="websockets.client", connect=legacy_connect)
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", legacy_import)

    async def _run_legacy() -> None:
        conn = await default_websocket_connect(
            WebSocketConnectRequest(url="wss://honua.example.com/api/v1/streaming/features", headers={"X-API-Key": "k"})
        )
        assert seen_legacy["kwargs"]["extra_headers"] == {"X-API-Key": "k"}
        assert await conn.recv() == b'{"type":"heartbeat","timestamp":"t"}'
        with pytest.raises(WebSocketClosedError) as exc_info:
            await conn.send("x")
        assert exc_info.value.code == 1006

    anyio.run(_run_legacy)
